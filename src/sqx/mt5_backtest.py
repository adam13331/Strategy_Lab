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
from .mql5_ea import (TF_ENUM, _scale_portfolio_spec, build_ea,
                      build_portfolio_ea, indicator_names, sanitize_spec)
from .parity import compare_trades, load_trade_journal
from .bars import BARS
from .settings import DATA_DIR, PARQUET_DIR
from .store import store
from .mt5 import sizing
from .mt5 import prefs
from .mt5.compile import _file_stem, compile_ea, find_journal, journal_name, portfolio_stem
from .mt5.launch import launch_tester
from .mt5.paths import _needs_win_paths, _read_text, _wine_prefix
from .mt5.indicator_build import ensure_sq_indicators
from .mt5.report import parse_tester_report, report_bars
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
    "data_symbol": "",          # lab dataset symbol; empty = strategy symbol
    "symbol_map": {},             # portfolio symbol -> MT5 tester symbol
    "data_symbol_map": {},        # portfolio symbol -> lab data symbol
    "model": 1,                     # 1 = 1 minute OHLC
    "from_date": "",
    "to_date": "",
    "deposit": 10000.0,
    "leverage": "1:30",
    "lots": 0.1,
    "use_strategy_sizing": True,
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


def _tester_reason(data_dir: str, since: float) -> str:
    """Last useful error lines from the tester log, for failed starts.

    A tester that stops in OnInit (for example because a custom indicator
    cannot be loaded) writes an empty report and no journal; the log is the
    only place that says why.  ``data_dir`` is the terminal's data folder
    (``mql5.parent``), which is where ``Tester/logs`` lives.
    """
    if not data_dir:
        return ""
    log_dir = Path(data_dir) / "Tester" / "logs"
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
    # Only real tester/EA failures: the terminal also logs harmless account or
    # connectivity noise ("not synchronized with trade server", expired demo
    # login) while an offline tester run still proceeds on cached history.
    keys = ("cannot load custom indicator", "indicator create error",
            "oninit critical error", "tester stopped because oninit failed",
            "oninit failed", "array out of range", "zero divide",
            "invalid pointer", "cannot open file")
    found: list[str] = []
    day = newest.stem  # 20261223 (one log file per local day)
    for line in text.splitlines():
        parts = line.split("\t")
        # Ignore lines written before this launch: the log file already holds
        # earlier runs' errors, which must not fail a fresh tester start.
        if len(parts) > 2:
            try:
                stamp = f"{day} {parts[2].split('.')[0]}"
                written = datetime.strptime(stamp, "%Y%m%d %H:%M:%S").timestamp()
            except ValueError:
                written = since
            if written < since - 2:
                continue
        low = line.lower()
        if not any(k in low for k in keys):
            continue
        # Drop the log's tab-separated prefix ("AB\t2\t16:35:26\tCore 1\t").
        message = parts[-1].strip() if parts else line.strip()
        if message and message not in found:
            found.append(message)
    return " · ".join(found[-3:])


def _report_complete(path: Path) -> bool:
    """True once MT5 has written a final report, not the empty placeholder.

    The terminal creates the report file when the test starts and fills it in
    when the test ends; the placeholder has ``Bars: 0``. Waiting for a report
    *file* therefore kills the tester the moment the empty one appears, which
    is what left earlier runs with no journal and a `did not finish` error.
    """
    if not path.is_file() or path.stat().st_size == 0:
        return False
    try:
        bars = report_bars(path)
    except Exception:  # noqa: BLE001 - a placeholder report may be incomplete
        return False
    return bool(bars and bars > 0)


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
    root = Path(folder) if folder else None

    def has(name: str) -> bool:
        if root is None:  # ask whichever backend SQX_STORE selected
            return BARS.exists(name, tf)
        file = "m1.parquet" if tf == "M1" else f"{tf.lower()}.parquet"
        return (root / name / file).is_file()

    for name in (symbol, str(symbol or "").upper(), base_symbol(symbol)):
        if name and has(name):
            return name

    wanted = base_symbol(symbol)
    try:
        if root is None:
            names = sorted({str(s["symbol"]) for s in store.symbols()})
        else:
            names = sorted(p.name for p in root.iterdir() if p.is_dir())
    except OSError:
        names = []
    for name in names:
        if base_symbol(name) == wanted and has(name):
            return name

    if root is None:
        have = sorted(t for t in ("M1", "M5", "M15", "M30", "H1", "H4", "D1",
                                  "W1", "MN1")
                      if BARS.exists(wanted, t))
    else:
        have = sorted({p.stem.upper() for p in (root / wanted).glob("*.parquet")}) \
            if (root / wanted).is_dir() else []
    detail = (f"{wanted} has {', '.join(have)}" if have
              else f"the lab has {', '.join(names) or 'no symbols'}")
    raise FileNotFoundError(
        f"No {wanted} {tf} bars in the lab data ({detail}). "
        f"The tester symbol {symbol!r} maps to {wanted!r}: import or resample "
        f"{wanted} {tf} before running the comparison.")


