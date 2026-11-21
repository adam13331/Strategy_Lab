"""Acceptance logic for one backtest result.

Three things happen here, in the order StrategyQuant X applies them:

1. **In-sample gates.** The strategy must clear ``Acceptance.is_gates`` on the
   in-sample region. Out-of-sample is a holdout: it is reported, not used to
   reject, unless a project opts back in with ``oos_report_only = False``.
2. **Decay gates.** OOS/IS ratios of net return, Sharpe, return/DD and profit
   factor, each with its own minimum (0 = off).
3. **Quick cross-checks.** The cheap builder-time filters: does the strategy
   survive starting from a different bar, doubling costs, and missing trades?

The module is free of run-loop concerns: it takes a ``run_backtest`` result and
returns a verdict, so the CLI, the API and revalidation can all reuse it.
"""

from __future__ import annotations

from typing import Any, Callable

import numpy as np

from .engine import passes
from .metrics import Segment, TradeSet, compute as compute_metrics
from .strategy import Acceptance, QuickChecks, SplitPlan

# OOS/IS pairs: metric name -> Acceptance field holding the minimum ratio.
DECAY_GATES: tuple[tuple[str, str], ...] = (
    ("net_return", "min_oos_is_net_return"),
    ("sharpe", "min_oos_is_sharpe"),
    ("return_dd", "min_oos_is_return_dd"),
    ("profit_factor", "min_oos_is_profit_factor"),
)


def ratio(value: float | None, base: float | None) -> float | None:
    """``value / base`` with SQX's safe-division idea: None, never an error."""
    try:
        b = float(base) if base is not None else 0.0
        v = float(value) if value is not None else 0.0
    except (TypeError, ValueError):
        return None
    if b == 0:
        return None
    return round(v / b, 4)


def decay_ratios(result: dict[str, Any]) -> dict[str, float | None]:
    """OOS/IS ratios for the decay-gate metrics."""
    is_m = result.get("metrics_is") or {}
    oos = result.get("metrics_oos") or {}
    return {f"oos_is_{key}": ratio(oos.get(key), is_m.get(key))
            for key, _ in DECAY_GATES}


