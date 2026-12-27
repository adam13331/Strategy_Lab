"""Ordered execution of the enabled stages."""

from __future__ import annotations

from typing import Any, Callable

import numpy as np

from ..engine import Context
from .config import EXECUTION_ORDER, OPTIONAL_STAGES, STAGE_LABELS, STAGES, StressConfig
from .stages import *
from .tools import merge_stage_metrics

__all__ = [
    "run_pipeline",
]

# ------------------------------------------------------------------- pipeline
def run_pipeline(spec: dict[str, Any], ctx: Context, cfg: StressConfig,
                 alternates: list[tuple[str, Context]] | None = None,
                 pool=None,
                 progress: Callable[[str, int], None] | None = None,
                 stop_event=None) -> dict[str, Any]:
    """Run the enabled stages in order, stopping at the first failed stage."""
    alternates = alternates or []
    baseline = _baseline(spec, ctx)
    base = {
        "metrics_all": baseline["metrics_all"],
        "sharpe": float(baseline["metrics_all"]["sharpe"]),
        "profit_factor": float(baseline["metrics_all"]["profit_factor"]),
        "_pnls": np.asarray([t["pnl"] for t in baseline["trades"]],
                            dtype=np.float64),
        "_balance": float(spec.get("risk", {}).get("balance", 10_000.0)),
    }
    stages: dict[str, dict[str, Any]] = {}
    all_passed = True
    tests_run = 0

    runners = {
        "parameter_sensitivity": lambda: run_parameter_stage(
            spec, ctx, base["metrics_all"], cfg.parameter, cfg, pool,
            progress, stop_event),
        "price_cost_sensitivity": lambda: run_price_cost_stage(
            spec, ctx, base["metrics_all"], cfg.price_cost, cfg, pool,
            progress, stop_event),
        "trade_shuffling": lambda: run_shuffle_stage(
            base, cfg.shuffle, cfg, progress, stop_event),
        "monte_carlo": lambda: run_monte_carlo_stage(
            spec, ctx, base["metrics_all"], cfg.monte_carlo, cfg, pool,
            progress, stop_event),
        "cross_market_validation": lambda: run_cross_market_stage(
            spec, alternates, cfg.cross_market, cfg, pool, progress,
            stop_event),
        "trade_skipping": lambda: run_skip_trades_stage(
            base, cfg.skip_trades, cfg, progress, stop_event),
        "block_randomization": lambda: run_block_randomize_stage(
            base, cfg.block_randomize, cfg, progress, stop_event),
        "execution_degradation": lambda: run_degrade_execution_stage(
            base, cfg.degrade_execution, cfg, progress, stop_event),
        "starting_bar": lambda: run_start_bar_stage(
            spec, ctx, base["metrics_all"], cfg.start_bar, cfg, pool,
            progress, stop_event),
        "spread_slippage": lambda: run_spread_slippage_stage(
            spec, ctx, cfg.spread_slippage, cfg, pool, progress, stop_event),
    }

    stopped = False
    for key in EXECUTION_ORDER:
        stage_cfg = cfg.stage_config(key)
        if not stage_cfg.enabled:
            if key in OPTIONAL_STAGES:
                continue
            stages[key] = {
                "stage": key, "label": STAGE_LABELS[key], "status": "skipped",
                "passed": False, "tests_requested": 0, "tests_run": 0,
                "checks": [], "checks_passed": 0, "checks_total": 0,
                "pass_rate": 0.0, "metrics": {}, "extra": {},
            }
            continue
        if stopped:
            stages[key] = {
                "stage": key, "label": STAGE_LABELS[key], "status": "stopped",
                "passed": False, "tests_requested": 0, "tests_run": 0,
                "checks": [], "checks_passed": 0, "checks_total": 0,
                "pass_rate": 0.0, "metrics": {}, "extra": {},
            }
            continue
        if not all_passed:
            stages[key] = {
                "stage": key, "label": STAGE_LABELS[key], "status": "not_run",
                "passed": False, "tests_requested": 0, "tests_run": 0,
                "checks": [], "checks_passed": 0, "checks_total": 0,
                "pass_rate": 0.0, "metrics": {}, "extra": {},
            }
            continue

        result = runners[key]()
        stages[key] = result
        tests_run += int(result.get("tests_run", 0))
        if result.get("status") == "stopped":
            stopped = True
        if not result.get("passed"):
            all_passed = False

    # Report stages in the canonical order, even though execution uses the
    # cheapest-first order above.
    stages = {k: stages[k] for k in STAGES if k in stages}
    enabled = cfg.enabled_stages()
    survival = bool(all_passed and enabled
                    and all(stages[k].get("passed") for k in enabled))
    checks_total = sum(int(s.get("checks_total", 0)) for s in stages.values())
    checks_passed = sum(int(s.get("checks_passed", 0)) for s in stages.values())
    return {
        "survival": survival,
        "stages": stages,
        "baseline": baseline["metrics_all"],
        "metrics": merge_stage_metrics(stages),
        "tests_run": tests_run,
        "checks_passed": checks_passed,
        "checks_total": checks_total,
        "pass_rate": round(checks_passed / checks_total, 4)
        if checks_total else 0.0,
    }
