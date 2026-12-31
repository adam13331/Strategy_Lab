"""Context snapshot for the Rust engine (``rust/sqx-gen --serve``).

The Rust engine reads a flat little-endian snapshot of the arrays a backtest
needs (see ``rust/sqx-gen/src/ctx.rs``), plus the indicator catalogue loaded
from ``sqx.indicators``.  Writing it here keeps the format in one place; the
bench exporter re-uses these helpers.

Layout: magic ``SQXCTX01``, u32 array count, then per array a u8 dtype
(0 = i64, 1 = f64, 2 = u8), u64 length and the payload, in the order below.
Then 5 i64 scalars (split_idx, split_day, tf_seconds, start_ts, end_ts), the
f64 pip size and the f64/i64 tail (contract size, inverse-quote flag).
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from . import indicators

if TYPE_CHECKING:  # pragma: no cover
    from .engine import Context

# Order and dtypes are mirrored in rust/sqx-gen/src/ctx.rs.
CONTEXT_ARRAYS: list[tuple[str, str]] = [
    ("tf_ts", "i8"), ("tf_close_ts", "i8"), ("tf_to_m1", "i8"),
    ("m1_prev_tf", "i8"), ("m1_ts", "i8"), ("m1_open", "f8"),
    ("m1_high", "f8"), ("m1_low", "f8"), ("m1_close", "f8"),
    ("m1_day_id", "i8"), ("day_ts", "i8"), ("entry_ok", "i8_u8"),
    ("force_close", "i8_u8"), ("m1_tf_idx", "i8"), ("tf_open", "f8"),
    ("tf_high", "f8"), ("tf_low", "f8"), ("tf_close", "f8"),
    ("tf_volume", "f8"),
]

_TF_COLUMNS = {"tf_open": "open", "tf_high": "high", "tf_low": "low",
               "tf_close": "close", "tf_volume": "volume"}


def write_context(ctx: "Context", path: Path) -> None:
    """Serialise a loaded context for the Rust engine."""
    from .engine import _market_open_mask, get_instrument, pip_size

    arrays: list[tuple[int, np.ndarray]] = []
    for name, kind in CONTEXT_ARRAYS:
        if kind == "i8_u8":
            arrays.append((2, np.ascontiguousarray(getattr(ctx, name), dtype=np.uint8)))
            continue
        if name in _TF_COLUMNS:
            arr = ctx.tf_df[_TF_COLUMNS[name]].to_numpy(dtype=np.float64)
            arrays.append((1, np.ascontiguousarray(arr, dtype=np.float64)))
            continue
        arr = getattr(ctx, name)
        if kind == "i8":
            arrays.append((0, np.ascontiguousarray(arr, dtype=np.int64)))
        else:
            arrays.append((1, np.ascontiguousarray(arr, dtype=np.float64)))

    with path.open("wb") as fh:
        fh.write(b"SQXCTX01")
        fh.write(struct.pack("<I", len(arrays)))
        for dtype, arr in arrays:
            fh.write(struct.pack("<BQ", dtype, arr.size))
            fh.write(arr.tobytes())
        scalars = [ctx.split_idx, ctx.split_day, ctx.tf_seconds,
                   ctx.start_ts, ctx.end_ts]
        fh.write(struct.pack("<5q", *[int(s) for s in scalars]))
        fh.write(struct.pack("<d", pip_size(ctx.symbol)))
        inst = get_instrument(ctx.symbol)
        contract = float(inst["contract_size"])
        if inst.get("conversion") == "static":
            contract *= float(inst.get("conversion_rate") or 1.0)
        inverse = 1 if inst.get("conversion") == "inverse_price" else 0
        fh.write(struct.pack("<dq", contract, inverse))
        # Per-bar spread (the data's Spread column, or empty when absent),
        # the trading-session mask and the swap rollover factor.  Mirrored in
        # rust/sqx-gen/src/ctx.rs.
        n = len(ctx.m1_ts)
        spread = getattr(ctx, "m1_spread", None)
        if spread is not None and len(spread):
            spread_arr = np.ascontiguousarray(spread, dtype=np.float64)
        else:
            spread_arr = np.zeros(0, dtype=np.float64)
        hours = inst.get("market_hours")
        if hours is None:
            trade_ok = np.ones(n, dtype=np.uint8)
        else:
            trade_ok = _market_open_mask(ctx.m1_ts, hours).astype(np.uint8)
        swap_long = float(inst.get("swap_long_per_lot", 0.0) or 0.0)
        swap_short = float(inst.get("swap_short_per_lot", 0.0) or 0.0)
        swap_factor = np.zeros(n, dtype=np.uint8)
        if n > 1 and (swap_long != 0.0 or swap_short != 0.0):
            triple_day = int(inst.get("swap_triple_day", 2))
            changes = np.nonzero(ctx.m1_day_id[1:] != ctx.m1_day_id[:-1])[0] + 1
            for j in changes:
                wd = int(((int(ctx.m1_ts[j]) // 86400) + 3) % 7)
                if wd <= 4:
                    swap_factor[j] = 3 if wd == ((triple_day + 1) % 7) else 1
        fh.write(struct.pack("<Q", int(spread_arr.size)))
        fh.write(spread_arr.tobytes())
        trade_ok = np.ascontiguousarray(trade_ok, dtype=np.uint8)
        fh.write(struct.pack("<Q", int(trade_ok.size)))
        fh.write(trade_ok.tobytes())
        swap_factor = np.ascontiguousarray(swap_factor, dtype=np.uint8)
        fh.write(struct.pack("<Q", int(swap_factor.size)))
        fh.write(swap_factor.tobytes())


def write_catalogue(path: Path) -> None:
    """Serialise the indicator catalogue (params, ranges, outputs)."""
    lines: list[str] = []
    for ind in indicators.INDICATORS.values():
        lines.append(f"IND {ind.id}")
        for p in ind.params:
            choices = "|".join(p.choices or [])
            if p.choices:
                dflt = float(p.choices.index(p.default)) if p.default in p.choices else 0.0
            else:
                try:
                    dflt = float(p.default)
                except (TypeError, ValueError):
                    # String-typed defaults (e.g. a session clock) are metadata;
                    # the sampler draws numeric values for these params anyway.
                    dflt = 0.0
            lines.append(
                f"PARAM {p.name} {p.min!r} {p.max!r} {p.step!r} "
                f"{1 if p.integer else 0} {dflt!r} {choices or '-'} "
                f"{1 if getattr(p, 'text', False) else 0}")
        for o in ind.outputs:
            levels = "|".join(repr(float(x)) for x in o.levels) or "-"
            lines.append(f"OUT {o.key} {o.kind} {levels}")
        lines.append("END")
    path.write_text("\n".join(lines) + "\n")


def _t_score(values: np.ndarray) -> float:
    """One-sample t-statistic, matching ``engine._t_score``."""
    arr = np.asarray(values, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n < 2:
        return 0.0
    sd = float(arr.std(ddof=1))
    if not np.isfinite(sd) or sd <= 1e-12:
        return 0.0
    return float(arr.mean() / (sd / np.sqrt(n)))


def _trade_price_edges(ctx: "Context", entries: np.ndarray, exits: np.ndarray,
                       sides: np.ndarray, entry_px: np.ndarray,
                       exit_px: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Entry/exit timing edges, matching ``engine._trade_price_edges``."""
    n = len(entries)
    if n == 0:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)
    prefix = getattr(ctx, "_m1_typ_prefix", None)
    if prefix is None:
        typ = (np.asarray(ctx.m1_high, dtype=np.float64)
               + np.asarray(ctx.m1_low, dtype=np.float64)
               + np.asarray(ctx.m1_close, dtype=np.float64)) / 3.0
        if not np.isfinite(typ).all():
            typ = np.nan_to_num(typ, nan=0.0, posinf=0.0, neginf=0.0)
        prefix = np.empty(len(typ) + 1, dtype=np.float64)
        prefix[0] = 0.0
        np.cumsum(typ, out=prefix[1:])
        try:
            ctx._m1_typ_prefix = prefix
        except Exception:  # noqa: BLE001 - read-only context still works
            pass
    lo = np.minimum(entries, exits).astype(np.int64)
    hi = np.maximum(entries, exits).astype(np.int64)
    span = (hi - lo + 1).astype(np.float64)
    avg = (prefix[hi + 1] - prefix[lo]) / span
    side = sides.astype(np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        entry_edge = side * (avg - entry_px) / entry_px
        exit_edge = side * (exit_px - avg) / avg
    return entry_edge, exit_edge


def _fill_t_metrics(metrics: dict[str, Any], pnls: np.ndarray,
                    entry_edges: np.ndarray, exit_edges: np.ndarray) -> None:
    """Add the t-score fields the Rust metrics do not carry."""
    if not metrics:
        return
    metrics.setdefault("t_score", round(_t_score(pnls), 3))
    metrics.setdefault("t_entry", round(_t_score(entry_edges), 3))
    metrics.setdefault("t_exit", round(_t_score(exit_edges), 3))


def result_from_json(res: dict[str, Any], ctx: "Context") -> dict[str, Any]:
    """Turn a Rust result payload into the dict ``engine.run_backtest`` returns."""
    trades = res.get("trades") or []
    n = len(trades)
    entries = np.empty(n, dtype=np.int64)
    exits = np.empty(n, dtype=np.int64)
    sides = np.empty(n, dtype=np.int64)
    epx = np.empty(n, dtype=np.float64)
    xpx = np.empty(n, dtype=np.float64)
    pnls = np.empty(n, dtype=np.float64)
    reasons = np.empty(n, dtype=np.int64)
    for k, t in enumerate(trades):
        entries[k] = int(t[0])
        exits[k] = int(t[1])
        sides[k] = int(t[2])
        epx[k] = float(t[3])
        xpx[k] = float(t[4])
        pnls[k] = float(t[5])
        reasons[k] = int(t[6])
    return _finish_result(res, entries, exits, sides, epx, xpx, pnls, reasons, ctx)


# One 56-byte record per trade, little-endian: entry_i/exit_i/side (i64),
# entry_px/exit_px/pnl (f64), reason (i64). Mirrors `write_trades_binary`.
TRADE_DTYPE = np.dtype([
    ("entry", "<i8"), ("exit", "<i8"), ("side", "<i8"),
    ("epx", "<f8"), ("xpx", "<f8"), ("pnl", "<f8"), ("reason", "<i8"),
])


def result_from_binary(res: dict[str, Any], raw: bytes, ctx: "Context") -> dict[str, Any]:
    """Build the result dict from the header plus the binary trade block."""
    if raw:
        rec = np.frombuffer(raw, dtype=TRADE_DTYPE)
        entries = np.ascontiguousarray(rec["entry"])
        exits = np.ascontiguousarray(rec["exit"])
        sides = np.ascontiguousarray(rec["side"])
        epx = np.ascontiguousarray(rec["epx"])
        xpx = np.ascontiguousarray(rec["xpx"])
        pnls = np.ascontiguousarray(rec["pnl"])
        reasons = np.ascontiguousarray(rec["reason"])
    else:
        entries = np.empty(0, dtype=np.int64)
        exits = np.empty(0, dtype=np.int64)
        sides = np.empty(0, dtype=np.int64)
        epx = np.empty(0, dtype=np.float64)
        xpx = np.empty(0, dtype=np.float64)
        pnls = np.empty(0, dtype=np.float64)
        reasons = np.empty(0, dtype=np.int64)
    return _finish_result(res, entries, exits, sides, epx, xpx, pnls, reasons, ctx)


def _finish_result(res: dict[str, Any], entries: np.ndarray, exits: np.ndarray,
                   sides: np.ndarray, epx: np.ndarray, xpx: np.ndarray,
                   pnls: np.ndarray, reasons: np.ndarray,
                   ctx: "Context") -> dict[str, Any]:
    n = len(entries)
    trade_arrays = (entries, exits, sides, epx, xpx, pnls, reasons)
    counts = res.get("signal_counts") or {}
    split_day = int(res.get("split_day") or 0)
    metrics_is = dict(res.get("metrics_is") or {})
    metrics_oos = dict(res.get("metrics_oos") or {})
    metrics_all = dict(res.get("metrics_all") or {})
    if n:
        entry_days = np.asarray(ctx.m1_day_id, dtype=np.int64)[entries]
        is_mask = entry_days < split_day
        oos_mask = ~is_mask
        entry_edges, exit_edges = _trade_price_edges(
            ctx, entries, exits, sides, epx, xpx)
        is_pnls, oos_pnls = pnls[is_mask], pnls[oos_mask]
        is_ent, is_exit = entry_edges[is_mask], exit_edges[is_mask]
        oos_ent, oos_exit = entry_edges[oos_mask], exit_edges[oos_mask]
    else:
        empty = np.array([], dtype=np.float64)
        is_pnls = oos_pnls = entry_edges = exit_edges = empty
        is_ent = is_exit = oos_ent = oos_exit = empty
    _fill_t_metrics(metrics_is, is_pnls, is_ent, is_exit)
    _fill_t_metrics(metrics_oos, oos_pnls, oos_ent, oos_exit)
    _fill_t_metrics(metrics_all, pnls, entry_edges, exit_edges)
    return {
        "metrics_is": metrics_is,
        "metrics_oos": metrics_oos,
        "metrics_all": metrics_all,
        "daily_eq": np.asarray(res.get("daily_eq") or [], dtype=np.float64),
        "day_ts": ctx.day_ts,
        "trades": [],
        "trade_arrays": trade_arrays,
        "final_equity": float(res.get("final_equity") or 0.0),
        "max_dd_m1": float(res.get("max_dd_m1") or 0.0),
        "split_day": split_day,
        "signal_counts": {
            "long": int(counts.get("long", 0)),
            "short": int(counts.get("short", 0)),
            "exit": int(counts.get("exit", 0)),
            "exit_short": int(counts.get("exit_short", 0)),
        },
    }
