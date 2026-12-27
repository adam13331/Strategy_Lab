"""Parameter optimisation for stored strategies.

Both tools here re-run one stored spec with a set of parameter variants on a
single ``Context``.  They never select on out-of-sample data: the ranking metric
is computed on the in-sample region, and the OOS numbers are reported next to it
for information.

* **Optimiser** — grid/random search over the integer indicator parameters the
  spec already uses, ranked by a chosen IS metric (SQX's "simple optimiser").
* **Optimization profile** — the Robert Pardo style check: perturb every numeric
  parameter by +/- ``pct`` and ask how much of the resulting parameter space is
  profitable and how uniform it is (SQX's "Opt. Profile / Sys. Param.
  Permutation" cross-check).
"""

from __future__ import annotations

import copy
import itertools
import math
import random
from typing import Any, Iterable

from pydantic import BaseModel, Field

from . import conditions
from .engine import (Context, IndicatorCache, execution_timeframe, load_context,
                     run_backtest)
from .indicators import INDICATORS
from .store import store
from .strategy import all_exit_conditions

# Metrics a caller may rank by.  ``lower`` means smaller is better.
SORT_METRICS: dict[str, bool] = {
    "sharpe": False,
    "return_dd": False,
    "net_return": False,
    "profit_factor": False,
    "win_rate": False,
    "trades": False,
    "max_dd": True,
    "stagnation_days": True,
}

SEGMENTS = ("is", "oos", "all")


class OptimizeRequest(BaseModel):
    strategy_id: str
    bank_id: str = ""
    metric: str = "sharpe"
    max_variants: int = Field(24, ge=2, le=200)
    max_params: int = Field(4, ge=1, le=8)
    seed: int = 2026

    @property
    def sort_key(self) -> str:
        return self.metric if self.metric in SORT_METRICS else "sharpe"


class ProfileRequest(BaseModel):
    strategy_id: str
    bank_id: str = ""
    rounds: int = Field(40, ge=5, le=400)
    pct: float = Field(15.0, ge=1.0, le=50.0)
    min_profitable_pct: float = Field(60.0, ge=0.0, le=100.0)
    min_uniformity: float = Field(0.3, ge=0.0, le=1.0)
    seed: int = 2026


def load_record(bank_id: str, strategy_id: str) -> dict[str, Any]:
    """Bank copy first, then the generation record (same order as the UI)."""
    rec = store.get_bank_strategy(bank_id, strategy_id) if bank_id else None
    if rec is None:
        rec = store.get_strategy(strategy_id)
    if not rec:
        raise ValueError(f"Unknown strategy: {strategy_id}")
    return rec


def _conditions(spec: dict[str, Any]) -> Iterable[dict[str, Any]]:
    entry = spec.get("entry") or {}
    for side in ("long", "short"):
        yield from entry.get(side) or []
    yield from all_exit_conditions(spec.get("exit") or {})


def _targets(spec: dict[str, Any]) -> dict[tuple[str, str], Any]:
    """Integer indicator parameters this spec actually uses, with their value.

    Every ref of every condition is visited, so a v2 rule tunes both of its
    blocks (``param_refs`` returns the live dicts, not copies).
    """
    out: dict[tuple[str, str], Any] = {}
    for c in _conditions(spec):
        for ind_id, params in conditions.param_refs(c):
            ind = INDICATORS.get(ind_id)
            if ind is None:
                continue
            for p in ind.params:
                if p.text or p.choices or not p.integer:
                    continue
                value = params.get(p.name)
                if value is None:
                    continue
                out[(ind.id, p.name)] = value
    return out


def _grid_values(indicator_id: str, name: str, current: Any) -> list[int]:
    """A coarse grid around the current value, clipped to the catalogue range."""
    ind = INDICATORS[indicator_id]
    p = next((p for p in ind.params if p.name == name), None)
    if p is None:
        return [int(round(float(current)))]
    base = int(round(float(current)))
    lo = max(int(round(p.min)), int(round(base * 0.6)))
    hi = min(int(round(p.max)), max(lo + 1, int(round(base * 1.6))))
    if hi <= lo:
        return [base]
    steps = 4
    values = sorted({int(round(lo + (hi - lo) * k / steps)) for k in range(steps + 1)})
    return [v for v in values if p.min <= v <= p.max] or [base]


