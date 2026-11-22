"""Measure where a generation attempt spends time and how early it could be killed.

usage: python data/audit_failfast.py SYMBOL TF N
"""
from __future__ import annotations

import collections
import json
import pathlib
import random
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import sqx.settings as st  # noqa: E402

st.DB_PATH = pathlib.Path(tempfile.mkdtemp()) / "audit.duckdb"

import numpy as np  # noqa: E402

import sqx.engine as eng  # noqa: E402
import sqx.indicators as ind  # noqa: E402
from sqx.strategy import GenerateConfig, sample_strategy, spec_hash  # noqa: E402
from sqx.validation import evaluate, quick_checks  # noqa: E402

sym = sys.argv[1] if len(sys.argv) > 1 else "USDJPY"
tf = sys.argv[2] if len(sys.argv) > 2 else "H4"
N = int(sys.argv[3]) if len(sys.argv) > 3 else 150

cfg = GenerateConfig.model_validate_json((ROOT / "configs" / "default.json").read_text())
cfg.timeframe = tf
cfg.symbols = [sym]
print(f"dataset {sym} {tf}, attempts {N}")
print("split:", cfg.split.model_dump())
print("quick_checks:", cfg.split.quick_checks.model_dump())

t0 = time.perf_counter()
ctx = eng.load_context(sym, tf, cfg.oos_pct, cfg.session.model_dump(),
                       execution_timeframe=tf, purge_days=cfg.split.purge_days)
print(f"context load {time.perf_counter() - t0:.2f}s  m1={len(ctx.m1_ts):,} tf={len(ctx.tf_df):,} "
      f"split_m1={ctx.split_idx:,}")

m1_pos = np.arange(len(ctx.m1_ts))

acc: dict[str, float] = collections.Counter()
counts: dict[str, int] = collections.Counter()
orig = {
    "build_tf_signal": eng.build_tf_signal,
    "to_m1": eng._to_m1,
    "atr_m1": eng._atr_m1,
    "kernel": eng._simulate_dispatch,
    "metrics": eng.segment_metrics,
}
orig_compute = ind.compute
compute_keys: list[tuple] = []


def wrap(fn, name):
    def inner(*a, **k):
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            acc[name] += time.perf_counter() - t
            counts[name] += 1
    return inner


def wrap_compute(fn):
    def inner(ind_id, df, params=None, ts=None):
        t = time.perf_counter()
        try:
            return fn(ind_id, df, params, ts=ts)
        finally:
            acc["compute"] += time.perf_counter() - t
            counts["compute"] += 1
            compute_keys.append((ind_id, tuple(sorted((params or {}).items()))))
    return inner


eng.build_tf_signal = wrap(orig["build_tf_signal"], "signal")
eng._to_m1 = wrap(orig["to_m1"], "map_m1")
eng._atr_m1 = wrap(orig["atr_m1"], "atr")
eng._simulate_dispatch = wrap(orig["kernel"], "kernel")
eng.segment_metrics = wrap(orig["metrics"], "metrics")
ind.compute = wrap_compute(orig_compute)

rng = random.Random(cfg.seed)
rows: list[dict] = []
t_all = time.perf_counter()
for n in range(N):
    spec = sample_strategy(rng, cfg, sym)
    h = spec_hash(spec)
    cache = eng.IndicatorCache()
    t = time.perf_counter()
    res = None
    err = None
    try:
        res = eng.run_backtest(spec, ctx, cache)
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"
    dt = (time.perf_counter() - t) * 1000

    long_sig = orig["to_m1"](orig["build_tf_signal"](spec["entry"]["long"], cache, ctx), ctx)
    short_sig = orig["to_m1"](orig["build_tf_signal"](spec["entry"]["short"], cache, ctx), ctx)
    any_sig = ((long_sig | short_sig) == 1) & (ctx.entry_ok == 1)
    opp_is = int(np.count_nonzero(any_sig & (m1_pos < ctx.split_idx)))
    opp_oos = int(np.count_nonzero(any_sig & (m1_pos >= ctx.split_idx)))

    verdict = evaluate(res, cfg.acceptance, cfg.split) if res else {"accepted": False, "reason": err}
    is_m = (res or {}).get("metrics_is") or {}
    oos_m = (res or {}).get("metrics_oos") or {}
    qc_ms = 0.0
    if verdict.get("accepted"):
        t = time.perf_counter()
        quick_checks(spec, ctx, res, cfg.split.quick_checks, seed=int(h[:8], 16))
        qc_ms = (time.perf_counter() - t) * 1000
    rows.append({
        "dt_ms": dt,
        "qc_ms": qc_ms,
        "err": err,
        "is_trades": int(is_m.get("trades", 0)),
        "oos_trades": int(oos_m.get("trades", 0)),
        "reason": verdict["reason"],
        "accepted": bool(verdict.get("accepted")),
        "opp_is": opp_is,
        "opp_oos": opp_oos,
        "n_cond": len(spec["entry"]["long"]) + len(spec["entry"]["short"]),
    })

