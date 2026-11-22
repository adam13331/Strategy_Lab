"""Compare current indicator output against data/ind_goldens.npz."""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import sqx.settings as st  # noqa: E402

st.DB_PATH = pathlib.Path(tempfile.mkdtemp()) / "verify.duckdb"

import numpy as np  # noqa: E402

import sqx.engine as eng  # noqa: E402
import sqx.indicators as ind  # noqa: E402

DATASETS = [("USDJPY", "H4"), ("XAUUSD", "H4"), ("AUDJPY", "M30")]
frames = {}
for sym, tf in DATASETS:
    ctx = eng.load_context(sym, tf, 40, {"start_hour": 0, "end_hour": 23,
                                         "days": [0, 1, 2, 3, 4], "close_at_end": True},
                           execution_timeframe=tf, purge_days=0)
    keep = min(6000, len(ctx.tf_df))
    frames[f"{sym}_{tf}"] = {"df": ctx.tf_df.iloc[:keep].reset_index(drop=True),
                            "ts": np.asarray(ctx.tf_ts[:keep], dtype=np.int64)}

g = np.load(ROOT / "data" / "ind_goldens.npz")
meta = json.loads((ROOT / "data" / "ind_goldens_meta.json").read_text())
params_by_id = {k: v["params"] for k, v in meta["meta"].items()}


def param_sets(ind_id):
    base = params_by_id.get(ind_id) or {p.name: p.default
                                        for p in ind.INDICATORS[ind_id].params}
    out = {"default": base}
    meta_i = ind.INDICATORS[ind_id]
    big = dict(base)
    for p in meta_i.params:
        if p.text:
            continue
        v = base.get(p.name)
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


only = set(sys.argv[1:]) or None
bad: list[str] = []
timings: dict[str, float] = {}
for ind_id in sorted(ind.INDICATORS):
    if only and ind_id not in only:
        continue
    worst = 0.0
    nan_bad = 0
    for ds, f in frames.items():
        for tag, params in param_sets(ind_id).items():
            key = f"{ind_id}|{ds}|{tag}"
            if f"{key}|" not in "".join(k + "|" for k in g.files[:0]):
                pass
            t = time.perf_counter()
            try:
                out = ind.compute(ind_id, f["df"], params, ts=f["ts"])
            except Exception as exc:  # noqa: BLE001
                bad.append(f"{key}: {type(exc).__name__}: {exc}")
                continue
            timings[key] = (time.perf_counter() - t) * 1000
            for okey, arr in out.items():
                name = f"{key}|{okey}"
                if name not in g.files:
                    continue
                ref = g[name]
                cur = np.asarray(arr, dtype=np.float64)
                if cur.shape != ref.shape:
                    bad.append(f"{name}: shape {cur.shape} != {ref.shape}")
                    continue
                if not np.array_equal(np.isnan(cur), np.isnan(ref)):
                    nan_bad += 1
                m = np.isfinite(cur) & np.isfinite(ref)
                if m.any():
                    diff = np.abs(cur[m] - ref[m])
                    scale = np.maximum(1.0, np.abs(ref[m]))
                    worst = max(worst, float((diff / scale).max()))
    if nan_bad:
        bad.append(f"{ind_id}: NaN mask differs in {nan_bad} outputs")
    flag = "OK  " if worst < 1e-9 else ("DIFF" if worst < 1e-6 else "BAD ")
    slow = max((v for k, v in timings.items() if k.startswith(ind_id + "|")), default=0)
    print(f"{flag} {ind_id:<30} rel_diff {worst:9.2e}  max {slow:9.1f} ms")

if only:
    total = sum(v for k, v in timings.items())
    print(f"\nsum over selected: {total:.0f} ms, max {max(timings.values()):.1f} ms")
print(f"\nproblems: {len(bad)}")
for b in bad[:25]:
    print("  ", b)
