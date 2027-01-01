"""Trade-level parity comparison between the SQX engine and an MT5 tester run.

Pure functions only: no DuckDB, no MT5 launch, no filesystem side effects beyond
reading the two inputs.  ``tools/mt5_parity.py`` is the orchestration layer.

The MT5 side is a semicolon CSV written by the exported EA in ``OnTester``
(``InpJournal=true``).  The Python side is the bank ``*_trades.parquet`` produced
by ``runner._persist_strategy`` or a DataFrame with the same columns.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

MT5_COLUMNS = [
    "position_id", "entry_epoch", "exit_epoch", "side",
    "entry_price", "exit_price", "lots", "commission", "swap", "profit",
    "reason", "symbol", "magic",
]

REASON_LABEL = {
    -1: "broker",
    0: "unknown",
    1: "stop loss",
    2: "take profit",
    3: "trailing",
    4: "indicator exit",
    5: "reverse",
    6: "session close",
    7: "max bars",
    8: "split",
    9: "end of data",
    10: "random close",
}


def _to_epoch(series: pd.Series) -> pd.Series:
    """Datetime-like -> whole UTC epoch seconds. Naive timestamps are UTC."""
    dt = pd.to_datetime(series, utc=True, errors="coerce").dt.tz_localize(None)
    return dt.astype("datetime64[s]").astype("int64").astype("int64")


def load_trade_journal(path: str | Path) -> pd.DataFrame:
    """Read the EA journal CSV into the canonical trade frame."""
    path = Path(path)
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh, delimiter=";")
        for raw in reader:
            if not raw:
                continue
            entry = str(raw.get("entry_epoch", "") or "").strip()
            exit_ = str(raw.get("exit_epoch", "") or "").strip()
            if not entry or not exit_:
                continue
            try:
                e = int(float(entry))
                x = int(float(exit_))
                ep = float(str(raw.get("entry_price", "0")).replace(",", "."))
                xp = float(str(raw.get("exit_price", "0")).replace(",", "."))
            except ValueError:
                continue
            if e <= 0 or x <= 0 or ep <= 0 or xp <= 0:
                continue
            side = str(raw.get("side", "")).strip().lower()
            if side not in ("long", "short"):
                continue
            reason_raw = str(raw.get("reason", "-1") or "-1").strip()
            try:
                reason = int(float(reason_raw))
            except ValueError:
                reason = -1
            lots_raw = str(raw.get("lots", "0") or "0").strip()
            try:
                lots = float(lots_raw.replace(",", "."))
            except ValueError:
                lots = 0.0
            def _num_field(name):
                rawv = str(raw.get(name, "0") or "0").strip()
                try:
                    return float(rawv.replace(",", "."))
                except ValueError:
                    return 0.0
            commission = _num_field("commission")
            swap = _num_field("swap")
            profit_raw = raw.get("profit", None)
            if profit_raw is None or str(profit_raw).strip() == "":
                profit = None
            else:
                try:
                    profit = float(str(profit_raw).replace(",", "."))
                except ValueError:
                    profit = None
            rows.append({
                "position_id": str(raw.get("position_id", "") or ""),
                "entry_ts": e,
                "exit_ts": x,
                "side": side,
                "entry": ep,
                "exit": xp,
                "lots": lots,
                "commission": commission,
                "swap": swap,
                "profit": profit if profit is not None else 0.0,
                "reason": reason,
                "symbol": str(raw.get("symbol", "") or "").strip(),
            })
    df = pd.DataFrame(rows, columns=["position_id", "entry_ts", "exit_ts",
                                     "side", "entry", "exit", "lots", "commission",
                                     "swap", "profit", "reason", "symbol"])
    df = df.sort_values(["entry_ts", "exit_ts"]).reset_index(drop=True)
    return df


def load_python_trades(source: str | Path | pd.DataFrame,
                       from_ts: int | None = None,
                       to_ts: int | None = None) -> pd.DataFrame:
    """Read a bank/run trades parquet (or frame) into the canonical frame."""
    if isinstance(source, pd.DataFrame):
        df = source.copy()
    else:
        df = pd.read_parquet(Path(source))
    if df.empty:
        return pd.DataFrame(columns=["entry_ts", "exit_ts", "side", "entry",
                                     "exit", "lots", "reason"])

    out = pd.DataFrame({
        "entry_ts": _to_epoch(df["entry_ts"]),
        "exit_ts": _to_epoch(df["exit_ts"]),
        "side": df["side"].astype(str).str.lower(),
        "entry": pd.to_numeric(df["entry"], errors="coerce"),
        "exit": pd.to_numeric(df["exit"], errors="coerce"),
        "reason": pd.to_numeric(df.get("reason", -1), errors="coerce")
                      .fillna(-1).astype(int),
    })
    out["lots"] = pd.to_numeric(df["lots"], errors="coerce") if "lots" in df else 0.0
    out["commission"] = pd.to_numeric(df["commission"], errors="coerce") if "commission" in df else 0.0
    out["swap"] = pd.to_numeric(df["swap"], errors="coerce") if "swap" in df else 0.0
    if "profit" in df:
        out["profit"] = pd.to_numeric(df["profit"], errors="coerce")
    else:
        out["profit"] = np.nan
    out = out.dropna(subset=["entry_ts", "exit_ts", "entry", "exit"])
    out = out[out["entry_ts"] > 0]
    if from_ts is not None:
        out = out[out["entry_ts"] >= int(from_ts)]
    if to_ts is not None:
        out = out[out["entry_ts"] <= int(to_ts)]
    if out["profit"].isna().any():
        # Fall back to price-based PnL when no profit column is present.
        sign = out["side"].map({"long": 1, "short": -1}).astype(float)
        fallback = (out["exit"] - out["entry"]) * sign
        out["profit"] = out["profit"].fillna(fallback)
    out = out.sort_values(["entry_ts", "exit_ts"]).reset_index(drop=True)
    return out


def equity_metrics(equity: str | Path | pd.DataFrame,
                   from_ts: int | None = None,
                   to_ts: int | None = None,
                   trades: int | None = None) -> dict[str, Any]:
    """Window metrics from a daily equity curve.

    Mirrors the stored SQX metric definitions (daily equity, 252-day Sharpe) but
    over an arbitrary window, so an MT5 run can be compared against the same
    date range instead of the strategy's stored IS/OOS segment.  MT5's
    ``equity drawdown maximal`` is intrabar and will always be >= this value.
    """
    if isinstance(equity, pd.DataFrame):
        df = equity.copy()
    else:
        df = pd.read_parquet(Path(equity))
    if df.empty:
        return {"trades": trades or 0}
    df = df.assign(ts=_to_epoch(df["ts"]))
    if from_ts is not None:
        df = df[df["ts"] >= int(from_ts)]
    if to_ts is not None:
        df = df[df["ts"] <= int(to_ts)]
    df = df.sort_values("ts")
    if len(df) < 2:
        return {"trades": trades or 0}

    eq = pd.to_numeric(df["equity"], errors="coerce").dropna()
    if len(eq) < 2 or float(eq.iloc[0]) <= 0:
        return {"trades": trades or 0}
    start, end = float(eq.iloc[0]), float(eq.iloc[-1])
    net_return = (end / start - 1.0) * 100.0
    peak = eq.cummax()
    dd = ((peak - eq) / peak.replace(0, np.nan)).fillna(0.0)
    max_dd = float(dd.max()) * 100.0
    rets = eq.pct_change().dropna()
    sharpe = 0.0
    if len(rets) > 1 and float(rets.std(ddof=1)) > 0:
        sharpe = float(rets.mean() / rets.std(ddof=1) * np.sqrt(252))
    return {
        "trades": trades if trades is not None else 0,
        "net_return": round(net_return, 4),
        "max_dd": round(max_dd, 4),
        "return_dd": round(net_return / max_dd, 4) if max_dd > 0 else None,
        "sharpe": round(sharpe, 4),
        "start_equity": round(start, 2),
        "end_equity": round(end, 2),
        "days": int(len(eq)),
    }


def window_trade_count(trades: str | Path | pd.DataFrame,
                       from_ts: int | None = None,
                       to_ts: int | None = None) -> int:
    """Count trades entering inside a window (same filter as the MT5 side)."""
    if isinstance(trades, pd.DataFrame):
        df = trades
    else:
        df = pd.read_parquet(Path(trades))
    if df.empty:
        return 0
    ts = _to_epoch(df["entry_ts"])
    mask = ts > 0
    if from_ts is not None:
        mask &= ts >= int(from_ts)
    if to_ts is not None:
        mask &= ts <= int(to_ts)
    return int(mask.sum())


def _side_sign(side: str) -> int:
    return 1 if side == "long" else -1


def _symbol_key(value: Any) -> str:
    """Base symbol key, so ``EURUSD.TICK`` and ``EURUSD`` match."""
    text = str(value or "").strip().upper()
    for sep in (".", "#"):
        if sep in text:
            text = text.split(sep, 1)[0]
    return text


def _row_pip(symbol: Any, pip_size: float,
             pip_sizes: dict[str, float] | None) -> float:
    if pip_sizes:
        key = _symbol_key(symbol)
        for name, value in pip_sizes.items():
            if _symbol_key(name) == key and value > 0:
                return float(value)
    return float(pip_size)


def _summarise(df: pd.DataFrame, pip_size: float,
               pip_sizes: dict[str, float] | None = None) -> dict[str, Any]:
    if df.empty:
        return {"trades": 0, "long": 0, "short": 0, "wins": 0,
                "win_rate": 0.0, "pips": 0.0, "avg_pips": 0.0}
    sign = df["side"].map(_side_sign).astype(float)
    if pip_sizes and "symbol" in df.columns:
        pip_row = df["symbol"].map(
            lambda s: _row_pip(s, pip_size, pip_sizes)).astype(float)
    else:
        pip_row = float(pip_size)
    pips = (df["exit"] - df["entry"]) * sign / pip_row
    return {
        "trades": int(len(df)),
        "long": int((df["side"] == "long").sum()),
        "short": int((df["side"] == "short").sum()),
        "wins": int((pips > 0).sum()),
        "win_rate": round(float((pips > 0).mean() * 100), 2),
        "pips": round(float(pips.sum()), 2),
        "avg_pips": round(float(pips.mean()), 2),
    }


def compare_trades(py: pd.DataFrame, mt5: pd.DataFrame, pip_size: float,
                   time_tolerance_sec: int = 0,
                   price_tolerance_pips: float = 2.0,
                   match_window_sec: int = 300,
                   pip_sizes: dict[str, float] | None = None) -> dict[str, Any]:
    """Align two sorted trade frames and report structural differences.

    Pass 1 matches same-side trades whose entry times are within
    ``time_tolerance_sec``.  Pass 2 pairs the remaining trades by nearest
    same-side entry time inside ``match_window_sec`` so a clock shift is reported
    as drift instead of a wave of missing/extra trades.  Anything still unmatched
    is genuinely missing or extra.
    """
    py = py.sort_values("entry_ts").reset_index(drop=True)
    mt5 = mt5.sort_values("entry_ts").reset_index(drop=True)
    tol = max(0, int(time_tolerance_sec))
    window = max(tol, int(match_window_sec))

    # Row access through ``.iloc`` inside the matching loops costs ~100us per
    # row: a 1.5k-by-1.2k comparison spent minutes there. Work on plain
    # records and numpy arrays instead, so the run stays fast as trade counts
    # grow.
    py_recs = py.to_dict("records")
    mt5_recs = mt5.to_dict("records")
    py_t = py["entry_ts"].to_numpy(dtype="int64")
    mt5_t = mt5["entry_ts"].to_numpy(dtype="int64")
    py_side = py["side"].astype(str).to_numpy()
    mt5_side = mt5["side"].astype(str).to_numpy()
    has_symbols = ("symbol" in py.columns and "symbol" in mt5.columns
                   and bool(py["symbol"].astype(str).str.strip().any())
                   and bool(mt5["symbol"].astype(str).str.strip().any()))
    py_sym = (py["symbol"].map(_symbol_key).to_numpy()
              if "symbol" in py.columns else np.full(len(py), ""))
    mt5_sym = (mt5["symbol"].map(_symbol_key).to_numpy()
               if "symbol" in mt5.columns else np.full(len(mt5), ""))

    def _same_symbol(i: int, j: int) -> bool:
        return (not has_symbols) or py_sym[i] == mt5_sym[j]

    used_py = np.zeros(len(py), dtype=bool)
    used_mt5 = np.zeros(len(mt5), dtype=bool)

    matched: list[dict[str, Any]] = []
    missing_py: list[dict[str, Any]] = []
    extra_mt5: list[dict[str, Any]] = []
    side_flips: list[dict[str, Any]] = []

    i = j = 0
    while i < len(py) and j < len(mt5):
        dt = int(mt5_t[j]) - int(py_t[i])
        a = py_recs[i]
        b = mt5_recs[j]
        if abs(dt) <= tol:
            if _same_symbol(i, j):
                if py_side[i] == mt5_side[j]:
                    matched.append({"py": a, "mt5": b, "entry_dt": dt})
                else:
                    side_flips.append({"py": a, "mt5": b, "entry_dt": dt})
                used_py[i] = used_mt5[j] = True
                i += 1
                j += 1
            else:
                i += 1
        elif dt < -tol:
            j += 1
        else:
            i += 1

    # Pass 2: pair nearest same-side leftovers inside the drift window. The
    # candidates come from searchsorted on the sorted MT5 entries, so this is
    # O(n log m) instead of a scan of every MT5 row per trade.
    for pi in range(len(py)):
        if used_py[pi]:
            continue
        t = int(py_t[pi])
        lo = int(np.searchsorted(mt5_t, t - window, side="left"))
        hi = int(np.searchsorted(mt5_t, t + window, side="right"))
        cand = np.arange(lo, hi) if hi > lo else np.empty(0, dtype=np.int64)
        if len(cand):
            cand = cand[(mt5_side[cand] == py_side[pi]) & ~used_mt5[cand]]
            if has_symbols:
                cand = cand[mt5_sym[cand] == py_sym[pi]]
        if len(cand):
            best = int(cand[np.argmin(np.abs(mt5_t[cand] - t))])
            used_py[pi] = used_mt5[best] = True
            matched.append({"py": py_recs[pi], "mt5": mt5_recs[best],
                            "entry_dt": int(mt5_t[best]) - t})
        else:
            missing_py.append(py_recs[pi])

    for mi in range(len(mt5)):
        if not used_mt5[mi]:
            extra_mt5.append(mt5_recs[mi])

    matched.sort(key=lambda m: int(m["py"]["entry_ts"]))

    entry_dt: list[int] = []
    exit_dt: list[int] = []
    entry_pips: list[float] = []
    exit_pips: list[float] = []
    mismatches: list[dict[str, Any]] = []
    for m in matched:
        a = m["py"]
        b = m["mt5"]
        edt = int(b["entry_ts"]) - int(a["entry_ts"])
        xdt = int(b["exit_ts"]) - int(a["exit_ts"])
        pip_match = _row_pip(a.get("symbol"), pip_size, pip_sizes)
        ep = (float(b["entry"]) - float(a["entry"])) / pip_match
        xp = (float(b["exit"]) - float(a["exit"])) / pip_match
        entry_dt.append(edt)
        exit_dt.append(xdt)
        entry_pips.append(ep)
        exit_pips.append(xp)
        bad = (abs(edt) > tol or abs(xdt) > tol
               or abs(ep) > price_tolerance_pips
               or abs(xp) > price_tolerance_pips)
        if bad and len(mismatches) < 20:
            mismatches.append({
                "entry_ts": int(a["entry_ts"]),
                "side": a["side"],
                "entry_dt_sec": edt,
                "exit_dt_sec": xdt,
                "entry_delta_pips": round(ep, 3),
                "exit_delta_pips": round(xp, 3),
                "py": {"entry": float(a["entry"]), "exit": float(a["exit"])},
                "mt5": {"entry": float(b["entry"]), "exit": float(b["exit"])},
            })

    bad_count = sum(1 for e, x, ep, xp in
                    zip(entry_dt, exit_dt, entry_pips, exit_pips)
                    if abs(e) > tol or abs(x) > tol
                    or abs(ep) > price_tolerance_pips
                    or abs(xp) > price_tolerance_pips)
    total = max(len(py), len(mt5))
    passed = (not missing_py and not extra_mt5 and not side_flips
              and bad_count == 0 and len(matched) == len(py) == len(mt5))

    return {
        "passed": passed,
        "pip_size": pip_size,
        "tolerance": {"entry_time_sec": tol,
                      "match_window_sec": window,
                      "entry_exit_price_pips": price_tolerance_pips},
        "counts": {
            "python": int(len(py)),
            "mt5": int(len(mt5)),
            "matched": len(matched),
            "missing_in_mt5": len(missing_py),
            "extra_in_mt5": len(extra_mt5),
            "side_flips": len(side_flips),
            "outside_tolerance": bad_count,
        },
        "match_rate": round(len(matched) / total, 4) if total else 0.0,
        "deltas": {
            "entry_time_sec": {
                "max_abs": int(np.max(np.abs(entry_dt))) if entry_dt else 0,
                "mean": round(float(np.mean(entry_dt)), 3) if entry_dt else 0.0,
            },
            "exit_time_sec": {
                "max_abs": int(np.max(np.abs(exit_dt))) if exit_dt else 0,
                "mean": round(float(np.mean(exit_dt)), 3) if exit_dt else 0.0,
            },
            "entry_price_pips": {
                "max_abs": round(float(np.max(np.abs(entry_pips))), 3) if entry_pips else 0.0,
                "mean": round(float(np.mean(entry_pips)), 3) if entry_pips else 0.0,
            },
            "exit_price_pips": {
                "max_abs": round(float(np.max(np.abs(exit_pips))), 3) if exit_pips else 0.0,
                "mean": round(float(np.mean(exit_pips)), 3) if exit_pips else 0.0,
            },
        },
        "summary": {
            "python": _summarise(py, pip_size, pip_sizes),
            "mt5": _summarise(mt5, pip_size, pip_sizes),
        },
        "missing_in_mt5": missing_py[:20],
        "extra_in_mt5": extra_mt5[:20],
        "side_flips": [
            {"entry_ts": int(s["py"]["entry_ts"]),
             "py_side": s["py"]["side"], "mt5_side": s["mt5"]["side"]}
            for s in side_flips[:20]
        ],
        "mismatches": mismatches,
    }


def format_report(result: dict[str, Any]) -> str:
    c = result["counts"]
    d = result["deltas"]
    s = result["summary"]
    # The counterpart is MT5 for the EA path and SQX for the oracle path.
    other = str(result.get("counterpart", "mt5"))
    label = other.upper()
    verdict = "PASS" if result["passed"] else "FAIL"
    lines = [
        f"{label} parity: {verdict}  (match rate {result['match_rate'] * 100:.1f}%)",
        "",
        f"Trades       Python {c['python']:>6}   {label} {c.get(other, 0):>6}   "
        f"matched {c['matched']}",
        f"Differences  missing in {label} {c.get(f'missing_in_{other}', 0)}   "
        f"extra in {label} {c.get(f'extra_in_{other}', 0)}   "
        f"side flips {c['side_flips']}   "
        f"outside tolerance {c['outside_tolerance']}",
        f"Max deltas   entry {d['entry_time_sec']['max_abs']}s   "
        f"exit {d['exit_time_sec']['max_abs']}s   "
        f"entry {d['entry_price_pips']['max_abs']}p   "
        f"exit {d['exit_price_pips']['max_abs']}p",
        f"Summary      Python {s['python']['pips']} pips / "
        f"{s['python']['win_rate']}% win   "
        f"{label} {s[other]['pips']} pips / {s[other]['win_rate']}% win",
    ]
    if result["mismatches"]:
        lines.append("")
        lines.append("First mismatches:")
        for m in result["mismatches"][:5]:
            lines.append(
                f"  {m['entry_ts']} {m['side']}: dt entry/exit "
                f"{m['entry_dt_sec']}s/{m['exit_dt_sec']}s, "
                f"dp entry/exit {m['entry_delta_pips']}/{m['exit_delta_pips']} pips")
    return "\n".join(lines)


# ------------------------------------------------------------------- SQX CSV
# ``sqcli -tools action=orderstocsv`` and ``-databank action=export`` write the
# SQX side of a comparison.  Their headers are not part of a published
# contract, so the loader matches a set of aliases instead of fixed names and
# fails loudly (listing the headers it saw) when a required one is missing.

SQX_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "entry_ts": ("open_time", "opentime", "open_date", "date_open",
                 "entry_time", "time_open", "entry_ts", "open_timestamp"),
    "exit_ts": ("close_time", "closetime", "close_date", "date_close",
                "exit_time", "time_close", "exit_ts", "close_timestamp"),
    "side": ("direction", "side", "order_type", "type", "buysell",
             "long_short", "trade_type"),
    "entry": ("open_price", "openprice", "price_open", "entry_price",
              "entry", "open"),
    "exit": ("close_price", "closeprice", "price_close", "exit_price",
             "exit", "close"),
    "profit": ("profit", "pl", "p_l", "net_profit", "result", "pnl"),
    "lots": ("size", "lots", "qty", "quantity", "volume"),
    "reason": ("reason", "exit_reason", "close_reason", "exit_type"),
}

_SIDE_WORDS = {
    "long": "long", "buy": "long", "b": "long", "l": "long",
    "1": "long", "longentry": "long",
    "short": "short", "sell": "short", "s": "short",
    "-1": "short", "shortentry": "short",
}

_TS_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
               "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y.%m.%d",
               "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y")


def _header_key(name: str) -> str:
    return "".join(ch.lower() if ch.isalnum() else "_" for ch in str(name)).strip("_")


def _parse_sqx_ts(value: Any) -> int:
    """Epoch seconds from an SQX export cell (epoch s/ms or a printed date)."""
    from datetime import datetime, timezone

    text = str(value or "").strip().strip('"')
    if not text:
        return 0
    try:
        number = float(text.replace(",", "."))
    except ValueError:
        number = None
    if number is not None and number > 0:
        # Values above ~year 5138 in seconds are millisecond stamps.
        return int(number / 1000) if number > 1e11 else int(number)
    for fmt in _TS_FORMATS:
        try:
            return int(datetime.strptime(text, fmt)
                        .replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            continue
    raise ValueError(f"unrecognised timestamp: {value!r}")


def _side_from(value: Any) -> str | None:
    key = _header_key(str(value or ""))
    if key in _SIDE_WORDS:
        return _SIDE_WORDS[key]
    if key.startswith("long"):
        return "long"
    if key.startswith("short"):
        return "short"
    return None


def load_sqx_orders(path: str | Path, delimiter: str | None = None,
                    column_map: dict[str, str] | None = None) -> pd.DataFrame:
    """Read an SQX order/trade export into the canonical trade frame.

    ``column_map`` overrides header detection per canonical field (for an
    export this loader has not seen yet): ``{"profit": "Net P/L"}``.
    """
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if not text.strip():
        return pd.DataFrame(columns=["entry_ts", "exit_ts", "side", "entry",
                                     "exit", "lots", "commission", "swap",
                                     "profit", "reason"])
    if delimiter is None:
        first = text.splitlines()[0]
        delimiter = max((";", ",", "\t"), key=first.count)
        if first.count(delimiter) == 0:
            delimiter = ";"

    rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
    if not rows:
        return pd.DataFrame()
    header = rows[0]
    keys = [_header_key(h) for h in header]

    resolved: dict[str, int] = {}
    for field, aliases in SQX_COLUMN_ALIASES.items():
        wanted = column_map.get(field) if column_map else None
        candidates = ([_header_key(wanted)] if wanted else []) + list(aliases)
        for candidate in candidates:
            if candidate in keys:
                resolved[field] = keys.index(candidate)
                break

    missing = [f for f in ("entry_ts", "exit_ts", "side", "profit")
               if f not in resolved]
    if missing:
        raise ValueError(
            f"SQX export {path.name}: no column for {', '.join(missing)}; "
            f"headers seen: {header}")

    def cell(row: list[str], field: str) -> str:
        idx = resolved.get(field)
        return row[idx].strip() if idx is not None and idx < len(row) else ""

    def number(field: str) -> float:
        raw = cell(row, field)
        try:
            return float(raw.replace(",", "."))
        except ValueError:
            return 0.0

    entries: list[dict[str, Any]] = []
    for row in rows[1:]:
        if not row or all(not c.strip() for c in row):
            continue
        try:
            entry = _parse_sqx_ts(cell(row, "entry_ts"))
            exit_ = _parse_sqx_ts(cell(row, "exit_ts"))
        except ValueError:
            continue
        side = _side_from(cell(row, "side"))
        if side is None or entry <= 0 or exit_ <= 0:
            continue
        entries.append({
            "entry_ts": entry,
            "exit_ts": exit_,
            "side": side,
            "entry": number("entry") if "entry" in resolved else 0.0,
            "exit": number("exit") if "exit" in resolved else 0.0,
            "lots": number("lots"),
            "commission": 0.0,
            "swap": 0.0,
            "profit": number("profit"),
            "reason": int(number("reason")) if "reason" in resolved else -1,
        })

    df = pd.DataFrame(entries, columns=["entry_ts", "exit_ts", "side", "entry",
                                        "exit", "lots", "commission", "swap",
                                        "profit", "reason"])
    if df.empty:
        return df
    df = df.dropna(subset=["entry_ts", "exit_ts"])
    df = df[df["entry_ts"] > 0]
    return df.sort_values(["entry_ts", "exit_ts"]).reset_index(drop=True)


def relabel(result: dict[str, Any], frm: str = "mt5", to: str = "sqx") -> dict[str, Any]:
    """Rename the counterpart side of a comparison result (mt5 -> sqx)."""
    def swap(text: str) -> str:
        return text.replace(frm, to)

    out = json.loads(json.dumps(result, default=str))
    out["counts"] = {swap(k): v for k, v in out.get("counts", {}).items()}
    out["summary"] = {swap(k): v for k, v in out.get("summary", {}).items()}
    for key in ("missing_in_" + frm, "extra_in_" + frm):
        if key in out:
            out[swap(key)] = out.pop(key)
    for row in out.get("mismatches", []) or []:
        if frm in row:
            row[to] = row.pop(frm)
    out["counterpart"] = to
    return out