def _apply(spec: dict[str, Any], combo: dict[tuple[str, str], Any]) -> dict[str, Any]:
    out = copy.deepcopy(spec)
    for c in _conditions(out):
        if not isinstance(c, dict):
            continue
        # ``param_refs`` walks both sides of a v2 rule and returns the live
        # params dict, so the new value lands in the caller's copy.
        for indicator_id, params in conditions.param_refs(c):
            for (target, name), value in combo.items():
                if indicator_id == target and name in params:
                    params[name] = value
    return out


def _metric(result: dict[str, Any], segment: str, key: str) -> float | None:
    metrics = result.get(f"metrics_{segment}") or {}
    value = metrics.get(key)
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        return float(value)
    return None


def _rank_key(req: OptimizeRequest):
    lower = SORT_METRICS[req.sort_key]

    def key(row: dict[str, Any]):
        value = row.get("metrics_is", {}).get(req.sort_key)
        if not isinstance(value, (int, float)):
            return (1, 0.0)
        return (0, -float(value) if not lower else float(value))

    return key


def _context_for(record: dict[str, Any], spec: dict[str, Any], oos_pct: int = 40
                 ) -> Context:
    signal_tf = record.get("timeframe") or spec.get("timeframe")
    return load_context(
        record.get("symbol") or spec.get("symbol"),
        signal_tf,
        oos_pct,
        spec.get("session") or {},
        execution_timeframe=execution_timeframe(
            signal_tf, (spec.get("meta") or {}).get("precision")),
        purge_days=2,
    )


def _combos(req: OptimizeRequest, targets: dict[tuple[str, str], Any],
            seed: int) -> list[dict[tuple[str, str], Any]]:
    keys = list(targets)[: req.max_params]
    grids = {k: _grid_values(k[0], k[1], targets[k]) for k in keys}
    baseline = {k: targets[k] for k in keys}
    total = 1
    for k in keys:
        total *= len(grids[k])
    if total <= req.max_variants:
        combos = [dict(zip(keys, values)) for values in itertools.product(
            *(grids[k] for k in keys))]
    else:  # random sample of the grid; always include the current values
        rng = random.Random(seed)
        combos = [baseline]
        seen = {tuple(sorted(baseline.items()))}
        tries = 0
        while len(combos) < req.max_variants and tries < req.max_variants * 50:
            tries += 1
            combo = {k: rng.choice(grids[k]) for k in keys}
            sig = tuple(sorted(combo.items()))
            if sig in seen:
                continue
            seen.add(sig)
            combos.append(combo)
    if not any(c == baseline for c in combos):
        combos.insert(0, baseline)
    return combos


def optimize(req: OptimizeRequest) -> dict[str, Any]:
    record = load_record(req.bank_id, req.strategy_id)
    spec = record.get("spec") or {}
    targets = _targets(spec)
    if not targets:
        raise ValueError("This strategy has no integer indicator parameters to optimise")
    ctx = _context_for(record, spec)
    cache = IndicatorCache()
    combos = _combos(req, targets, req.seed)
    rows: list[dict[str, Any]] = []
    for combo in combos:
        variant = _apply(spec, combo)
        try:
            result = run_backtest(variant, ctx, cache)
        except Exception:  # noqa: BLE001 - one bad variant must not stop the sweep
            continue
        rows.append({
            "params": {f"{kind}.{name}": value
                       for (kind, name), value in combo.items()},
            "metrics_is": result.get("metrics_is") or {},
            "metrics_oos": result.get("metrics_oos") or {},
        })
    if not rows:
        raise ValueError("No parameter variant produced a backtest")
    baseline = next((r for r in rows
                     if all(v == targets[(k.split(".", 1)[0], k.split(".", 1)[1])]
                            for k, v in r["params"].items())), rows[0])
    ranked = sorted(rows, key=_rank_key(req))
    best = ranked[0]
    return {
        "strategy_id": req.strategy_id,
        "metric": req.sort_key,
        "segment": "is",
        "baseline": baseline,
        "rows": ranked[:12],
        "best": {
            "params": best["params"],
            "metrics_is": best["metrics_is"],
            "metrics_oos": best["metrics_oos"],
            "spec": _apply(spec, {
                (k.split(".", 1)[0], k.split(".", 1)[1]): v
                for k, v in best["params"].items()}),
        },
        "variants": len(rows),
    }