def _portfolio_symbol_plan(symbols: list[str],
                           settings: dict[str, Any]
                           ) -> tuple[list[str], list[str], str]:
    """Per-strategy MT5 tester symbol, lab data symbol and chart symbol.

    ``symbol_map`` maps each portfolio symbol to the broker symbol in MT5, and
    ``data_symbol_map`` maps it to the lab dataset symbol.  A missing map entry
    means the same symbol.  The old single ``symbol`` / ``data_symbol`` fields
    still apply when the portfolio has one symbol.
    """
    def _lookup(raw: Any, key: str) -> str:
        if not isinstance(raw, dict) or not key:
            return ""
        value = raw.get(key)
        if value is None or str(value).strip() == "":
            for name, candidate in raw.items():
                if str(name).strip().upper() == key.upper():
                    value = candidate
                    break
        return str(value or "").strip()

    raw_map = settings.get("symbol_map")
    raw_data = settings.get("data_symbol_map")
    unique = sorted({str(s).strip() for s in symbols if str(s).strip()})
    single = len(unique) == 1
    global_symbol = str(settings.get("symbol") or "").strip()
    global_data = str(settings.get("data_symbol") or "").strip()
    tester_symbols: list[str] = []
    data_choices: list[str] = []
    for sym in symbols:
        base = str(sym or "").strip()
        tester = _lookup(raw_map, base)
        if not tester and single and global_symbol:
            tester = global_symbol
        tester_symbols.append(tester or base)
        choice = _lookup(raw_data, base)
        if not choice and single and global_data:
            choice = global_data
        data_choices.append(choice or base)
    first_tester = next((s for s in tester_symbols if s), "")
    chart = global_symbol or first_tester
    return tester_symbols, data_choices, chart


