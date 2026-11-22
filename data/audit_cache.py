"""Does the shared indicator cache converge over a long generation run?"""
from __future__ import annotations

import json
import pathlib
import random
import statistics
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import sqx.settings as st  # noqa: E402

st.DB_PATH = pathlib.Path(tempfile.mkdtemp()) / "audit.duckdb"

import numpy as np  # noqa: E402

import sqx.engine as eng  # noqa: E402
import sqx.indicators as ind  # noqa: E402
from sqx.strategy import GenerateConfig, sample_strategy  # noqa: E402

sym, tf = "USDJPY", "H4"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 1200
cfg = GenerateConfig.model_validate_json((ROOT / "configs" / "default.json").read_text())
cfg.timeframe, cfg.symbols = tf, [sym]

ctx = eng.load_context(sym, tf, cfg.oos_pct, cfg.session.model_dump(),
                       execution_timeframe=tf, purge_days=cfg.split.purge_days)
print(f"{sym} {tf}: {len(ctx.tf_df):,} signal bars; cache budget "
      f"{eng._cache_budget() / 1e6:.0f} MB")

orig_compute = ind.compute
tally = {"hits": 0, "misses": 0}


def counting(ind_id, df, params=None, ts=None):
    t = time.perf_counter()
    out = orig_compute(ind_id, df, params, ts=ts)
    tally["misses"] += 1
    tally["_ms"] = tally.get("_ms", 0.0) + (time.perf_counter() - t) * 1000
    return out


ind.compute = counting

rng = random.Random(cfg.seed)
specs = [sample_strategy(rng, cfg, sym) for _ in range(N)]
buckets: list[dict] = []
t_start = time.perf_counter()
for i, spec in enumerate(specs):
    t = time.perf_counter()
    eng.run_backtest(spec, ctx, eng.IndicatorCache())
    dt = (time.perf_counter() - t) * 1000
    s = eng.indicator_cache_stats()
    t_cond = time.perf_counter()
    buckets.append({"i": i, "ms": dt, "entries": s["entries"], "bytes": s["bytes"],
                    "hits": s["hits"], "misses": s["misses"], "t_cond": t_cond})
ind.compute = orig_compute

wall = time.perf_counter() - t_start
print(f"\n{N} attempts in {wall:.1f}s -> {N / wall:.2f} attempts/s serial, "
      f"{wall / N * 1000:.0f} ms/attempt average")
step = 100
print("\nattempt   mean ms   cache hits/attempt   entries    MB")
prev = (0, 0)
for lo in range(0, N, step):
    chunk = [b for b in buckets if lo <= b["i"] < lo + step]
    if not chunk:
        continue
    last = chunk[-1]
    dh = last["hits"] - prev[0]
    prev = (last["hits"], last["misses"])
    print(f"{lo:>6}-{lo + step - 1:<4} {statistics.mean(b['ms'] for b in chunk):8.1f} "
          f"{dh / len(chunk):18.2f} {last['entries']:10d} {last['bytes'] / 1e6:7.0f}")

print(f"\ntotal compute calls {tally['misses']}, compute time {tally['_ms'] / 1000:.1f}s "
      f"({100 * tally['_ms'] / (wall * 1000):.0f}% of wall), "
      f"mean {tally['_ms'] / max(1, tally['misses']):.1f} ms per call")
print("cond-mask cache entries:", len(eng._COND_MASK_CACHE))

# per-indicator cost on this dataset
print("\nper-indicator compute cost (default params, ms):")
costs = []
for ind_id, meta in ind.INDICATORS.items():
    params = {p.name: p.default for p in meta.params if not p.text}
    try:
        orig_compute(ind_id, ctx.tf_df, params, ts=ctx.tf_ts)
        t = time.perf_counter()
        for _ in range(3):
            orig_compute(ind_id, ctx.tf_df, params, ts=ctx.tf_ts)
        costs.append(((time.perf_counter() - t) / 3 * 1000, ind_id))
    except Exception as exc:  # noqa: BLE001
        print("  fail", ind_id, exc)
for ms, ind_id in sorted(costs, reverse=True)[:15]:
    print(f"  {ms:7.2f} ms  {ind_id}")
print(f"  median {statistics.median(c for c, _ in costs):.2f} ms over {len(costs)} indicators")
(ROOT / "data" / "audit_cache.json").write_text(json.dumps(buckets[:0]))