def _perturb(spec: dict[str, Any], rng: random.Random, pct: float) -> dict[str, Any]:
    out = copy.deepcopy(spec)
    for c in _conditions(out):
        if not isinstance(c, dict):
            continue
        for ind_id, params in conditions.param_refs(c):
            ind = INDICATORS.get(ind_id)
            if ind is None:
                continue
            for p in ind.params:
                value = params.get(p.name)
                if value is None or p.text or p.choices:
                    continue
                factor = 1.0 + rng.uniform(-pct, pct) / 100.0
                if p.integer:
                    params[p.name] = max(int(round(p.min)),
                                         min(int(round(p.max)),
                                             int(round(float(value) * factor))))
                else:
                    params[p.name] = round(
                        max(p.min, min(p.max, float(value) * factor)), 6)
    return out


def optimization_profile(req: ProfileRequest) -> dict[str, Any]:
    record = load_record(req.bank_id, req.strategy_id)
    spec = record.get("spec") or {}
    ctx = _context_for(record, spec)
    cache = IndicatorCache()
    base = run_backtest(spec, ctx, cache)
    rng = random.Random(req.seed)
    results = [base]
    for _ in range(req.rounds):
        try:
            results.append(run_backtest(_perturb(spec, rng, req.pct), ctx, cache))
        except Exception:  # noqa: BLE001
            continue
    nets = [float((r.get("metrics_is") or {}).get("net_return", 0.0) or 0.0)
            for r in results]
    sharpes = [float((r.get("metrics_is") or {}).get("sharpe", 0.0) or 0.0)
               for r in results]
    n = len(nets)
    positive = 100.0 * sum(1 for v in nets if v > 0) / n if n else 0.0
    mean = sum(nets) / n if n else 0.0
    std = (sum((v - mean) ** 2 for v in nets) / n) ** 0.5 if n else 0.0
    # Uniformity: 1 when every run is identical, 0 when dispersion swamps the
    # mean.  Negative means are never uniform, however tight they are.
    uniformity = 0.0 if mean <= 0 else max(0.0, min(1.0, 1.0 - std / mean))
    checks = [
        {"name": "profitable share", "value": round(positive, 2),
         "threshold": req.min_profitable_pct, "op": ">=",
         "passed": positive >= req.min_profitable_pct},
        {"name": "average profit", "value": round(mean, 4),
         "threshold": 0.0, "op": ">", "passed": mean > 0},
        {"name": "uniformity", "value": round(uniformity, 4),
         "threshold": req.min_uniformity, "op": ">=",
         "passed": uniformity >= req.min_uniformity},
    ]
    return {
        "strategy_id": req.strategy_id,
        "rounds": n - 1,
        "pct": req.pct,
        "baseline": {
            "net_return": (base.get("metrics_is") or {}).get("net_return"),
            "sharpe": (base.get("metrics_is") or {}).get("sharpe"),
        },
        "share_profitable": round(positive, 2),
        "mean_net_return": round(mean, 4),
        "median_net_return": round(sorted(nets)[n // 2], 4) if n else 0.0,
        "std_net_return": round(std, 4),
        "median_sharpe": round(sorted(sharpes)[n // 2], 4) if n else 0.0,
        "uniformity": round(uniformity, 4),
        "checks": checks,
        "passed": all(c["passed"] for c in checks),
    }
