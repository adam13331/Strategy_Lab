"""Running exported EAs in the real MT5 strategy tester and comparing them.

The only question this module answers is: **does our engine produce the same
trades as MetaTrader 5**? Volume is fixed at one lot size for both sides, so a
difference in the trade list is a difference in signal or fill logic, never in
sizing. Position sizing is a portfolio concern and lives elsewhere.

Each strategy goes through:

    reference run (our engine, same window and costs)
      -> write + compile the EA
      -> tester .set / .ini
      -> launch the terminal and wait for the report and the trade journal
      -> parse both, align trade by trade, build the two equity curves
      -> store a verdict with a similarity score

The reference run matters: comparing an MT5 run against the *stored* bank trades
would compare different windows, costs and sizing, and would make a correct EA
look wrong.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import threading
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .instruments import base_symbol, infer
from .mql5_ea import TF_ENUM, build_ea, sanitize_spec
from .parity import compare_trades, load_trade_journal
from .settings import DATA_DIR, PARQUET_DIR
from .store import store
from .mt5 import sizing
from .mt5 import prefs
from .mt5.compile import _file_stem, compile_ea, find_journal, journal_name
from .mt5.launch import launch_tester
from .mt5.paths import _needs_win_paths, _read_text, _wine_prefix
from .mt5.report import parse_tester_report
from .mt5.terminal import check_terminal

# ENUM_TIMEFRAMES values, as the tester's .set file wants them.
TF_ENUM_VALUE = {
    "M1": 1, "M5": 5, "M15": 15, "M30": 30,
    "H1": 16385, "H4": 16388, "D1": 16408, "W1": 32769, "MN1": 49153,
}

DEFAULT_SETTINGS: dict[str, Any] = {
    "path": "",
    "bank_id": "",
    "strategy_ids": [],
    "symbol": "",
    "model": 1,                     # 1 = 1 minute OHLC
    "from_date": "",
    "to_date": "",
    "deposit": 10000.0,
    "leverage": "1:30",
    "lots": 0.1,
    "spread_pips": 0.0,
    "slippage_pips": 0.0,
    "commission_per_lot": 0.0,
    "server_offset_hours": 0,
    "tolerances": {
        "entry_time_sec": 60,
        "price_pips": 2.0,
        "match_window_sec": 300,
        "threshold": 0.95,
    },
    "timeout_sec": 1800,
    "launch": True,
    "login": "",
    "password": "",
    "server": "",
}

__all__ = ["DEFAULT_SETTINGS", "manager", "Mt5BacktestManager", "reference_trades",
           "compare_strategy", "artifact_dir", "resolve_data_symbol"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _tester_reason(terminal_path: str, since: float) -> str:
    """Last useful error lines from the tester log, for failed starts.

    A tester that stops in OnInit (for example because a custom indicator
    cannot be loaded) writes an empty report and no journal; the log is the
    only place that says why.
    """
    if not terminal_path:
        return ""
    log_dir = Path(terminal_path).parent / "Tester" / "logs"
    try:
        logs = sorted(log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return ""
    if not logs:
        return ""
    newest = logs[-1]
    try:
        if newest.stat().st_mtime < since - 5:
            return ""
    except OSError:
        return ""
    text = _read_text(newest)
    keys = ("cannot load", "critical error", "OnInit failed", "stopped because",
            "indicator create error", "not enough", "invalid", "failed")
    found: list[str] = []
    for line in text.splitlines():
        low = line.lower()
        if not any(k.lower() in low for k in keys):
            continue
        # Drop the log's tab-separated prefix ("AB\t2\t16:35:26\tCore 1\t").
        parts = line.split("\t")
        message = parts[-1].strip() if parts else line.strip()
        if message and message not in found:
            found.append(message)
    return " · ".join(found[-2:])


def _report_complete(path: Path) -> bool:
    """True once MT5 has written a final report, not the empty placeholder.

    The terminal creates the report file when the test starts and fills it in
    when the test ends; the placeholder has ``Bars: 0``. Waiting for a report
    *file* therefore kills the tester the moment the empty one appears, which
    is what left earlier runs with no journal and a `did not finish` error.
    """
    if not path.is_file() or path.stat().st_size == 0:
        return False
    match = re.search(r"Bars:\s*([\d,]+)", _read_text(path))
    if not match:
        return False
    try:
        return int(match.group(1).replace(",", "")) > 0
    except ValueError:
        return False


def _mt5_date(value: str, default: date) -> str:
    text = (value or "").strip()
    if not text:
        d = default
    else:
        try:
            d = datetime.strptime(text.replace(".", "-"), "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError(f"Invalid date: {value}") from exc
    return d.strftime("%Y.%m.%d")


def _epoch_day(value: str, end: bool = False) -> int | None:
    text = (value or "").strip()
    if not text:
        return None
    d = datetime.strptime(text.replace(".", "-"), "%Y-%m-%d").replace(
        tzinfo=timezone.utc)
    if end:
        d = d.replace(hour=23, minute=59, second=59)
    return int(d.timestamp())


def resolve_data_symbol(symbol: str, timeframe: str,
                        folder: Path | None = None) -> str:
    """The lab's own symbol for a (possibly broker-suffixed) tester symbol.

    The tester trades the broker's name — ``XAUUSD.TICK`` — while the lab
    stores bars under the base name ``XAUUSD``. The reference run has to read
    the lab's bars, so the tester symbol is mapped back before anything is
    loaded; otherwise a correct strategy looks like missing data.
    """
    tf = str(timeframe or "").upper()
    root = Path(folder or PARQUET_DIR)

    def has(name: str) -> bool:
        file = "m1.parquet" if tf == "M1" else f"{tf.lower()}.parquet"
        return (root / name / file).is_file()

    for name in (symbol, str(symbol or "").upper(), base_symbol(symbol)):
        if name and has(name):
            return name

    wanted = base_symbol(symbol)
    try:
        names = sorted(p.name for p in root.iterdir() if p.is_dir())
    except OSError:
        names = []
    for name in names:
        if base_symbol(name) == wanted and has(name):
            return name

    have = sorted({p.stem.upper() for p in (root / wanted).glob("*.parquet")}) \
        if (root / wanted).is_dir() else []
    detail = (f"{wanted} has {', '.join(have)}" if have
              else f"the lab has {', '.join(names) or 'no symbols'}")
    raise FileNotFoundError(
        f"No {wanted} {tf} bars in the lab data ({detail}). "
        f"The tester symbol {symbol!r} maps to {wanted!r}: import or resample "
        f"{wanted} {tf} before running the comparison.")


def artifact_dir(mt5_run_id: str, strategy_id: str) -> Path:
    p = DATA_DIR / "mt5" / mt5_run_id / _file_stem(strategy_id)
    p.mkdir(parents=True, exist_ok=True)
    return p


# ------------------------------------------------------------------ reference
_CTX_CACHE: dict[tuple[str, str], Any] = {}
_CTX_LOCK = threading.Lock()


def _reference_run(spec: dict[str, Any], symbol: str, timeframe: str,
                   settings: dict[str, Any]) -> dict[str, Any]:
    """Our engine on the tester's window and costs, at the tester's fixed lot."""
    from .engine import IndicatorCache, execution_timeframe, load_context, run_backtest
    from .strategy import Session

    key = (symbol, timeframe)
    with _CTX_LOCK:
        ctx = _CTX_CACHE.get(key)
    if ctx is None:
        session = {**Session().model_dump(), **(spec.get("session") or {})}
        precision = (spec.get("meta") or {}).get("precision")
        ctx = load_context(
            symbol, timeframe, 0, session,
            execution_timeframe=execution_timeframe(timeframe, precision))
        with _CTX_LOCK:
            _CTX_CACHE[key] = ctx

    run_spec = copy.deepcopy(spec)
    risk = run_spec.setdefault("risk", {})
    risk["sizing"] = "fixed_lot"
    risk["fixed_lot"] = float(settings.get("lots") or 0.1)
    risk["balance"] = float(settings.get("deposit") or 10000.0)
    opts = {
        "spread_pips": float(settings.get("spread_pips") or 0.0),
        "slippage_pips": float(settings.get("slippage_pips") or 0.0),
        "commission_per_lot": float(settings.get("commission_per_lot") or 0.0),
    }
    res = run_backtest(run_spec, ctx, IndicatorCache(), opts)
    rows = []
    for t in res["trades"]:
        rows.append({
            "entry_ts": int(pd.Timestamp(t["entry_ts"]).timestamp()),
            "exit_ts": int(pd.Timestamp(t["exit_ts"]).timestamp()),
            "side": t["side"],
            "entry": float(t["entry"]),
            "exit": float(t["exit"]),
            "lots": float(risk["fixed_lot"]),
            "profit": float(t["pnl"]),
            "reason": int(t["reason"]),
        })
    frame = pd.DataFrame(rows, columns=["entry_ts", "exit_ts", "side", "entry",
                                        "exit", "lots", "profit", "reason"])
    return {"trades": frame, "instrument": _instrument(symbol),
            "metrics": res["metrics_all"]}


def reference_trades(spec: dict[str, Any], symbol: str, timeframe: str,
                     settings: dict[str, Any]) -> dict[str, Any]:
    """Public wrapper used by the API and tests."""
    return _reference_run(spec, symbol, timeframe, settings)


def _instrument(symbol: str) -> dict[str, Any]:
    try:
        inst = store.instrument(symbol)
    except Exception:  # noqa: BLE001 - a missing record must not block a test
        inst = None
    return inst or infer(symbol)


def _window(df: pd.DataFrame, settings: dict[str, Any]) -> pd.DataFrame:
    start = _epoch_day(settings.get("from_date") or "")
    end = _epoch_day(settings.get("to_date") or "", end=True)
    if df.empty or (start is None and end is None):
        return df
    mask = pd.Series(True, index=df.index)
    if start is not None:
        mask &= df["entry_ts"] >= start
    if end is not None:
        mask &= df["entry_ts"] <= end
    return df[mask].reset_index(drop=True)


# ------------------------------------------------------------------ similarity
def _daily_equity(df: pd.DataFrame, deposit: float) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame({"ts": [], "equity": []})
    frame = df.copy().sort_values("exit_ts")
    frame["ts"] = pd.to_datetime(frame["exit_ts"], unit="s", utc=True)
    frame["equity"] = float(deposit) + frame["profit"].fillna(0.0).cumsum()
    daily = frame.groupby(frame["ts"].dt.normalize())["equity"].last()
    return pd.DataFrame({"ts": daily.index.tz_localize(None),
                         "equity": daily.to_numpy(dtype=float)})


def _metric_similarity(a: Any, b: Any) -> float | None:
    try:
        x, y = float(a), float(b)
    except (TypeError, ValueError):
        return None
    if x == 0 or y == 0:
        return 1.0 if x == y else 0.0
    ratio = y / x
    if ratio <= 0:
        return 0.0
    return round(min(ratio, 1.0 / ratio) * 100, 2)


def _equity_curves(py: pd.DataFrame, mt5: pd.DataFrame, deposit: float,
                   max_points: int = 800) -> tuple[list[dict[str, Any]], float | None]:
    """Both curves on one daily calendar, plus their level correlation (%)."""
    py_daily = _daily_equity(py, deposit).set_index("ts")["equity"]
    mt5_daily = _daily_equity(mt5, deposit).set_index("ts")["equity"]
    if py_daily.empty and mt5_daily.empty:
        return [], None
    index = py_daily.index.union(mt5_daily.index).sort_values()
    both = pd.DataFrame({
        "py": py_daily.reindex(index).ffill().bfill(),
        "mt5": mt5_daily.reindex(index).ffill().bfill(),
    })
    corr = None
    if len(both) > 2:
        a = both["py"].to_numpy(dtype=float)
        b = both["mt5"].to_numpy(dtype=float)
        if a.std() > 1e-12 and b.std() > 1e-12:
            corr = float(np.corrcoef(a, b)[0, 1])
    step = max(1, len(both) // max_points)
    rows = [
        {"ts": str(idx)[:10], "py": round(float(r.py), 2),
         "mt5": round(float(r.mt5), 2)}
        for idx, r in both.iloc[::step].iterrows()
    ]
    if rows and str(both.index[-1])[:10] != rows[-1]["ts"]:
        last = both.iloc[-1]
        rows.append({"ts": str(both.index[-1])[:10],
                     "py": round(float(last.py), 2),
                     "mt5": round(float(last.mt5), 2)})
    return rows, (round(corr * 100, 2) if corr is not None else None)


def _summarise(py: pd.DataFrame, mt5: pd.DataFrame, deposit: float,
               pip: float) -> dict[str, Any]:
    py_metrics = sizing.trade_metrics(py, deposit)
    mt5_metrics = sizing.trade_metrics(mt5, deposit)
    curve, corr = _equity_curves(py, mt5, deposit)
    metrics = {}
    for key, label in (("trades", "Trades"), ("net_return", "Net return %"),
                       ("max_dd", "Max drawdown %"),
                       ("profit_factor", "Profit factor"),
                       ("sharpe", "Sharpe ratio")):
        metrics[key] = {
            "label": label,
            "py": py_metrics.get(key),
            "mt5": mt5_metrics.get(key),
            "similarity": _metric_similarity(py_metrics.get(key),
                                             mt5_metrics.get(key)),
        }
    return {"py": py_metrics, "mt5": mt5_metrics, "metrics": metrics,
            "equity": curve, "equity_correlation": corr, "pip_size": pip}


def _verdict(parity: dict[str, Any], summary: dict[str, Any],
             threshold: float) -> tuple[str, float]:
    counts = parity.get("counts") or {}
    total = max(int(counts.get("python") or 0), int(counts.get("mt5") or 0))
    match = (float(counts.get("matched") or 0) / total) if total else 0.0
    structural = (counts.get("missing_in_mt5") or 0) + \
                 (counts.get("extra_in_mt5") or 0) + \
                 (counts.get("side_flips") or 0)
    corr = summary.get("equity_correlation")
    corr_part = max(0.0, min(100.0, float(corr))) if corr is not None else 0.0
    metric_parts = [m["similarity"] for m in (summary.get("metrics") or {}).values()
                    if m.get("similarity") is not None]
    metric_part = float(np.mean(metric_parts)) if metric_parts else 0.0
    score = round(match * 50 + corr_part * 0.3 + metric_part * 0.2, 2)
    passed = (total > 0 and match >= threshold and structural == 0
              and corr_part >= 90.0)
    return ("pass" if passed else "fail"), score


# ----------------------------------------------------------------------- job
class Mt5Backtest:
    """One run: a queue of strategies, one terminal, strictly sequential."""

    def __init__(self, mt5_run_id: str, settings: dict[str, Any],
                 name: str | None = None) -> None:
        self.mt5_run_id = mt5_run_id
        self.settings = {**DEFAULT_SETTINGS, **settings}
        self.name = name or f"MT5 parity {datetime.now():%Y-%m-%d %H:%M}"
        self.status = "queued"
        self.error: str | None = None
        self.current: dict[str, Any] | None = None
        self.results: list[dict[str, Any]] = []
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    # -- state ---------------------------------------------------------
    @property
    def strategies(self) -> list[str]:
        return list(self.settings.get("strategy_ids") or [])

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            done = sum(1 for r in self.results
                       if r.get("status") in ("done", "failed", "skipped"))
            return {
                "mt5_run_id": self.mt5_run_id,
                "name": self.name,
                "bank_id": self.settings.get("bank_id") or None,
                "status": self.status,
                "error": self.error,
                "strategies_total": len(self.strategies),
                "strategies_done": done,
                "current": self.current,
                "recent": self.results[-10:],
                "elapsed": round((self.finished_at or time.time())
                                 - self.started_at, 1)
                           if self.started_at else 0.0,
                "settings": self.settings,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
            }

    def stop(self) -> bool:
        if self.status not in ("queued", "running", "stopping"):
            return False
        self.status = "stopping"
        self._stop.set()
        return True

    def start(self) -> None:
        # Remember the spread too: it is a property of the tester symbol and
        # has to be typed again on every run otherwise.
        try:
            prefs.save_prefs(spread_pips=float(self.settings.get("spread_pips") or 0))
        except (TypeError, ValueError):
            pass
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"mt5-parity-{self.mt5_run_id}")
        self._thread.start()

    # -- plumbing ------------------------------------------------------
    def _set(self, **kw: Any) -> None:
        with self._lock:
            for key, value in kw.items():
                setattr(self, key, value)

    def _record(self, row: dict[str, Any]) -> None:
        with self._lock:
            self.results = [r for r in self.results
                            if r.get("strategy_id") != row.get("strategy_id")]
            self.results.append(row)
        try:
            store.upsert_mt5_result({"mt5_run_id": self.mt5_run_id, **row})
        except Exception:  # noqa: BLE001 - a storage hiccup must not stop the queue
            pass

    # -- the run -------------------------------------------------------
    def _run(self) -> None:
        self._set(status="running", started_at=time.time())
        store.update_mt5_run(self.mt5_run_id, status="running", started_at=_now())
        try:
            for strategy_id in self.strategies:
                if self._stop.is_set():
                    break
                self._set(current={"strategy_id": strategy_id, "stage": "reference"})
                try:
                    row = self._one(strategy_id)
                    self._record(row)
                except Exception as exc:  # noqa: BLE001 - report and continue
                    self._record({
                        "strategy_id": strategy_id, "status": "failed",
                        "verdict": None, "similarity": None,
                        "summary": {}, "error": f"{type(exc).__name__}: {exc}",
                    })
            status = "stopped" if self._stop.is_set() else "completed"
        except Exception as exc:  # noqa: BLE001 - the run itself failed
            self._set(error=f"{type(exc).__name__}: {exc}")
            status = "failed"
        self._set(status=status, current=None, finished_at=time.time())
        stats = {
            "strategies_total": len(self.strategies),
            "strategies_done": len(self.results),
            "passed": sum(1 for r in self.results if r.get("verdict") == "pass"),
            "elapsed": round((self.finished_at or time.time())
                             - (self.started_at or time.time()), 1),
        }
        store.update_mt5_run(self.mt5_run_id, status=status, stats=stats,
                             finished_at=_now(), error=self.error)

    def _one(self, strategy_id: str) -> dict[str, Any]:
        settings = self.settings
        bank_id = settings.get("bank_id") or ""
        rec = store.get_bank_strategy(bank_id, strategy_id) if bank_id else None
        if rec is None:
            rec = store.get_strategy(strategy_id)
        if not rec:
            raise ValueError("Strategy not found in this bank or run")
        # Clamp out-of-domain indicator parameters before either engine runs:
        # the same bad value otherwise resolves differently in ours and MT5.
        spec = sanitize_spec(rec.get("spec") or {})
        symbol = (settings.get("symbol") or rec.get("symbol")
                  or spec.get("symbol") or "").strip()
        timeframe = (rec.get("timeframe") or spec.get("timeframe") or "").strip().upper()
        if not symbol:
            raise ValueError("Strategy has no symbol")
        if timeframe not in TF_ENUM:
            raise ValueError(f"Strategy has no usable timeframe ({timeframe!r})")
        # The tester needs the broker's symbol; the reference run needs the
        # lab's bars. ``XAUUSD.TICK`` in the tester is ``XAUUSD`` here.
        tester_symbol = symbol
        symbol = resolve_data_symbol(tester_symbol, timeframe)

        chk = check_terminal(settings.get("path") or prefs.terminal_path())
        if not chk["mql5"]["ok"]:
            raise ValueError("The MQL5 data folder was not found; check the folder")

        # --- our engine, same window and costs
        self._set(current={"strategy_id": strategy_id, "stage": "reference"})
        ref = _reference_run(spec, symbol, timeframe, settings)
        py = _window(ref["trades"], settings)
        inst = ref["instrument"]
        pip = float(inst.get("pip_size") or 0.0001)
        artifacts = artifact_dir(self.mt5_run_id, strategy_id)

        # --- the EA and the tester configuration
        self._set(current={"strategy_id": strategy_id, "stage": "compile"})
        mql5 = Path(chk["mql5"]["path"])
        stem = _file_stem(strategy_id)
        experts = mql5 / "Experts" / "SQX"
        experts.mkdir(parents=True, exist_ok=True)
        source = experts / f"{stem}.mq5"
        source.write_text(build_ea(spec, strategy_id,
                                   indicator_dir=chk["indicators"].get("folder") or ""))
        ex5 = source.with_suffix(".ex5")
        compiled = {"compiled": bool(ex5.exists()), "log": "", "error": None}
        if (not ex5.exists()) or source.stat().st_mtime > ex5.stat().st_mtime:
            compiled = compile_ea(chk["metaeditor"]["path"], source, mql5)
        if not ex5.exists():
            raise ValueError("The expert did not compile: "
                             + (compiled.get("error")
                                or (compiled.get("log") or "")[-400:]
                                or "no .ex5 produced"))

        data_dir = mql5.parent
        reports = data_dir / "SQX_reports"
        reports.mkdir(parents=True, exist_ok=True)
        tester_dir = mql5 / "Profiles" / "Tester"
        tester_dir.mkdir(parents=True, exist_ok=True)
        report_stem = f"{self.mt5_run_id}_{stem}"
        # A relative Report= is resolved by MT5 against the *installation*
        # folder, not the data folder, so the report is looked for in both.
        install_reports = Path(chk["terminal"]["path"]).parent / "SQX_reports"
        report_candidates = [folder / f"{report_stem}{ext}"
                             for folder in (reports, install_reports)
                             for ext in (".htm", ".html", ".xml")]
        for candidate in report_candidates:
            try:
                candidate.unlink()
            except OSError:
                pass
        journal_target = find_journal(mql5, strategy_id)
        journal_before = journal_target.stat().st_mtime if journal_target else 0.0

        offset = int(settings.get("server_offset_hours") or 0)
        set_path = tester_dir / f"{stem}.set"
        set_path.write_text(
            f"InpSymbol={tester_symbol}\r\n"
            f"InpTimeframe={TF_ENUM_VALUE[timeframe]}\r\n"
            f"InpLots={float(settings.get('lots') or 0.1)}\r\n"
            "InpSizing=0\r\n"
            f"InpServerOffsetHours={offset}\r\n"
            "InpSpreadPips=0\r\n"
            "InpSlippagePips=0\r\n"
            "InpCommissionPerLot=0\r\n"
            f"InpTradesFile={journal_name(strategy_id)}\r\n"
            "InpJournal=true\r\n"
        )

        start = _mt5_date(settings.get("from_date") or "", date(2015, 1, 1))
        end = _mt5_date(settings.get("to_date") or "", date.today())
        if offset:
            # Requested dates are in data time; the tester's history is in
            # broker time, so the window is shifted onto the server clock.
            shift_start = datetime.strptime(start, "%Y.%m.%d")
            shift_end = datetime.strptime(end, "%Y.%m.%d")
            start = (shift_start + pd.Timedelta(hours=offset)).strftime("%Y.%m.%d")
            end = (shift_end + pd.Timedelta(hours=offset)).strftime("%Y.%m.%d")

        windows = _needs_win_paths(chk["terminal"]["path"])
        report_name = (f"SQX_reports\\{report_stem}" if windows
                       else f"SQX_reports/{report_stem}")
        ini = mql5.parent / "SQX_runs" / f"{report_stem}.ini"
        ini.parent.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
        login = (settings.get("login") or "").strip()
        password = (settings.get("password") or "").strip()
        server = (settings.get("server") or "").strip()
        if login or password or server:
            lines.append("[Common]")
            if login:
                lines.append(f"Login={login}")
            if password:
                lines.append(f"Password={password}")
            if server:
                lines.append(f"Server={server}")
        lines += [
            "[Tester]",
            f"Expert=SQX\\{stem}",
            f"ExpertParameters={stem}.set",
            f"Symbol={tester_symbol}",
            # Signals come from InpTimeframe; fills must walk M1 to mirror the
            # engine, so the tester period is always M1.
            "Period=M1",
            f"Model={int(settings.get('model') or 1)}",
            "Optimization=0",
            "ForwardMode=0",
            "ExecutionMode=0",
            f"FromDate={start}",
            f"ToDate={end}",
            f"Deposit={float(settings.get('deposit') or 10000):.0f}",
            f"Currency={(inst.get('account_currency') or 'USD')}",
            f"Leverage={settings.get('leverage') or '1:30'}",
            "Visual=0",
            f"Report={report_name}",
            "ReplaceReport=1",
            "ShutdownTerminal=1",
        ]
        ini.write_text("\n".join(lines) + "\n")

        launch = {"finished": False, "error": None}
        if settings.get("launch", True):
            self._set(current={"strategy_id": strategy_id, "stage": "tester"})
            started = time.time()

            def ready() -> bool:
                # A *finished* report only: the empty placeholder written when
                # the test starts must not end the run early.
                return any(_report_complete(p) for p in report_candidates)

            launch = launch_tester(
                ini_path=ini,
                terminal_path=chk["terminal"]["path"] or "",
                wine_prefix=_wine_prefix(Path(chk["terminal"]["path"] or ".")),
                launcher_dir=artifacts,
                wait_for=ready,
                timeout=float(settings.get("timeout_sec") or 1800),
                stop_event=self._stop,
            )
            if launch.get("stopped"):
                self._stop.set()
            if not launch.get("finished"):
                # The terminal may close itself right after writing the report
                # or the journal; either one means the test ran to the end.
                found = find_journal(mql5, strategy_id)
                fresh = bool(found and found.stat().st_mtime >= started - 1)
                if fresh or any(_report_complete(p) for p in report_candidates):
                    launch["finished"] = True

        # --- results
        self._set(current={"strategy_id": strategy_id, "stage": "compare"})
        report_file = next((p for p in report_candidates if p.is_file()), None)
        report_info = parse_tester_report(report_file) if report_file else None
        journal_path = find_journal(mql5, strategy_id)
        if journal_path is None or (journal_before
                                    and journal_path.stat().st_mtime <= journal_before):
            journal_path = None
        mt5_trades = (load_trade_journal(journal_path)
                      if journal_path is not None else pd.DataFrame())

        # The journal is written in the server's clock; parity is measured in
        # data time, so the offset is removed again here.
        if offset and not mt5_trades.empty:
            mt5_trades["entry_ts"] = mt5_trades["entry_ts"] - offset * 3600
            mt5_trades["exit_ts"] = mt5_trades["exit_ts"] - offset * 3600
        mt5_trades = _window(mt5_trades, settings) if not mt5_trades.empty else mt5_trades

        tol = {**DEFAULT_SETTINGS["tolerances"], **(settings.get("tolerances") or {})}
        if mt5_trades.empty:
            summary = {
                "py": sizing.trade_metrics(py, float(settings.get("deposit") or 10000)),
                "mt5": sizing.trade_metrics(pd.DataFrame(), float(settings.get("deposit") or 10000)),
                "metrics": {}, "equity": [], "equity_correlation": None,
                "pip_size": pip,
            }
            if report_info and report_info.get("trades"):
                why = (f"The tester ran ({report_info['trades']} trades in its "
                       "report) but the EA's trade journal was not found; "
                       "check that InpJournal is on and the terminal's Common "
                       "Files folder is readable.")
            elif launch.get("finished"):
                why = "The tester produced no trades and no journal."
            elif launch.get("exit_code") is not None:
                why = ("The tester closed before finishing the run (exit code "
                       f"{launch.get('exit_code')}); it wrote neither a report "
                       "nor a trade journal.")
                reason = _tester_reason(chk.get("terminal", {}).get("path") or "",
                                        started)
                if reason:
                    why += f" Tester log: {reason}"
            else:
                why = "The terminal did not finish."
            parity = {"passed": False, "counts": {"python": len(py), "mt5": 0,
                                                  "matched": 0},
                      "message": launch.get("error") or why}
            verdict, score = "fail", 0.0
            error = parity["message"]
        else:
            summary = _summarise(py, mt5_trades, float(settings.get("deposit") or 10000), pip)
            parity = compare_trades(
                py, mt5_trades, pip,
                time_tolerance_sec=int(tol["entry_time_sec"]),
                price_tolerance_pips=float(tol["price_pips"]),
                match_window_sec=int(tol["match_window_sec"]),
            )
            parity["message"] = None
            verdict, score = _verdict(parity, summary, float(tol["threshold"]))
            error = None

        parity["tolerances"] = tol
        parity["launch"] = {k: v for k, v in launch.items() if k != "pid"}
        parity["report"] = report_info
        parity["server_offset_hours"] = offset
        parity["artifacts"] = {
            "set": str(set_path), "ini": str(ini), "source": str(source),
            "journal": str(journal_path) if journal_path else None,
            "report": str(report_file) if report_file else None,
        }
        self._save_artifacts(artifacts, source, set_path, ini, journal_path,
                             report_file, parity, py, mt5_trades)

        return {
            "strategy_id": strategy_id,
            "symbol": tester_symbol,
            "data_symbol": symbol,
            "timeframe": timeframe,
            "status": "done" if error is None else "failed",
            "verdict": verdict,
            "similarity": score,
            "summary": summary,
            "parity": parity,
            "error": error,
        }

    def _save_artifacts(self, folder: Path, source: Path, set_path: Path,
                        ini: Path, journal: Path | None, report: Path | None,
                        parity: dict[str, Any], py: pd.DataFrame,
                        mt5: pd.DataFrame) -> None:
        for src in (source, set_path, ini, journal, report):
            if src is None or not Path(src).is_file():
                continue
            try:
                shutil.copy2(src, folder / Path(src).name)
            except OSError:
                pass
        try:
            (folder / "parity.json").write_text(
                json.dumps(parity, indent=2, default=str))
            py.to_parquet(folder / "reference_trades.parquet", index=False)
            if not mt5.empty:
                mt5.to_parquet(folder / "mt5_trades.parquet", index=False)
        except Exception:  # noqa: BLE001 - artifacts are a nicety, not the result
            pass


class Mt5BacktestManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Mt5Backtest] = {}
        self._lock = threading.Lock()

    def start(self, settings: dict[str, Any], name: str | None = None) -> dict[str, Any]:
        ids = [str(s) for s in (settings.get("strategy_ids") or []) if str(s).strip()]
        if not ids:
            raise ValueError("Select at least one strategy")
        job_id = uuid.uuid4().hex[:12]
        # The terminal folder is remembered; a run started without one still
        # works on this machine instead of failing with "folder not found".
        settings = {**settings, "strategy_ids": ids,
                    "path": (settings.get("path") or "").strip()
                    or prefs.terminal_path()}
        job = Mt5Backtest(job_id, settings, name)
        with self._lock:
            self._jobs[job_id] = job
        store.insert_mt5_run({
            "mt5_run_id": job_id,
            "name": job.name,
            "bank_id": settings.get("bank_id") or None,
            "status": "queued",
            "settings": settings,
        })
        for sid in ids:
            store.upsert_mt5_result({"mt5_run_id": job_id, "strategy_id": sid,
                                     "status": "queued"})
        job.start()
        return job.snapshot()

    def get(self, mt5_run_id: str) -> Mt5Backtest | None:
        with self._lock:
            return self._jobs.get(mt5_run_id)

    def stop(self, mt5_run_id: str) -> bool:
        job = self.get(mt5_run_id)
        return bool(job and job.stop())

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        return store.list_mt5_runs(limit)


manager = Mt5BacktestManager()
