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
    from .engine import get_instrument, pip_size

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
                f"{1 if p.integer else 0} {dflt!r} {choices or '-'}")
        for o in ind.outputs:
            levels = "|".join(repr(float(x)) for x in o.levels) or "-"
            lines.append(f"OUT {o.key} {o.kind} {levels}")
        lines.append("END")
    path.write_text("\n".join(lines) + "\n")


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
    trade_arrays = (entries, exits, sides, epx, xpx, pnls, reasons)
    counts = res.get("signal_counts") or {}
    return {
        "metrics_is": res.get("metrics_is") or {},
        "metrics_oos": res.get("metrics_oos") or {},
        "metrics_all": res.get("metrics_all") or {},
        "daily_eq": np.asarray(res.get("daily_eq") or [], dtype=np.float64),
        "day_ts": ctx.day_ts,
        "trades": [],
        "trade_arrays": trade_arrays,
        "final_equity": float(res.get("final_equity") or 0.0),
        "max_dd_m1": float(res.get("max_dd_m1") or 0.0),
        "split_day": int(res.get("split_day") or 0),
        "signal_counts": {
            "long": int(counts.get("long", 0)),
            "short": int(counts.get("short", 0)),
            "exit": int(counts.get("exit", 0)),
            "exit_short": int(counts.get("exit_short", 0)),
        },
    }