def gate_selection(
    result: dict[str, Any], acceptance: Acceptance,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Return ``(segment, metrics, gates)`` for the acceptance decision."""
    return ("is", result.get("metrics_is") or {},
            acceptance.is_gates.model_dump())


def evaluate(
    result: dict[str, Any], acceptance: Acceptance, split: SplitPlan | None = None
) -> dict[str, Any]:
    """Gate a result. Returns the verdict plus every check behind it."""
    segment, metrics, gates = gate_selection(result, acceptance)
    ok, why = passes(metrics, gates)
    checks: list[dict[str, Any]] = [{
        "name": "gates", "segment": segment, "passed": ok,
        "reason": why or None, "metrics": metrics,
    }]
    reason = f"{segment}:{why}" if not ok else ""

    ratios = decay_ratios(result)
    for key, field in DECAY_GATES:
        minimum = float(getattr(acceptance, field, 0.0) or 0.0)
        value = ratios.get(f"oos_is_{key}")
        if minimum <= 0:
            checks.append({"name": field, "value": value, "threshold": 0.0,
                           "passed": True, "skipped": True})
            continue
        passed = value is not None and value >= minimum
        checks.append({"name": field, "value": value, "threshold": minimum,
                       "passed": passed})
        if not passed and not reason:
            reason = f"ratio:{field}"

    # OOS gating is opt-in: by default OOS is a holdout, not a filter.
    if split is not None and not split.oos_report_only:
        ok_oos, why_oos = passes(result.get("metrics_oos") or {},
                                 acceptance.oos_gates.model_dump())
        checks.append({"name": "oos_gates", "segment": "oos", "passed": ok_oos,
                       "reason": why_oos or None})
        if not ok_oos and not reason:
            reason = f"oos:{why_oos}"

    return {
        "accepted": not reason,
        "reason": reason,
        "segment": segment,
        "checks": checks,
        "ratios": ratios,
    }


# --------------------------------------------------------------- quick checks
def segment_from_result(
    result: dict[str, Any], initial_capital: float = 10_000.0
) -> Segment:
    """Trade list + data window of a result, ready for ``metrics.compute``."""
    trades = TradeSet.from_trades(result.get("trades") or [])
    raw_ts = result.get("day_ts")
    day_ts = (np.asarray(raw_ts, dtype=np.int64) if raw_ts is not None
              else np.array([], dtype=np.int64))
    return Segment(
        trades=trades,
        initial_capital=float(initial_capital or 10_000.0),
        data_start_ts=int(day_ts[0]) if len(day_ts) else None,
        data_end_ts=int(day_ts[-1]) if len(day_ts) else None,
    )


def skip_trade_metrics(
    result: dict[str, Any], pct: float, rng: np.random.Generator,
    initial_capital: float = 10_000.0,
) -> dict[str, Any]:
    """Metrics when ``pct`` of the trades are missed (trade-list only)."""
    seg = segment_from_result(result, initial_capital)
    keep = rng.random(seg.trades.count) >= pct
    return compute_metrics(Segment(
        trades=seg.trades.subset(keep),
        initial_capital=seg.initial_capital,
        data_start_ts=seg.data_start_ts,
        data_end_ts=seg.data_end_ts,
    ))


def _drop_pct(base: float, stressed: float) -> float:
    if base > 0:
        return max(0.0, (base - stressed) / base * 100.0)
    return 0.0 if stressed >= base else 100.0


def quick_checks(
    spec: dict[str, Any],
    ctx: Any,
    result: dict[str, Any],
    cfg: QuickChecks,
    seed: int = 0,
    run: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run the cheap builder-time filters on an already accepted candidate.

    ``run(spec, options)`` defaults to ``engine.run_backtest`` with a fresh
    indicator cache (tests inject a stub).  ``result`` is the unperturbed
    ``run_backtest`` result for the same spec.
    """
    if not cfg.enabled:
        return {"passed": True, "checks": [], "skipped": True}

    if run is None:
        from .engine import IndicatorCache, run_backtest

        def run(s, options):  # noqa: F811 - intentional default
            return run_backtest(s, ctx, IndicatorCache(), options or {})

    balance = float((spec.get("risk") or {}).get("balance", 10_000.0) or 10_000.0)
    base = result.get("metrics_all") or {}
    base_sharpe = float(base.get("sharpe", 0.0) or 0.0)
    checks: list[dict[str, Any]] = []
    details: dict[str, Any] = {}
    rng = np.random.default_rng(int(seed) ^ 0x5EED)

    if cfg.start_bar:
        n = int(len(getattr(ctx, "m1_ts", [])) or 0)
        split_idx = int(getattr(ctx, "split_idx", n) or n)
        span = int(n * cfg.start_bar_min_shift_pct / 100.0)
        sharpes: list[float] = []
        trades: list[int] = []
        for k in range(1, cfg.start_bar_offsets + 1):
            offset = min(span * k, max(0, split_idx - 1))
            if offset <= 0:
                continue
            m = (run(spec, {"start_bar": offset}) or {}).get("metrics_all") or {}
            sharpes.append(float(m.get("sharpe", 0.0) or 0.0))
            trades.append(int(m.get("trades", 0) or 0))
        worst = min(sharpes) if sharpes else base_sharpe
        drop = _drop_pct(base_sharpe, worst)
        passed = bool(sharpes) and drop <= cfg.max_sharpe_drop_pct and min(trades) > 0
        checks.append({"name": "starting_bar", "value": round(drop, 2),
                       "threshold": cfg.max_sharpe_drop_pct, "op": "<=",
                       "unit": "%", "passed": passed})
        details["starting_bar"] = {"sharpe": [round(v, 4) for v in sharpes],
                                   "trades": trades, "offsets": len(sharpes)}

    risk = spec.get("risk") or {}
    spread = float(risk.get("spread_pips", 0.0) or 0.0)
    slippage = float(risk.get("slippage_pips", 0.0) or 0.0)
    commission = float(risk.get("commission_per_lot", 0.0) or 0.0)
    # A zero-cost strategy cannot be stressed by multiplication alone.
    base_spread = spread if spread > 0 else 0.3
    stressed = (run(spec, {
        "spread_pips": base_spread * cfg.cost_multiplier,
        "slippage_pips": (slippage if slippage > 0 else base_spread / 2.0)
                         * cfg.cost_multiplier,
        "commission_per_lot": commission * cfg.cost_multiplier,
    }) or {}).get("metrics_all") or {}
    stressed_sharpe = float(stressed.get("sharpe", 0.0) or 0.0)
    drop = _drop_pct(base_sharpe, stressed_sharpe)
    profitable = float(stressed.get("net_return", 0.0) or 0.0) > 0
    checks.append({"name": "cost_stress", "value": round(drop, 2),
                   "threshold": cfg.cost_max_sharpe_drop_pct, "op": "<=",
                   "unit": "%", "passed": bool(
                       drop <= cfg.cost_max_sharpe_drop_pct and profitable),
                   "profitable": profitable})
    details["cost_stress"] = {"sharpe": round(stressed_sharpe, 4),
                              "net_return": stressed.get("net_return"),
                              "multiplier": cfg.cost_multiplier}

    if cfg.skip_trade_pct > 0:
        base_net = float(compute_metrics(
            segment_from_result(result, balance)).get("NetProfitInPct", 0.0) or 0.0)
        missed = skip_trade_metrics(result, cfg.skip_trade_pct, rng, balance)
        missed_net = float(missed.get("NetProfitInPct", 0.0) or 0.0)
        drop = _drop_pct(base_net, missed_net)
        passed = missed_net > 0 and drop <= cfg.skip_max_net_drop_pct
        checks.append({"name": "skipped_trades", "value": round(drop, 2),
                       "threshold": cfg.skip_max_net_drop_pct, "op": "<=",
                       "unit": "%", "passed": passed,
                       "missed_net": round(missed_net, 4)})
        details["skipped_trades"] = {"pct": cfg.skip_trade_pct,
                                     "net_return": round(missed_net, 4)}

    return {"passed": all(c.get("passed") for c in checks),
            "checks": checks, "details": details}
