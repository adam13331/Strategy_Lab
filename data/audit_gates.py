"""Gates for the ranked plan: A3 (bounded caches), A4 (hit rate), A6 (kernel share).

Runs N attempts of the real generation loop (sample -> backtest -> gates) against
one context and a shared indicator cache, and reports:

  A3  indicator-cache bytes/entries vs budget, condition-mask entries vs cap
  A4  indicator-cache hit rate at fixed attempt counts (target: >= 80% by 200)
  A6  share of the attempt spent inside the numba simulation kernel

Usage: .venv/bin/python data/audit_gates.py [attempts] [symbol] [timeframe]
"""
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

st.DB_PATH = pathlib.Path(tempfile.mkdtemp()) / "gates.duckdb"

from sqx import engine, indicators  # noqa: E402
from sqx.engine import IndicatorCache, load_context, passes, run_backtest  # noqa: E402
from sqx.strategy import default_config, sample_strategy, spec_hash  # noqa: E402

ATTEMPTS = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
SYMBOL = (sys.argv[2] if len(sys.argv) > 2 else "USDJPY").upper()
TIMEFRAME = (sys.argv[3] if len(sys.argv) > 3 else "H4").upper()
SESSION = {"start_hour": 0, "end_hour": 23, "days": [0, 1, 2, 3, 4],
           "close_at_end": True}
CHECKPOINTS = [50, 100, 200, 400, 800, 1200, 1600, 2000, 2500, 3000, 4000]

ctx = load_context(SYMBOL, TIMEFRAME, 40, SESSION,
                   execution_timeframe=TIMEFRAME, purge_days=2)
cfg = default_config([SYMBOL])
gates_is = cfg.acceptance.is_gates.model_dump()
gates_oos = cfg.acceptance.oos_gates.model_dump()
rng = random.Random(7)
cache = IndicatorCache()

kernel = {"ms": 0.0}
real_simulate = engine._simulate


def timed_simulate(*a, **kw):
    start = time.perf_counter()
    try:
        return real_simulate(*a, **kw)
    finally:
        kernel["ms"] += (time.perf_counter() - start) * 1000.0


engine._simulate = timed_simulate

attempt_ms: list[float] = []
snapshots: list[dict] = []
verdicts: dict[str, int] = {}
wall = time.perf_counter()

for attempt in range(1, ATTEMPTS + 1):
    spec = sample_strategy(rng, cfg, SYMBOL)
    spec_hash(spec)
    start = time.perf_counter()
    result = run_backtest(spec, ctx, cache)
    attempt_ms.append((time.perf_counter() - start) * 1000.0)
    ok_is, why_is = passes(result["metrics_is"], gates_is)
    ok_oos, why_oos = passes(result["metrics_oos"], gates_oos)
    if not ok_is:
        key = f"is:{why_is}"
    elif not ok_oos:
        key = f"oos:{why_oos}"
    elif not (result["metrics_is"]["trades"] and result["metrics_oos"]["trades"]):
        key = "no_trades"
    else:
        key = "accepted"
    verdicts[key] = verdicts.get(key, 0) + 1

    if attempt in CHECKPOINTS:
        stats = engine.indicator_cache_stats()
        calls = stats["hits"] + stats["misses"]
        snapshots.append({
            "attempt": attempt,
            "indicator_entries": stats["entries"],
            "indicator_mb": round(stats["bytes"] / 1048576.0, 1),
            "budget_mb": round(stats["budget"] / 1048576.0, 1),
            "hits": stats["hits"],
            "misses": stats["misses"],
            "hit_rate_pct": round(100.0 * stats["hits"] / calls, 1) if calls else 0.0,
            "mask_entries": len(engine._COND_MASK_CACHE),
            "mask_cap": engine._COND_MASK_MAX,
            "kernel_share_pct": round(100.0 * kernel["ms"] /
                                      max(1e-9, sum(attempt_ms)), 1),
        })
        print(f"attempt {attempt:5d}  hit {snapshots[-1]['hit_rate_pct']:5.1f}%  "
              f"ind {snapshots[-1]['indicator_mb']:6.1f}/{snapshots[-1]['budget_mb']:.0f} MB  "
              f"masks {snapshots[-1]['mask_entries']:5d}/{engine._COND_MASK_MAX}  "
              f"kernel {snapshots[-1]['kernel_share_pct']:4.1f}%", flush=True)

engine._simulate = real_simulate
elapsed = time.perf_counter() - wall
final = snapshots[-1] if snapshots else {}
summary = {
    "symbol": SYMBOL, "timeframe": TIMEFRAME, "attempts": ATTEMPTS,
    "elapsed_s": round(elapsed, 1),
    "attempts_per_s": round(ATTEMPTS / elapsed, 2),
    "mean_ms": round(statistics.mean(attempt_ms), 1),
    "median_ms": round(statistics.median(attempt_ms), 1),
    "p95_ms": round(sorted(attempt_ms)[int(0.95 * len(attempt_ms))], 1),
    "hit_rate_by_attempt": {s["attempt"]: s["hit_rate_pct"] for s in snapshots},
    "kernel_share_pct": final.get("kernel_share_pct"),
    "indicator_mb": final.get("indicator_mb"),
    "budget_mb": final.get("budget_mb"),
    "indicator_entries": final.get("indicator_entries"),
    "mask_entries": final.get("mask_entries"),
    "mask_cap": engine._COND_MASK_MAX,
    "verdicts": dict(sorted(verdicts.items(), key=lambda kv: -kv[1])),
    "snapshots": snapshots,
}
(ROOT / "data" / "gates.json").write_text(json.dumps(summary, indent=2))
print(json.dumps({k: v for k, v in summary.items() if k != "snapshots"}, indent=2))
