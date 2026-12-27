"""Seed, percentile and aggregation helpers shared by the stages."""

from __future__ import annotations

import copy
import math
from typing import Any, Callable

import numpy as np

from ..indicators import INDICATORS
from ..strategy import all_exit_conditions
from .config import *  # noqa: F401,F403

__all__ = [
    "scenario_seed",
    "_pct",
    "_distribution",
    "_drop_pct",
    "_profitable_share",
    "_check",
    "OPTIMIZE_SCENARIOS",
    "share_unreachable",
    "adaptive_reject",
    "_run_batch",
    "_stage_record",
    "METRIC_KEYS",
    "_pct",
    "summarize",
    "_clamp_param",
    "_jitter_condition",
    "jitter_spec",
    "merge_stage_metrics",
]

# ------------------------------------------------------------------- utilities
def scenario_seed(base: int, stage: str, index: int) -> int:
    return (int(base) * 1_000_003 + STAGES.index(stage) * 100_003
            + int(index))


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


def _distribution(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p05": 0.0, "median": 0.0, "p95": 0.0,
                "min": 0.0, "max": 0.0, "mean": 0.0}
    arr = np.asarray(values, dtype=np.float64)
    return {
        "p05": round(float(np.percentile(arr, 5)), 4),
        "median": round(float(np.percentile(arr, 50)), 4),
        "p95": round(float(np.percentile(arr, 95)), 4),
        "min": round(float(arr.min()), 4),
        "max": round(float(arr.max()), 4),
        "mean": round(float(arr.mean()), 4),
    }


def _drop_pct(baseline: float, stressed: float) -> float:
    """Percentage fall from baseline, never negative."""
    if baseline > 0:
        return max(0.0, (baseline - stressed) / baseline * 100.0)
    return 0.0 if stressed >= baseline else 100.0


def _profitable_share(metrics: list[dict[str, Any]]) -> float:
    if not metrics:
        return 0.0
    return 100.0 * sum(1 for m in metrics if m.get("net_return", 0.0) > 0) / len(metrics)


def _check(name: str, value: float, threshold: float,
           op: Literal["<=", ">=", ">"], unit: str = "") -> dict[str, Any]:
    if op == "<=":
        ok = value <= threshold
    elif op == ">=":
        ok = value >= threshold
    else:
        ok = value > threshold
    return {"name": name, "value": round(float(value), 4),
            "threshold": round(float(threshold), 4), "op": op,
            "unit": unit, "passed": bool(ok)}


# Within-stage fail-fast: a stage whose pass rule is a share threshold is
# already lost once too many scenarios have failed, so stop paying for the
# rest of its rounds. Set to False to reproduce the exhaustive pipeline (the
# bench harness does this to measure the saving).
OPTIMIZE_SCENARIOS = True


def share_unreachable(results: list[dict[str, Any]], total: int,
                      min_pct: float, key: str = "net_return") -> bool:
    """True when no completion of this stage can reach ``min_pct`` profitable.

    The best possible outcome is that every remaining round is profitable, so
    the verdict is decided as soon as even that cannot pass.
    """
    if not OPTIMIZE_SCENARIOS or total <= 0 or not results:
        return False
    ok = sum(1 for r in results if float(r.get(key, 0.0)) > 0)
    remaining = max(0, int(total) - len(results))
    return 100.0 * (ok + remaining) / int(total) < float(min_pct)


def adaptive_reject(results: list[dict[str, Any]], total: int,
                    min_pct: float, key: str = "net_return",
                    min_batch: int = 10, z: float = 1.96) -> bool:
    """True when the first results are clearly below the pass threshold.

    This is a statistical early reject, not a mathematical proof.  It uses the
    upper bound of a Wilson score interval: if even the optimistic upper bound
    of the profitable share is below ``min_pct``, the stage is very unlikely to
    recover.  The first batch is always allowed to finish.
    """
    if not OPTIMIZE_SCENARIOS or total <= 0 or not results:
        return False
    n = len(results)
    if n < min(min_batch, total):
        return False
    ok = sum(1 for r in results if float(r.get(key, 0.0)) > 0)
    p = ok / n
    threshold = float(min_pct) / 100.0
    if p >= threshold:
        return False
    denom = 1.0 + z * z / n
    centre = p + z * z / (2.0 * n)
    margin = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)
    upper = (centre + margin) / denom
    return upper < threshold


def _run_batch(fn: Callable[[int], dict[str, Any]], indices: list[int],
               pool, batch: int, stage_key: str,
               progress: Callable[[str, int], None] | None,
               stop_event,
               abort: Callable[[list[dict[str, Any]]], bool] | None = None,
               adaptive: Callable[[list[dict[str, Any]]], bool] | None = None,
               ) -> list[dict[str, Any]]:
    """Evaluate independent scenarios, keeping peak memory bounded.

    ``abort`` is polled after every chunk; returning True stops the stage with
    the scenarios computed so far (fail-fast inside a stage).  ``adaptive`` is
    the softer early-reject rule: it can stop a stage when the first results
    are clearly bad, even if a perfect remainder could still pass.
    """
    out: list[dict[str, Any]] = []
    for start in range(0, len(indices), batch):
        if stop_event is not None and stop_event.is_set():
            break
        chunk = indices[start:start + batch]
        if pool is None:
            results = [fn(k) for k in chunk]
        else:
            futures = [pool.submit(fn, k) for k in chunk]
            results = [f.result() for f in futures]
        out.extend(results)
        if progress:
            progress(stage_key, len(results))
        if abort is not None and abort(out):
            break
        if adaptive is not None and adaptive(out):
            break
    return out