def _remap_trade_symbols(df: pd.DataFrame,
                         pairs: list[tuple[str, str]]) -> pd.DataFrame:
    """Map MT5 tester symbols to lab symbols before parity matching."""
    if df.empty or "symbol" not in df.columns:
        return df
    mapping = {base_symbol(t): base_symbol(d) for t, d in pairs if t and d}
    out = df.copy()
    out["symbol"] = out["symbol"].map(
        lambda value: mapping.get(base_symbol(str(value or "")),
                                  base_symbol(str(value or ""))))
    return out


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

    inst = _instrument(symbol)
    hours_key = json.dumps(inst.get("market_hours"), sort_keys=True)
    session = {**Session().model_dump(), **(spec.get("session") or {})}
    # The context carries the session mask and the execution grid, so both
    # belong in the key: another strategy or run with a different session must
    # not reuse a context built for this one.
    precision = (spec.get("meta") or {}).get("precision")
    exec_tf = execution_timeframe(timeframe, precision)
    key = (symbol, timeframe, hours_key,
           json.dumps(session, sort_keys=True), exec_tf)
    with _CTX_LOCK:
        ctx = _CTX_CACHE.get(key)
    if ctx is None:
        ctx = load_context(
            symbol, timeframe, 0, session,
            execution_timeframe=exec_tf)
        with _CTX_LOCK:
            _CTX_CACHE[key] = ctx

    run_spec = copy.deepcopy(spec)
    risk = run_spec.setdefault("risk", {})
    block = sizing.sizing_from_spec(spec)
    if bool(settings.get("use_strategy_sizing", True)):
        # Use the money management saved with the strategy (for example the
        # risk % chosen in the Retester) on the reference side too.
        risk["sizing"] = block["mode"]
        risk["fixed_lot"] = block["fixed_lot"]
        risk["risk_percent"] = block["risk_percent"]
        risk["lot_per_10k"] = block["lot_per_10k"]
        risk["fixed_risk_money"] = block["fixed_risk_money"]
    else:
        risk["sizing"] = "fixed_lot"
        risk["fixed_lot"] = float(settings.get("lots") or 0.1)
    risk["balance"] = float(settings.get("deposit") or 10000.0)

    def _cost(name: str, fallback: float) -> float:
        value = settings.get(name)
        if value is None:
            value = inst.get(name)
        return float(value if value is not None else fallback)

    opts = {
        "spread_pips": _cost("spread_pips", 0.0),
        "slippage_pips": _cost("slippage_pips", 0.0),
        "commission_per_lot": _cost("commission_per_lot", 0.0),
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
            "lots": float(risk.get("fixed_lot") or 0.1),
            "profit": float(t["pnl"]),
            "reason": int(t["reason"]),
            "symbol": symbol,
        })
    frame = pd.DataFrame(rows, columns=["entry_ts", "exit_ts", "side", "entry",
                                        "exit", "lots", "profit", "reason", "symbol"])
    return {"trades": frame, "instrument": _instrument(symbol),
            "metrics": res["metrics_all"],
            "start_ts": int(ctx.start_ts), "end_ts": int(ctx.end_ts)}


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
    # Similarity is only the trade-count match and the equity correlation.
    # Net return, drawdown, profit factor and Sharpe are shown separately and
    # do not change this percentage.
    trades_metric = (summary.get("metrics") or {}).get("trades") or {}
    trade_sim = trades_metric.get("similarity")
    if trade_sim is None and counts.get("python") is not None \
            and counts.get("mt5") is not None:
        trade_sim = _metric_similarity(counts.get("python"), counts.get("mt5"))
    trade_part = (max(0.0, min(100.0, float(trade_sim)))
                  if trade_sim is not None else 0.0)
    score = round((trade_part + corr_part) / 2.0, 2)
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
        # _drain asks the queue to stop after the current strategy; _stop kills
        # the tester at once and ends the run.
        self._drain = threading.Event()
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
        """Stop after the current strategy finishes."""
        if self.status not in ("queued", "running", "stopping"):
            return False
        self.status = "stopping"
        self._drain.set()
        return True

    def end(self) -> bool:
        """Stop at once: kill the tester and leave the rest for a resume."""
        if self.status not in ("queued", "running", "stopping"):
            return False
        self.status = "stopping"
        self._drain.set()
        self._stop.set()
        return True

    def start(self) -> None:
        # Remember the spread too: it is a property of the tester symbol and
        # has to be typed again on every run otherwise.
        try:
            prefs.save_prefs(
                spread_pips=float(self.settings.get("spread_pips") or 0),
                commission_per_lot=float(self.settings.get("commission_per_lot") or 0),
            )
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
            from .notifications import mt5_started
            mt5_started(self.mt5_run_id, self.name, len(self.strategies))
        except Exception:  # noqa: BLE001
            pass
        try:
            done = {r.get("strategy_id") for r in self.results
                    if r.get("status") in ("done", "failed", "skipped")}
            for strategy_id in self.strategies:
                if self._stop.is_set() or self._drain.is_set():
                    break
                if strategy_id in done:
                    continue
                self._set(current={"strategy_id": strategy_id, "stage": "reference"})
                try:
                    row = self._one(strategy_id)
                    if self._stop.is_set():
                        # Ended mid-strategy: keep it queued so a resume can
                        # run it again.
                        store.upsert_mt5_result({"mt5_run_id": self.mt5_run_id,
                                                 "strategy_id": strategy_id,
                                                 "status": "queued"})
                        break
                    self._record(row)
                except Exception as exc:  # noqa: BLE001 - report and continue
                    if self._stop.is_set():
                        store.upsert_mt5_result({"mt5_run_id": self.mt5_run_id,
                                                 "strategy_id": strategy_id,
                                                 "status": "queued"})
                        break
                    self._record({
                        "strategy_id": strategy_id, "status": "failed",
                        "verdict": None, "similarity": None,
                        "summary": {}, "error": f"{type(exc).__name__}: {exc}",
                    })
            status = ("stopped" if (self._stop.is_set() or self._drain.is_set())
                      else "completed")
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
        try:
            from .notifications import mt5_finished
            mt5_finished(
                self.mt5_run_id, self.name, status,
                int(stats.get("strategies_done") or 0),
                int(stats.get("strategies_total") or 0),
                int(stats.get("passed") or 0),
                float(stats.get("elapsed") or 0), self.error)
        except Exception:  # noqa: BLE001
            pass

    def _one(self, strategy_id: str) -> dict[str, Any]:
        if isinstance(self.settings.get("portfolio"), dict):
            return self._one_portfolio(strategy_id)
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
        strategy_symbol = (rec.get("symbol") or spec.get("symbol") or "").strip()
        symbol = (settings.get("symbol") or strategy_symbol or "").strip()
        timeframe = (rec.get("timeframe") or spec.get("timeframe") or "").strip().upper()
        if not symbol:
            raise ValueError("Strategy has no symbol")
        if timeframe not in TF_ENUM:
            raise ValueError(f"Strategy has no usable timeframe ({timeframe!r})")
        # The tester can use any broker symbol name (for example
        # ``NAS100.TICK``), while the reference run needs a symbol that exists
        # in the lab data.  The user may pick that dataset symbol explicitly;
        # otherwise the strategy's own symbol is used, so differently named
        # symbols can still be compared.
        tester_symbol = symbol
        data_choice = (settings.get("data_symbol") or strategy_symbol
                       or tester_symbol).strip()
        symbol = resolve_data_symbol(data_choice, timeframe)

        chk = check_terminal(settings.get("path") or prefs.terminal_path())
        if not chk["mql5"]["ok"]:
            raise ValueError("The MQL5 data folder was not found; check the folder")
        mql5 = Path(chk["mql5"]["path"])
        ind_res = ensure_sq_indicators(
            mql5, chk["metaeditor"]["path"],
            chk["indicators"].get("folder") or "", indicator_names(spec))
        bad_ind = {k: v for k, v in ind_res.items() if not v.get("ok")}
        if bad_ind:
            detail = "; ".join(
                f"{k}: {v.get('error') or (v.get('log') or '')[-120:]}"
                for k, v in bad_ind.items())
            raise ValueError("The SQX indicator did not build: " + detail)

        # --- our engine, same window and costs
        self._set(current={"strategy_id": strategy_id, "stage": "reference"})
        ref = _reference_run(spec, symbol, timeframe, settings)
        py = _window(ref["trades"], settings)
        inst = ref["instrument"]
        pip = float(inst.get("pip_size") or 0.0001)
        artifacts = artifact_dir(self.mt5_run_id, strategy_id)

        # --- the EA and the tester configuration
        self._set(current={"strategy_id": strategy_id, "stage": "compile"})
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
        # Money management: by default take the sizing saved in the strategy
        # spec, so a Retester risk % run is tested with that same rule in MT5.
        sizing_block = sizing.sizing_from_spec(spec)
        use_strategy_sizing = bool(settings.get("use_strategy_sizing", True))
        sizing_mode = (sizing_block["mode"] if use_strategy_sizing
                       else "fixed_lot")
        sizing_code = {"fixed_lot": 0, "risk_percent": 1,
                       "lot_per_10k": 2, "fixed_risk": 3}[sizing_mode]
        sizing_lots = (sizing_block["fixed_lot"] if use_strategy_sizing
                       else float(settings.get("lots") or 0.1))
        # Write bytes with a single CRLF: text mode on Windows would turn the
        # explicit \r\n into \r\r\n, and MT5 keeps the trailing CR in string
        # inputs (InpSymbol="XAUUSD.TICK\r" makes every iCustom call fail).
        set_text = (
            f"InpSymbol={tester_symbol}\r\n"
            f"InpTimeframe={TF_ENUM_VALUE[timeframe]}\r\n"
            f"InpLots={sizing_lots}\r\n"
            f"InpSizing={sizing_code}\r\n"
            f"InpRiskPercent={sizing_block['risk_percent']}\r\n"
            f"InpLotsPer10K={sizing_block['lot_per_10k']}\r\n"
            f"InpFixedRiskMoney={sizing_block['fixed_risk_money']}\r\n"
            f"InpServerOffsetHours={offset}\r\n"
            f"InpTradesFile={journal_name(strategy_id)}\r\n"
            "InpJournal=true\r\n"
        )
        set_path.write_bytes(set_text.encode("utf-8"))

        # Empty dates mean the lab data's own range, not a fixed 2015 start:
        # the tester must replay the same bars the reference run used.
        first_day = datetime.fromtimestamp(ref["start_ts"], tz=timezone.utc).date()
        last_day = datetime.fromtimestamp(ref["end_ts"], tz=timezone.utc).date()
        start = _mt5_date(settings.get("from_date") or "", first_day)
        end = _mt5_date(settings.get("to_date") or "", last_day)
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
                # the test starts must not end the run early.  An OnInit error
                # in the tester log ends the wait immediately instead of
                # letting the terminal linger until timeout.
                if any(_report_complete(p) for p in report_candidates):
                    return True
                return bool(_tester_reason(str(mql5.parent), started))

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
        mt5_trades = _remap_trade_symbols(mt5_trades, [(tester_symbol, symbol)])

        tol = {**DEFAULT_SETTINGS["tolerances"], **(settings.get("tolerances") or {})}
        if mt5_trades.empty:
            summary = {
                "py": sizing.trade_metrics(py, float(settings.get("deposit") or 10000)),
                "mt5": sizing.trade_metrics(pd.DataFrame(), float(settings.get("deposit") or 10000)),
                "metrics": {}, "equity": [], "equity_correlation": None,
                "pip_size": pip,
            }
            reason = (_tester_reason(str(mql5.parent), started)
                      if settings.get("launch", True) else "")
            if report_info and report_info.get("trades"):
                why = (f"The tester ran ({report_info['trades']} trades in its "
                       "report) but the EA's trade journal was not found; "
                       "check that InpJournal is on and the terminal's Common "
                       "Files folder is readable.")
            elif reason:
                why = f"The tester failed: {reason}"
            elif launch.get("finished"):
                why = "The tester produced no trades and no journal."
            elif launch.get("exit_code") is not None:
                why = ("The tester closed before finishing the run (exit code "
                       f"{launch.get('exit_code')}); it wrote neither a report "
                       "nor a trade journal.")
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
        parity["sizing"] = {
            "use_strategy_sizing": use_strategy_sizing,
            "mode": sizing_mode,
            "fixed_lot": sizing_lots,
            "risk_percent": sizing_block["risk_percent"],
            "lot_per_10k": sizing_block["lot_per_10k"],
            "fixed_risk_money": sizing_block["fixed_risk_money"],
        }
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
            "tester_symbol": tester_symbol,
            "timeframe": timeframe,
            "status": "done" if error is None else "failed",
            "verdict": verdict,
            "similarity": score,
            "summary": summary,
            "parity": parity,
            "sizing": parity["sizing"],
            "error": error,
        }

    def _one_portfolio(self, strategy_id: str) -> dict[str, Any]:
        """Run one composed portfolio EA in the MT5 tester and compare it
        trade by trade with the combined SQX engine reference runs."""
        settings = self.settings
        pcfg = settings.get("portfolio") or {}
        archive_ids = [str(s) for s in (pcfg.get("strategy_ids") or [])
                       if str(s).strip()]
        if not archive_ids:
            raise ValueError("The portfolio has no strategies")
        from .permanent_portfolio import _latest_archives
        records = _latest_archives()
        missing = [sid for sid in archive_ids if sid not in records]
        if missing:
            raise ValueError(
                "Archived strategy not found: " + ", ".join(missing))

        raw_weights = {}
        for sid in archive_ids:
            try:
                raw_weights[sid] = max(0.0, float(
                    (pcfg.get("weights") or {}).get(sid, 0.0)))
            except (TypeError, ValueError):
                raw_weights[sid] = 0.0
        total = sum(raw_weights.values())
        if total <= 1e-12:
            weights = {sid: 1.0 / len(archive_ids) for sid in archive_ids}
        else:
            weights = {sid: raw_weights[sid] / total for sid in archive_ids}
        try:
            exposure = max(0.01, min(2.0, float(pcfg.get("exposure") or 1.0)))
        except (TypeError, ValueError):
            exposure = 1.0
        label = str(pcfg.get("label") or "Portfolio")

        specs = []
        tfs: list[str] = []
        symbols: list[str] = []
        for sid in archive_ids:
            rec = records[sid]
            spec = sanitize_spec(rec.get("spec") or {})
            tf = str(rec.get("timeframe") or spec.get("timeframe") or "").upper()
            if tf not in TF_ENUM:
                raise ValueError(f"Strategy {sid} has no usable timeframe")
            specs.append(spec)
            tfs.append(tf)
            symbols.append(str(rec.get("symbol") or spec.get("symbol") or ""))
        tester_symbols, data_choices, tester_symbol = _portfolio_symbol_plan(
            symbols, settings)
        missing_symbols = [archive_ids[i] for i, s in enumerate(tester_symbols)
                           if not s]
        if missing_symbols:
            raise ValueError(
                "Enter the MT5 tester symbol for: " + ", ".join(missing_symbols))
        if not tester_symbol:
            raise ValueError("Enter the MT5 chart symbol for the portfolio")
        data_symbols = [resolve_data_symbol(choice, tf)
                        for choice, tf in zip(data_choices, tfs)]
        symbol_pairs = list(zip(tester_symbols, data_symbols))
        pip_sizes = {}
        for data_symbol in data_symbols:
            item = _instrument(data_symbol)
            pip_sizes[data_symbol] = float(item.get("pip_size") or 0.0001)

        chk = check_terminal(settings.get("path") or prefs.terminal_path())
        if not chk["mql5"]["ok"]:
            raise ValueError("The MQL5 data folder was not found; check the folder")
        mql5 = Path(chk["mql5"]["path"])
        names: list[str] = []
        for spec in specs:
            for name in indicator_names(spec):
                if name not in names:
                    names.append(name)
        ind_res = ensure_sq_indicators(
            mql5, chk["metaeditor"]["path"],
            chk["indicators"].get("folder") or "", names)
        bad_ind = {k: v for k, v in ind_res.items() if not v.get("ok")}
        if bad_ind:
            detail = "; ".join(
                f"{k}: {v.get('error') or (v.get('log') or '')[-120:]}"
                for k, v in bad_ind.items())
            raise ValueError("The SQX indicator did not build: " + detail)

        use_strategy_sizing = bool(settings.get("use_strategy_sizing", True))
        base_lots = float(settings.get("lots") or 0.1)
        self._set(current={"strategy_id": strategy_id, "stage": "reference"})
        ref_frames: list[pd.DataFrame] = []
        starts: list[int] = []
        ends: list[int] = []
        inst = _instrument(data_symbols[0])
        for i, (sid, spec, tf, data_symbol) in enumerate(
                zip(archive_ids, specs, tfs, data_symbols)):
            factor = max(0.0, float(weights.get(sid, 0.0)) * exposure)
            if use_strategy_sizing:
                ref_spec = _scale_portfolio_spec(spec, factor)
                ref_settings = {**settings, "use_strategy_sizing": True}
            else:
                ref_spec = spec
                ref_settings = {**settings, "use_strategy_sizing": False,
                                "lots": base_lots * factor}
            ref = _reference_run(ref_spec, data_symbol, tf, ref_settings)
            frame = _window(ref["trades"], settings)
            if not frame.empty:
                frame = frame.copy()
                frame["module"] = sid
                ref_frames.append(frame)
            starts.append(int(ref["start_ts"]))
            ends.append(int(ref["end_ts"]))
            if i == 0:
                inst = ref["instrument"]
        if ref_frames:
            py = pd.concat(ref_frames, ignore_index=True).sort_values(
                ["entry_ts", "exit_ts"]).reset_index(drop=True)
        else:
            py = pd.DataFrame(columns=[
                "entry_ts", "exit_ts", "side", "entry", "exit", "lots",
                "profit", "reason"])
        pip = float(inst.get("pip_size") or 0.0001)
        artifacts = artifact_dir(self.mt5_run_id, strategy_id)

        self._set(current={"strategy_id": strategy_id, "stage": "compile"})
        stem = portfolio_stem(archive_ids)
        experts = mql5 / "Experts" / "SQX"
        experts.mkdir(parents=True, exist_ok=True)
        source = experts / f"{stem}.mq5"
        source.write_text(build_portfolio_ea(
            specs, archive_ids,
            indicator_dir=chk["indicators"].get("folder") or "",
            weights=weights, exposure=exposure,
            symbols={sid: tester_symbols[i]
                     for i, sid in enumerate(archive_ids)}))
        ex5 = source.with_suffix(".ex5")
        compiled = {"compiled": bool(ex5.exists()), "log": "", "error": None}
        if (not ex5.exists()) or source.stat().st_mtime > ex5.stat().st_mtime:
            compiled = compile_ea(chk["metaeditor"]["path"], source, mql5)
        if not ex5.exists():
            raise ValueError("The portfolio expert did not compile: "
                             + (compiled.get("error")
                                or (compiled.get("log") or "")[-400:]
                                or "no .ex5 produced"))

        data_dir = mql5.parent
        reports = data_dir / "SQX_reports"
        reports.mkdir(parents=True, exist_ok=True)
        tester_dir = mql5 / "Profiles" / "Tester"
        tester_dir.mkdir(parents=True, exist_ok=True)
        report_stem = f"{self.mt5_run_id}_{stem}"
        report_candidates = [
            folder / f"{report_stem}{ext}"
            for folder in (reports,
                           Path(chk["terminal"]["path"]).parent / "SQX_reports")
            for ext in (".htm", ".html", ".xml")]
        for candidate in report_candidates:
            try:
                candidate.unlink()
            except OSError:
                pass
        module_keys = [f"{strategy_id}_{i}" for i in range(len(archive_ids))]
        journals_before: dict[int, float] = {}
        for i, key in enumerate(module_keys):
            jp = find_journal(mql5, key)
            journals_before[i] = jp.stat().st_mtime if jp else 0.0

        offset = int(settings.get("server_offset_hours") or 0)
        set_path = tester_dir / f"{stem}.set"
        lines_set: list[str] = []
        for i, sid in enumerate(archive_ids):
            factor = max(0.0, float(weights.get(sid, 0.0)) * exposure)
            lines_set += [
                f"s{i}_InpSymbol={tester_symbols[i]}",
                f"s{i}_InpTimeframe={TF_ENUM_VALUE[tfs[i]]}",
                f"s{i}_InpServerOffsetHours={offset}",
                f"s{i}_InpTradesFile={journal_name(module_keys[i])}",
                f"s{i}_InpJournal=true",
            ]
            if not use_strategy_sizing:
                lines_set += [
                    f"s{i}_InpSizing=0",
                    f"s{i}_InpLots={base_lots * factor}",
                ]
        set_path.write_bytes(("\r\n".join(lines_set) + "\r\n").encode("utf-8"))

        first_day = datetime.fromtimestamp(min(starts), tz=timezone.utc).date()
        last_day = datetime.fromtimestamp(max(ends), tz=timezone.utc).date()
        start = _mt5_date(settings.get("from_date") or "", first_day)
        end = _mt5_date(settings.get("to_date") or "", last_day)
        if offset:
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
            "[Tester]", f"Expert=SQX\\{stem}",
            f"ExpertParameters={stem}.set",
            f"Symbol={tester_symbol}", "Period=M1",
            f"Model={int(settings.get('model') or 1)}",
            "Optimization=0", "ForwardMode=0", "ExecutionMode=0",
            f"FromDate={start}", f"ToDate={end}",
            f"Deposit={float(settings.get('deposit') or 10000):.0f}",
            f"Currency={(inst.get('account_currency') or 'USD')}",
            f"Leverage={settings.get('leverage') or '1:30'}",
            "Visual=0", f"Report={report_name}",
            "ReplaceReport=1", "ShutdownTerminal=1",
        ]
        ini.write_text("\n".join(lines) + "\n")

        launch = {"finished": False, "error": None}
        started = time.time()
        if settings.get("launch", True):
            self._set(current={"strategy_id": strategy_id, "stage": "tester"})
            started = time.time()

            def ready() -> bool:
                if any(_report_complete(p) for p in report_candidates):
                    return True
                return bool(_tester_reason(str(mql5.parent), started))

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
                fresh = False
                for jp in [find_journal(mql5, k) for k in module_keys]:
                    if jp and jp.stat().st_mtime >= started - 1:
                        fresh = True
                        break
                if fresh or any(_report_complete(p) for p in report_candidates):
                    launch["finished"] = True

        self._set(current={"strategy_id": strategy_id, "stage": "compare"})
        report_file = next((p for p in report_candidates if p.is_file()), None)
        report_info = parse_tester_report(report_file) if report_file else None
        journal_paths: list[Path] = []
        mt5_frames: list[pd.DataFrame] = []
        for i, key in enumerate(module_keys):
            jp = find_journal(mql5, key)
            if jp is None or (journals_before.get(i, 0.0)
                              and jp.stat().st_mtime <= journals_before[i]):
                continue
            journal_paths.append(jp)
            frame = load_trade_journal(jp)
            if not frame.empty:
                mt5_frames.append(frame)
        mt5_trades = (pd.concat(mt5_frames, ignore_index=True)
                      if mt5_frames else pd.DataFrame())
        if offset and not mt5_trades.empty:
            mt5_trades["entry_ts"] = mt5_trades["entry_ts"] - offset * 3600
            mt5_trades["exit_ts"] = mt5_trades["exit_ts"] - offset * 3600
        if not mt5_trades.empty:
            mt5_trades = _remap_trade_symbols(mt5_trades, symbol_pairs)
            mt5_trades = _window(mt5_trades, settings).sort_values(
                ["entry_ts", "exit_ts"]).reset_index(drop=True)

        portfolio_info = {
            "label": label, "strategies": archive_ids,
            "weights": {sid: round(weights[sid], 6) for sid in archive_ids},
            "exposure": round(exposure, 3),
            "use_strategy_sizing": use_strategy_sizing,
            "symbols": tester_symbols,
            "data_symbols": data_symbols,
            "symbol_map": {str(symbols[i] or tester_symbols[i]): tester_symbols[i]
                           for i in range(len(archive_ids))},
        }
        tol = {**DEFAULT_SETTINGS["tolerances"], **(settings.get("tolerances") or {})}
        if mt5_trades.empty:
            summary = {
                "py": sizing.trade_metrics(py, float(settings.get("deposit") or 10000)),
                "mt5": sizing.trade_metrics(pd.DataFrame(), float(settings.get("deposit") or 10000)),
                "metrics": {}, "equity": [], "equity_correlation": None,
                "pip_size": pip, "portfolio": portfolio_info,
            }
            reason = (_tester_reason(str(mql5.parent), started)
                      if settings.get("launch", True) else "")
            if report_info and report_info.get("trades"):
                why = (f"The tester ran ({report_info['trades']} trades in its "
                       "report) but the EA's trade journal was not found; "
                       "check that InpJournal is on and the terminal's Common "
                       "Files folder is readable.")
            elif reason:
                why = f"The tester failed: {reason}"
            elif launch.get("finished"):
                why = "The tester produced no trades and no journal."
            else:
                why = "The terminal did not finish."
            parity = {"passed": False,
                      "counts": {"python": len(py), "mt5": 0, "matched": 0},
                      "message": launch.get("error") or why}
            verdict, score = "fail", 0.0
            error = parity["message"]
        else:
            summary = _summarise(py, mt5_trades,
                                 float(settings.get("deposit") or 10000), pip)
            summary["portfolio"] = portfolio_info
            parity = compare_trades(
                py, mt5_trades, pip,
                time_tolerance_sec=int(tol["entry_time_sec"]),
                price_tolerance_pips=float(tol["price_pips"]),
                match_window_sec=int(tol["match_window_sec"]),
                pip_sizes=pip_sizes,
            )
            parity["message"] = None
            verdict, score = _verdict(parity, summary, float(tol["threshold"]))
            error = None

        parity["tolerances"] = tol
        parity["portfolio"] = portfolio_info
        parity["sizing"] = {
            "use_strategy_sizing": use_strategy_sizing,
            "mode": "strategy_weighted" if use_strategy_sizing else "fixed_lot",
            "lots": base_lots,
        }
        parity["launch"] = {k: v for k, v in launch.items() if k != "pid"}
        parity["report"] = report_info
        parity["server_offset_hours"] = offset
        parity["artifacts"] = {
            "set": str(set_path), "ini": str(ini), "source": str(source),
            "journals": [str(p) for p in journal_paths],
            "report": str(report_file) if report_file else None,
        }
        for src in [source, set_path, ini, report_file, *journal_paths]:
            if src is None or not Path(src).is_file():
                continue
            try:
                shutil.copy2(src, artifacts / Path(src).name)
            except OSError:
                pass
        try:
            (artifacts / "parity.json").write_text(
                json.dumps(parity, indent=2, default=str))
            py.to_parquet(artifacts / "reference_trades.parquet", index=False)
            if not mt5_trades.empty:
                mt5_trades.to_parquet(artifacts / "mt5_trades.parquet",
                                      index=False)
        except Exception:  # noqa: BLE001
            pass

        return {
            "strategy_id": strategy_id,
            "symbol": tester_symbol,
            "data_symbol": data_symbols[0],
            "symbols": tester_symbols,
            "data_symbols": data_symbols,
            "tester_symbol": tester_symbol,
            "timeframe": "MULTI",
            "status": "done" if error is None else "failed",
            "verdict": verdict,
            "similarity": score,
            "summary": summary,
            "parity": parity,
            "sizing": parity["sizing"],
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

    def end(self, mt5_run_id: str) -> bool:
        job = self.get(mt5_run_id)
        return bool(job and job.end())

    def resume(self, mt5_run_id: str) -> dict[str, Any]:
        """Continue a stopped or interrupted run with the strategies left."""
        with self._lock:
            if mt5_run_id in self._jobs:
                job = self._jobs[mt5_run_id]
                if job.status in ("queued", "running", "stopping"):
                    raise ValueError("That MT5 backtest is still running")
        rec = store.get_mt5_run(mt5_run_id)
        if not rec:
            raise ValueError("MT5 backtest not found")
        status = rec.get("status")
        if status not in ("stopped", "failed", "interrupted"):
            raise ValueError(
                f"Only a stopped, failed or interrupted run can be resumed "
                f"(this one is {status}).")
        settings = dict(rec.get("settings") or {})
        if not settings.get("strategy_ids"):
            raise ValueError("This run has no stored strategies")
        settings["path"] = (settings.get("path") or "").strip() or prefs.terminal_path()
        old = store.list_mt5_results(mt5_run_id)
        job = Mt5Backtest(mt5_run_id, settings, rec.get("name"))
        job.results = [r for r in old
                       if r.get("status") in ("done", "failed", "skipped")]
        with self._lock:
            self._jobs[mt5_run_id] = job
        store.update_mt5_run(mt5_run_id, status="queued", error=None,
                             finished_at=None)
        job.start()
        return job.snapshot()

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        return store.list_mt5_runs(limit)


manager = Mt5BacktestManager()
