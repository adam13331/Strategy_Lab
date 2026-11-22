"""Snapshot every SQX indicator output so a speed rewrite can be proven identical."""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import sqx.settings as st  # noqa: E402

st.DB_PATH = pathlib.Path(tempfile.mkdtemp()) / "goldens.duckdb"

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import sqx.engine as eng  # noqa: E402
import sqx.indicators as ind  # noqa: E402

DATASETS = [("USDJPY", "H4"), ("XAUUSD", "H4"), ("AUDJPY", "M30")]


def param_sets(meta) -> dict[str, dict]:
    base = {p.name: p.default for p in meta.params if not p.text}
    out = {"default": base}
    big = dict(base)
    for p in meta.params:
        if p.text:
            continue
        v = base[p.name]
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            cand = v * 2 if v else 2
            if p.max:
                cand = min(cand, p.max)
            if p.min:
                cand = max(cand, p.min)
            big[p.name] = int(round(cand)) if p.integer else round(float(cand), 6)
    if big != base:
        out["scaled"] = big
    return out


frames = {}
for sym, tf in DATASETS:
    ctx = eng.load_context(sym, tf, 40, {"start_hour": 0, "end_hour": 23,
                                         "days": [0, 1, 2, 3, 4], "close_at_end": True},
                           execution_timeframe=tf, purge_days=0)
    keep = min(6000, len(ctx.tf_df))
    frames[f"{sym}_{tf}"] = {
        "df": ctx.tf_df.iloc[:keep].reset_index(drop=True),
        "ts": np.asarray(ctx.tf_ts[:keep], dtype=np.int64),
    }
    print(f"{sym} {tf}: {keep:,} bars")

golden: dict[str, np.ndarray] = {}
timings: dict[str, float] = {}
meta_out: dict[str, dict] = {}
ids = sorted(ind.INDICATORS)
for ind_id in ids:
    meta = ind.INDICATORS[ind_id]
    meta_out[ind_id] = {"params": {p.name: p.default for p in meta.params},
                        "outputs": [o.key for o in meta.outputs]}
    for ds, f in frames.items():
        for tag, params in param_sets(meta).items():
            key = f"{ind_id}|{ds}|{tag}"
            try:
                t = time.perf_counter()
                out = ind.compute(ind_id, f["df"], params, ts=f["ts"])
                el = (time.perf_counter() - t) * 1000
            except Exception as exc:  # noqa: BLE001
                print(f"  FAIL {key}: {type(exc).__name__}: {exc}")
                continue
            timings[key] = round(el, 3)
            for okey, arr in out.items():
                a = np.asarray(arr, dtype=np.float64)
                golden[f"{key}|{okey}"] = a
                golden[f"{key}|{okey}__nan"] = np.isnan(a)
print(f"\ncaptured {len(golden)} arrays for {len(ids)} indicators")

np.savez_compressed(ROOT / "data" / "ind_goldens.npz", **golden)
(ROOT / "data" / "ind_goldens_meta.json").write_text(
    json.dumps({"meta": meta_out, "ms": timings}, indent=1))

slow = sorted(((v, k) for k, v in timings.items()), reverse=True)[:20]
print("slowest (ms):")
for v, k in slow:
    print(f"  {v:9.2f}  {k}")