wall = time.perf_counter() - t_all
mean_total = statistics.mean(r["dt_ms"] for r in rows)
for k, fn in orig.items():
    setattr(eng, {"build_tf_signal": "build_tf_signal", "to_m1": "_to_m1",
                  "atr_m1": "_atr_m1", "kernel": "_simulate_dispatch",
                  "metrics": "segment_metrics"}[k], fn)
ind.compute = orig_compute

print(f"\nwall {wall:.1f}s for {N} attempts -> {N / wall:.2f} attempts/s serial, "
      f"median {statistics.median(r['dt_ms'] for r in rows):.0f} ms, mean {mean_total:.0f} ms")
print("\nstage attribution (mean ms/attempt, share, calls/attempt):")
parts = {k: acc[k] * 1000 / N for k in ("compute", "signal", "map_m1", "atr", "kernel", "metrics")}
for k, v in parts.items():
    print(f"  {k:<8} {v:8.2f} ms {100 * v / mean_total:5.1f}%  calls {counts[k] / N:.2f}")
print(f"  {'other':<8} {mean_total - sum(parts.values()):8.2f} ms "
      f"{100 * (mean_total - sum(parts.values())) / mean_total:5.1f}%")

uniq = len(set(compute_keys))
print(f"\nindicator compute calls {len(compute_keys)}, distinct (id,params) {uniq}, "
      f"reuse {100 * (1 - uniq / max(1, len(compute_keys))):.0f}%")
by_ind = collections.Counter(k[0] for k in compute_keys)
print("most computed ids:", by_ind.most_common(8))

rc = collections.Counter(r["reason"] or "accepted" for r in rows)
print("\nverdicts:", dict(rc.most_common()))
accepted = [r for r in rows if r["accepted"]]
print(f"accept rate {100 * len(accepted) / len(rows):.1f}%")
if accepted:
    print(f"quick_checks on accepted: median {statistics.median(r['qc_ms'] for r in accepted):.0f} ms, "
          f"mean {statistics.mean(r['qc_ms'] for r in accepted):.0f} ms "
          f"= {statistics.mean(r['qc_ms'] for r in accepted) / mean_total:.2f} attempts each")

min_trades = cfg.acceptance.is_gates.min_trades
for k in (1, 2, 4):
    killed = [r for r in rows if r["opp_is"] < min_trades * k]
    if not killed:
        continue
    print(f"screen opp_is < {min_trades * k}: kills {len(killed)}/{len(rows)} "
          f"({100 * len(killed) / len(rows):.0f}%), false kills {sum(r['accepted'] for r in killed)}, "
          f"mean cost {statistics.mean(r['dt_ms'] for r in killed):.0f} ms "
          f"({100 * sum(r['dt_ms'] for r in killed) / sum(r['dt_ms'] for r in rows):.0f}% of wall)")

rej_min = [r for r in rows if (r["reason"] or "").endswith("min_trades")]
print(f"is:min_trades rejects {len(rej_min)}, of those opp_is < min_trades "
      f"{sum(r['opp_is'] < min_trades for r in rej_min)}")
print(f"cond-mask cache entries {len(eng._COND_MASK_CACHE)}; indicator cache {eng.indicator_cache_stats()}")

# thread scaling on the same specs
specs = [sample_strategy(random.Random(7), cfg, sym) for _ in range(40)]
for label, workers in (("serial", 1), ("3 threads", 3)):
    t = time.perf_counter()
    if workers == 1:
        for s in specs:
            eng.run_backtest(s, ctx, eng.IndicatorCache())
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(lambda s: eng.run_backtest(s, ctx, eng.IndicatorCache()), specs))
    el = time.perf_counter() - t
    print(f"{label}: {len(specs) / el:.2f} attempts/s")

print(f"signal bars per attempt (tf): {counts['signal'] / N * 0:.0f}")
(ROOT / "data" / "audit_failfast.json").write_text(json.dumps(rows, indent=1))
