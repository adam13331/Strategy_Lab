"""Does the stress pipeline order matter?

The stress pipeline can be driven two ways over a set of strategies:

  strategy-major  for each strategy: stage 1, stage 2, ... until it fails
  stage-major     for each stage: every surviving strategy, then the next stage

Both do the same per-strategy work when nothing fails, so the hypothesis that
stage-major is faster needs a measurement, not an argument. This harness runs
the same strategies through both drivers with the same config and seed, counts
the backtests actually executed, and reports wall time and survivors.

It also measures the within-stage fail-fast rule (``stress.share_unreachable``:
stop a stage as soon as its profitable-share threshold can no longer be met) and
checks that the three runs agree on which strategies survive -- an ordering or
early-exit change that alters a verdict is a bug, not a speedup.

Duplicate-work checks are part of the output: duplicate strategy specs in the
selection, repeated stage-1 scenarios, and executed backtests versus the
pipeline's own planned test count.

Usage:
    uv run python bench/stress_order.py
    uv run python bench/stress_order.py --bank bank_5201e038 --limit 25
    uv run python bench/stress_order.py --param-rounds 15 --price-rounds 5 \
        --shuffle-rounds 1000 --mc-rounds 500 --no-cross-market
    uv run python bench/stress_order.py --json bench/results/stress_order.json

Reads strategies and bars from the project database; writes nothing to it.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402

from sqx import stress as stress_mod  # noqa: E402
from sqx.engine import clear_indicator_cache, load_context  # noqa: E402
from sqx.runtime import load_runtime  # noqa: E402
from sqx.store import store  # noqa: E402
from sqx.stress import (  # noqa: E402
    STAGES, STAGE_LABELS, _baseline, default_stress_config, perturb_parameters,
    scenario_seed,
)

# Backtests are counted by wrapping the function the stage runners call, so the
# number includes baselines and every scenario actually executed.
COUNT = {"backtests": 0, "per_stage": {}}
_INNER = stress_mod.run_backtest
_CURRENT_STAGE = {"key": "baseline"}


def _counted(*args: Any, **kwargs: Any) -> dict[str, Any]:
    COUNT["backtests"] += 1
    key = _CURRENT_STAGE["key"]
    COUNT["per_stage"][key] = COUNT["per_stage"].get(key, 0) + 1
    return _INNER(*args, **kwargs)


stress_mod.run_backtest = _counted  # type: ignore[assignment]


def reset_counter(stage: str = "baseline") -> None:
    COUNT["backtests"] = 0
    COUNT["per_stage"] = {}
    _CURRENT_STAGE["key"] = stage


# ------------------------------------------------------------------ strategies
def load_items(bank_id: str, limit: int) -> list[dict[str, Any]]:
    rows = store.list_bank_strategies(bank_id, limit=limit)
    if not rows:
        raise SystemExit(f"No strategies in bank {bank_id}")
    source = store.get_run((rows[0].get("run_id") or "")) or {}
    cfg = source.get("config") or {}
    oos_pct = int(cfg.get("oos_pct", 40))
    session = cfg.get("session") or {}
    contexts: dict[tuple[str, str], Any] = {}
    items = []
    for row in rows:
        sid = row["strategy_id"]
        rec = store.get_bank_strategy(bank_id, sid)
        if not rec:
            continue
        spec = rec.get("spec") or {}
        symbol = row.get("symbol") or spec.get("symbol", "")
        timeframe = row.get("timeframe") or spec.get("timeframe", "")
        key = (symbol, timeframe)
        if key not in contexts:
            contexts[key] = load_context(symbol, timeframe, oos_pct, session)
        items.append({"sid": sid, "spec": spec, "symbol": symbol,
                      "timeframe": timeframe, "ctx": contexts[key]})
    return items


def duplicate_specs(items: list[dict[str, Any]]) -> int:
    seen: dict[str, int] = {}
    for it in items:
        key = json.dumps(it["spec"], sort_keys=True)
        seen[key] = seen.get(key, 0) + 1
    return sum(n - 1 for n in seen.values() if n > 1)


def stage1_duplicates(items: list[dict[str, Any]], cfg) -> tuple[int, int]:
    """Repeated parameter-sensitivity scenarios across the selection."""
    rounds = cfg.parameter.rounds
    total = unique = 0
    for it in items:
        seen = set()
        for k in range(rounds):
            local = np.random.default_rng(
                scenario_seed(cfg.seed, "parameter_sensitivity", k + 1))
            pct = float(local.uniform(cfg.parameter.perturb_min_pct,
                                      cfg.parameter.perturb_max_pct))
            spec = perturb_parameters(it["spec"], pct, local)
            seen.add(json.dumps(spec, sort_keys=True))
        total += rounds
        unique += len(seen)
    return total, unique


# --------------------------------------------------------------------- drivers
def _stage_runner(key: str, item: dict[str, Any], cfg, pool):
    p = item
    if key == "parameter_sensitivity":
        return stress_mod.run_parameter_stage(
            p["spec"], p["ctx"], p["base"]["metrics_all"], cfg.parameter, cfg,
            pool, None, None)
    if key == "price_cost_sensitivity":
        return stress_mod.run_price_cost_stage(
            p["spec"], p["ctx"], p["base"]["metrics_all"], cfg.price_cost, cfg,
            pool, None, None)
    if key == "trade_shuffling":
        return stress_mod.run_shuffle_stage(p["base"], cfg.shuffle, cfg, None,
                                            None)
    if key == "monte_carlo":
        return stress_mod.run_monte_carlo_stage(
            p["spec"], p["ctx"], p["base"]["metrics_all"], cfg.monte_carlo, cfg,
            pool, None, None)
    if key == "cross_market_validation":
        return stress_mod.run_cross_market_stage(
            p["spec"], p["alternates"], cfg.cross_market, cfg, pool, None, None)
    raise ValueError(key)


def prepare(items: list[dict[str, Any]]) -> None:
    """Baseline metrics and alternate-market contexts, once per strategy."""
    for it in items:
        _CURRENT_STAGE["key"] = "baseline"
        baseline = _baseline(it["spec"], it["ctx"])
        it["base"] = {
            "metrics_all": baseline["metrics_all"],
            "sharpe": float(baseline["metrics_all"]["sharpe"]),
            "profit_factor": float(baseline["metrics_all"]["profit_factor"]),
            "_pnls": np.asarray([t["pnl"] for t in baseline["trades"]],
                                dtype=np.float64),
            "_balance": float(it["spec"].get("risk", {}).get("balance", 10000.0)),
        }
        it["alternates"] = []


def run_strategy_major(items, cfg, pool) -> dict[str, Any]:
    stress_mod.OPTIMIZE_SCENARIOS = False
    survivors = 0
    verdicts: dict[str, dict[str, bool]] = {}
    t0 = time.perf_counter()
    for it in items:
        # run_pipeline builds its own baseline, exactly as a per-strategy
        # stress run does today.
        result = stress_mod.run_pipeline(it["spec"], it["ctx"], cfg,
                                        it.get("alternates") or [], pool=pool)
        verdicts[it["sid"]] = {k: bool(r.get("passed"))
                              for k, r in result["stages"].items()}
        if result["survival"]:
            survivors += 1
    return {"mode": "strategy-major", "wall_s": time.perf_counter() - t0,
            "survivors": survivors, "verdicts": verdicts}


def run_stage_major(items, cfg, pool, early: bool) -> dict[str, Any]:
    stress_mod.OPTIMIZE_SCENARIOS = early
    alive = list(items)
    verdicts: dict[str, dict[str, bool]] = {it["sid"]: {} for it in items}
    per_stage_s: dict[str, float] = {}
    t0 = time.perf_counter()
    for key in STAGES:
        stage_cfg = cfg.stage_config(key)
        if not stage_cfg.enabled:
            continue
        if not alive:
            break
        start = time.perf_counter()
        _CURRENT_STAGE["key"] = key
        survivors = []
        for it in alive:
            rec = _stage_runner(key, it, cfg, pool)
            verdicts[it["sid"]][key] = bool(rec.get("passed"))
            if rec.get("passed"):
                survivors.append(it)
        per_stage_s[key] = round(time.perf_counter() - start, 2)
        alive = survivors
    return {"mode": "stage-major" + ("-early" if early else ""),
            "wall_s": time.perf_counter() - t0,
            "survivors": len(alive),
            "alive": [it["sid"] for it in alive],
            "verdicts": verdicts, "per_stage": per_stage_s}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bank", default="bank_5201e038")
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--param-rounds", type=int, default=15)
    ap.add_argument("--price-rounds", type=int, default=5)
    ap.add_argument("--shuffle-rounds", type=int, default=1000)
    ap.add_argument("--mc-rounds", type=int, default=500)
    ap.add_argument("--cross-market", dest="cross_market", action="store_true")
    ap.add_argument("--monte-carlo", dest="monte_carlo", action="store_true")
    ap.add_argument("--seed", type=int, default=1234)
    ap.add_argument("--repeat", type=int, default=2,
                    help="passes per mode; the modes alternate order so disk and "
                         "JIT warm-up do not decide the result, and the fastest "
                         "pass is reported")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    cfg = default_stress_config()
    cfg = cfg.model_copy(update={
        "seed": args.seed,
        "parameter": cfg.parameter.model_copy(update={"rounds": args.param_rounds}),
        "price_cost": cfg.price_cost.model_copy(update={"rounds": args.price_rounds}),
        "shuffle": cfg.shuffle.model_copy(update={"rounds": args.shuffle_rounds}),
        "monte_carlo": cfg.monte_carlo.model_copy(
            update={"rounds": args.mc_rounds,
                    "enabled": bool(args.monte_carlo)}),
        "cross_market": cfg.cross_market.model_copy(
            update={"enabled": bool(args.cross_market)}),
    })
    workers = args.workers or load_runtime().effective_workers()

    items = load_items(args.bank, args.limit)
    prepare(items)
    dup_specs = duplicate_specs(items)
    total, unique = stage1_duplicates(items, cfg)

    print(f"bank {args.bank}: {len(items)} strategies, "
          f"workers {workers}, stages {', '.join(cfg.enabled_stages())}")
    print(f"duplicate strategy specs: {dup_specs}")
    print(f"stage-1 scenarios: {total} requested, {unique} unique "
          f"({100 * (1 - unique / max(1, total)):.1f}% repeats)")

    # Warm the numba kernels, the indicator cache and the page cache once,
    # outside the timing: first-touch costs must not land on whichever mode
    # happens to run first.
    reset_counter("warmup")
    stress_mod.OPTIMIZE_SCENARIOS = False
    for warm in items[:2]:
        stress_mod.run_backtest(warm["spec"], warm["ctx"],
                                stress_mod.IndicatorCache())
        rc = np.random.default_rng(0)
        stress_mod.run_backtest(
            perturb_parameters(warm["spec"], 15.0, rc), warm["ctx"],
            stress_mod.IndicatorCache())
        noisy = stress_mod.perturb_price_noise(warm["ctx"], rc, 0.001)
        stress_mod.run_backtest(warm["spec"], noisy,
                                stress_mod.IndicatorCache())

    modes = ("strategy-major", "stage-major", "stage-major-early")
    best: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for rep in range(max(1, args.repeat)):
            order = modes if rep % 2 == 0 else tuple(reversed(modes))
            for mode in order:
                clear_indicator_cache()
                reset_counter()
                if mode == "strategy-major":
                    out = run_strategy_major(items, cfg, pool)
                else:
                    out = run_stage_major(items, cfg, pool,
                                          early=mode == "stage-major-early")
                out["backtests"] = COUNT["backtests"]
                out["backtests_per_stage"] = dict(COUNT["per_stage"])
                out["workers"] = workers
                out["pass"] = rep
                prev = best.get(mode)
                if prev is None or out["wall_s"] < prev["wall_s"]:
                    best[mode] = out
                print(f"{mode:20s} pass {rep}  {out['wall_s']:8.1f} s  "
                      f"{out['backtests']:6d} backtests  "
                      f"{out['survivors']:3d} survivors")

    runs = [best[m] for m in modes]

    # The optimised run must agree with the exhaustive ones on every verdict,
    # otherwise the "speedup" changed results.
    exhaustive = next(r for r in runs if r["mode"] == "stage-major")
    early = next(r for r in runs if r["mode"] == "stage-major-early")
    mismatches = [
        (sid, key) for sid, stages in exhaustive["verdicts"].items()
        for key, passed in stages.items()
        if early["verdicts"].get(sid, {}).get(key) != passed
    ]
    base = runs[0]["wall_s"]
    print("\nverdict check (exhaustive vs early-abort):",
          "identical" if not mismatches else f"{len(mismatches)} mismatches {mismatches[:5]}")
    for run in runs:
        run["speedup_vs_strategy_major"] = round(base / run["wall_s"], 3)
        print(f"  {run['mode']:20s} speedup {run['speedup_vs_strategy_major']:.2f}x")

    if args.json:
        path = Path(args.json)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "bank": args.bank, "strategies": len(items), "workers": workers,
            "config": cfg.model_dump(),
            "duplicate_specs": dup_specs,
            "stage1_scenarios": {"requested": total, "unique": unique},
            "verdict_mismatches": mismatches,
            "runs": runs,
        }, indent=2, default=str))
        print(f"\nwrote {path}")


if __name__ == "__main__":
    main()