def _stage_record(key: str, passed: bool, checks: list[dict[str, Any]],
                  tests_requested: int, metrics: list[dict[str, Any]],
                  extra: dict[str, Any] | None = None,
                  status: str | None = None,
                  tests_run_override: int | None = None) -> dict[str, Any]:
    checks_passed = sum(1 for c in checks if c["passed"])
    return {
        "stage": key,
        "label": STAGE_LABELS.get(key, key),
        "status": status or ("passed" if passed else "failed"),
        "passed": bool(passed),
        "tests_requested": int(tests_requested),
        "tests_run": int(tests_run_override if tests_run_override is not None
                         else len(metrics)),
        "checks": checks,
        "checks_passed": checks_passed,
        "checks_total": len(checks),
        "pass_rate": round(checks_passed / len(checks), 4) if checks else 0.0,
        "metrics": summarize(metrics) if metrics else {},
        "extra": extra or {},
    }


METRIC_KEYS = ["trades", "net_return", "max_dd", "return_dd", "sharpe",
               "stagnation_days", "profit_factor", "win_rate", "avg_trade"]


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


def summarize(metrics: list[dict[str, Any]]) -> dict[str, Any]:
    """Percentile summary of a list of scenario metric dicts."""
    out: dict[str, Any] = {}
    for key in METRIC_KEYS:
        vals = [float(m.get(key, 0.0)) for m in metrics]
        if not vals:
            out[key] = {"p05": 0.0, "median": 0.0, "p95": 0.0,
                        "min": 0.0, "max": 0.0, "mean": 0.0}
            continue
        out[key] = {
            "p05": round(_pct(vals, 5), 4),
            "median": round(_pct(vals, 50), 4),
            "p95": round(_pct(vals, 95), 4),
            "min": round(min(vals), 4),
            "max": round(max(vals), 4),
            "mean": round(float(np.mean(vals)), 4),
        }
    return out


def _clamp_param(ind_id: str, name: str, value: float) -> float | int:
    ind = INDICATORS.get(ind_id)
    if ind:
        for p in ind.params:
            if p.name == name:
                value = min(max(value, p.min), p.max)
                return int(round(value)) if p.integer else float(value)
    return int(round(value)) if float(value).is_integer() else float(value)


def _jitter_condition(c: dict[str, Any], pct: float,
                      rng: np.random.Generator) -> None:
    params = c.get("params") or {}
    ind_id = c.get("indicator", "")
    ind = INDICATORS.get(ind_id)
    fixed = {p.name for p in ind.params if p.choices or p.text} if ind else set()
    for name, value in list(params.items()):
        if name in fixed or not isinstance(value, (int, float)):
            continue
        factor = 1.0 + rng.uniform(-pct / 100.0, pct / 100.0)
        candidate = float(value) * factor
        if candidate <= 0:
            candidate = max(0.01, abs(float(value)) * 0.01)
        params[name] = _clamp_param(ind_id, name, candidate)


def jitter_spec(spec: dict[str, Any], pct: float,
                rng: np.random.Generator) -> dict[str, Any]:
    """Randomize indicator and ATR parameters by +/- pct percent."""
    out = copy.deepcopy(spec)
    for side in ("long", "short"):
        for c in out.get("entry", {}).get(side, []):
            _jitter_condition(c, pct, rng)
    for c in all_exit_conditions(out.get("exit", {})):
        _jitter_condition(c, pct, rng)
    ex = out.get("exit", {})
    for key in ("stop_loss", "take_profit", "trailing"):
        block = ex.get(key)
        if not isinstance(block, dict) or block.get("mode") == "none":
            continue
        factor = 1.0 + rng.uniform(-pct / 100.0, pct / 100.0)
        if "atr_period" in block:
            block["atr_period"] = max(
                2, int(round(float(block["atr_period"]) * factor)))
        if "atr_mult" in block:
            block["atr_mult"] = max(
                0.1, float(block["atr_mult"]) * factor)
    return out


def merge_stage_metrics(stages: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Merge the per-stage scenario summaries for bank storage/display."""
    pooled = [s.get("metrics", {}) for s in stages.values()
              if s.get("metrics")]
    out: dict[str, Any] = {}
    for key in METRIC_KEYS:
        medians = [float(m.get(key, {}).get("median", 0.0)) for m in pooled]
        p05 = [float(m.get(key, {}).get("p05", 0.0)) for m in pooled]
        out[key] = {
            "median": round(sum(medians) / len(medians), 4) if medians else 0.0,
            "p05": round(min(p05), 4) if p05 else 0.0,
        }
    return out
