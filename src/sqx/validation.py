"""Acceptance logic for one backtest result.

Three things happen here, in the order StrategyQuant X applies them:

1. **Segment gates.** The strategy must clear ``Acceptance.is_gates`` on the
   in-sample region AND ``Acceptance.oos_gates`` on the out-of-sample region
   before it can be stored in a bank.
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
from .scoring import (cscv_pbo, deflated_sharpe_ratio, robustness_score,
                      segment_extras)
from .statistics import reality_check_p
from .strategy import Acceptance, QuickChecks, RobustnessGate, SplitPlan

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

    # Both segments must clear their gates before the strategy is accepted.
    ok_oos, why_oos = passes(result.get("metrics_oos") or {},
                             acceptance.oos_gates.model_dump())
    checks.append({"name": "oos_gates", "segment": "oos", "passed": ok_oos,
                   "reason": why_oos or None})
    if not ok_oos and not reason:
        reason = f"oos:{why_oos}"

    # Two separate OOS windows: split the out-of-sample curve in two equal
    # time halves and require both halves to hold the minimum return.
    if not getattr(acceptance, "two_oos_windows", True):
        checks.append({"name": "oos_two_windows", "passed": True,
                       "skipped": True})
    else:
        eq = result.get("daily_eq")
        split = int(result.get("split_day") or 0)
        window_check = None
        if eq is not None and split > 0 and len(eq) > split + 2:
            arr = np.asarray(eq, dtype=np.float64)
            mid = split + (len(arr) - split) // 2
            base = float(arr[split - 1])
            if 0 < mid < len(arr) - 1 and base > 0 and float(arr[mid]) > 0:
                first = (float(arr[mid]) / base - 1.0) * 100.0
                second = (float(arr[-1]) / float(arr[mid]) - 1.0) * 100.0
                minimum = float(getattr(acceptance, "min_oos_half_return", 0.0) or 0.0)
                passed_halves = first >= minimum and second >= minimum
                window_check = {
                    "name": "oos_two_windows", "passed": bool(passed_halves),
                    "value": [round(first, 4), round(second, 4)],
                    "threshold": minimum, "op": ">=", "unit": "%",
                }
                if not passed_halves and not reason:
                    reason = "two_windows:oos_halves"
        if window_check is None:
            checks.append({"name": "oos_two_windows", "passed": True,
                           "skipped": True})
        else:
            checks.append(window_check)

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


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


def robustness_gate(
    spec: dict[str, Any],
    ctx: Any,
    result: dict[str, Any],
    cfg: RobustnessGate,
    seed: int = 0,
    attempts: int = 1,
    run: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Pre-bank robustness gate: walk-forward, stress and overfitting checks.

    Only candidates that already cleared the segment gates, quick checks and
    diversity reach this function, so the cost stays small.  Returns a report
    with ``passed``, every ``checks`` entry and the details the promotion score
    uses.
    """
    if not cfg.enabled:
        return {"passed": True, "checks": [], "skipped": True,
                "details": {}, "score": 1.0}
    if run is None:
        from .engine import IndicatorCache, run_backtest

        def run(s, options):  # noqa: F811 - intentional default
            return run_backtest(s, ctx, IndicatorCache(), options or {})

    base_all = result.get("metrics_all") or result.get("metrics_is") or {}
    base_sharpe = float(base_all.get("sharpe", 0.0) or 0.0)
    balance = float((spec.get("risk") or {}).get("balance", 10_000.0) or 10_000.0)
    risks = np.random.default_rng(int(seed) ^ 0xA11CE)
    checks: list[dict[str, Any]] = []
    details: dict[str, Any] = {}

    def add(name: str, value: float, threshold: float, op: str,
            unit: str = "") -> None:
        if op == "<=":
            ok = value <= threshold
        elif op == ">=":
            ok = value >= threshold
        else:
            ok = value > threshold
        checks.append({"name": name, "value": round(float(value), 4),
                       "threshold": round(float(threshold), 4), "op": op,
                       "unit": unit, "passed": bool(ok)})

    # 1. Parameter neighbours and the returns matrix for the PBO test.
    variant_metrics: list[dict[str, Any]] = []
    variant_returns: list[np.ndarray] = []
    if cfg.stress and cfg.parameter_rounds > 0:
        from .stress import perturb_parameters

        for k in range(cfg.parameter_rounds):
            local = np.random.default_rng(int(seed) ^ (0xBEEF + k))
            jittered = perturb_parameters(spec, float(cfg.parameter_perturb_pct), local)
            res = run(jittered, {}) or {}
            m = res.get("metrics_all") or {}
            variant_metrics.append(m)
            eq = res.get("daily_eq")
            split = int(res.get("split_day") or 0)
            if eq is not None and split > 2:
                seg = np.asarray(eq[:split], dtype=np.float64)
                curve = np.concatenate(([balance], seg))
                rets = np.divide(np.diff(curve), curve[:-1],
                                 out=np.zeros(len(seg), dtype=np.float64),
                                 where=np.abs(curve[:-1]) > 1e-12)
                variant_returns.append(rets)
        if variant_metrics:
            profitable_pct = 100.0 * sum(
                1 for m in variant_metrics
                if float(m.get("net_return", 0.0) or 0.0) > 0
            ) / len(variant_metrics)
            med_sharpe = _percentile(
                [float(m.get("sharpe", 0.0) or 0.0) for m in variant_metrics],
                50)
            drop = _drop_pct(base_sharpe, med_sharpe)
            add("parameter_profitable_pct", profitable_pct,
                cfg.min_parameter_profitable_pct, ">=", "%")
            add("parameter_median_sharpe_drop_pct", drop,
                cfg.max_parameter_sharpe_drop_pct, "<=", "%")
            details["parameter"] = {
                "rounds": len(variant_metrics),
                "profitable_pct": round(profitable_pct, 2),
                "median_sharpe": round(med_sharpe, 4),
                "median_sharpe_drop_pct": round(drop, 2),
                "median_profit_factor": round(_percentile(
                    [float(m.get("profit_factor", 0.0) or 0.0)
                     for m in variant_metrics], 50), 4),
            }

    # 2. OOS/IS decay of the same strategy across nearby parameters gives PBO.
    pbo = None
    if cfg.overfitting and len(variant_returns) >= 2:
        length = min(len(r) for r in variant_returns)
        if length >= 8:
            matrix = np.column_stack([r[:length] for r in variant_returns])
            pbo = cscv_pbo(matrix, blocks=min(8, max(4, length // 5)))
            add("pbo", pbo, cfg.max_pbo, "<=", "")
            details["pbo"] = pbo
            # White's Reality Check over the same family of variants: guards
            # against the best candidate being a data-mining artefact.
            rc_p = reality_check_p(matrix, n_bootstrap=cfg.rc_bootstrap,
                                   seed=int(seed) ^ 0xC0DE)
            add("reality_check_p", rc_p, cfg.max_reality_check_p, "<=", "")
            details["reality_check_p"] = rc_p

    # 3. Cost stress: doubled costs must keep the edge and most of the Sharpe.
    if cfg.stress:
        risk = spec.get("risk") or {}
        spread = float(risk.get("spread_pips", 0.0) or 0.0)
        slippage = float(risk.get("slippage_pips", 0.0) or 0.0)
        commission = float(risk.get("commission_per_lot", 0.0) or 0.0)
        base_spread = spread if spread > 0 else 0.3
        stressed = (run(spec, {
            "spread_pips": base_spread * cfg.cost_multiplier,
            "slippage_pips": (slippage if slippage > 0 else base_spread / 2.0)
                             * cfg.cost_multiplier,
            "commission_per_lot": commission * cfg.cost_multiplier,
        }) or {}).get("metrics_all") or {}
        cost_sharpe = float(stressed.get("sharpe", 0.0) or 0.0)
        cost_drop = _drop_pct(base_sharpe, cost_sharpe)
        cost_profitable = float(stressed.get("net_return", 0.0) or 0.0) > 0
        add("cost_sharpe_drop_pct", cost_drop,
            cfg.max_cost_sharpe_drop_pct, "<=", "%")
        add("cost_profitable", 1.0 if cost_profitable else 0.0, 1.0, ">=", "")
        details["cost"] = {"multiplier": cfg.cost_multiplier,
                           "sharpe": round(cost_sharpe, 4),
                           "sharpe_drop_pct": round(cost_drop, 2),
                           "profitable": cost_profitable}

        # 4. Trade shuffling: drawdown tail under random trade order.
        pnls = _result_pnls(result)
        if len(pnls) >= 2:
            from .stress import shuffled_max_drawdowns

            draws = shuffled_max_drawdowns(
                pnls, balance, int(cfg.shuffle_rounds), risks)
            p95_dd = float(np.percentile(draws, 95)) if len(draws) else 0.0
            base_dd = max(float(base_all.get("max_dd", 0.0) or 0.0), 1e-6)
            multiple = p95_dd / base_dd
            add("shuffle_p95_dd_multiple", multiple,
                cfg.max_shuffle_p95_dd_multiple, "<=", "x")
            details["shuffle"] = {"rounds": int(cfg.shuffle_rounds),
                                  "p95_max_dd": round(p95_dd, 4),
                                  "base_max_dd": round(base_dd, 4),
                                  "p95_multiple": round(multiple, 4)}

    # 5. Rolling walk-forward on the in-sample region.
    if cfg.walk_forward:
        from .wfo import WalkForwardConfig, walk_forward

        try:
            wf_cfg = WalkForwardConfig(
                is_days=int(cfg.wf_is_days), oos_days=int(cfg.wf_oos_days),
                candidates=int(cfg.wf_candidates), jitter_pct=float(cfg.wf_jitter_pct),
                min_trades=1, keep_holdout=True)
            report = walk_forward(spec, ctx, wf_cfg, seed=int(seed))
            summary = report.get("summary") or {}
            efficiency = summary.get("efficiency")
            eff = float(efficiency) if efficiency is not None else 0.0
            prof = float(summary.get("profitable_pct", 0.0) or 0.0)
            windows = int(summary.get("scored", 0) or 0)
            add("walk_forward_efficiency", eff, cfg.min_wf_efficiency, ">=", "")
            add("walk_forward_profitable_pct", prof,
                cfg.min_wf_profitable_pct, ">=", "%")
            add("walk_forward_windows", float(windows), 1.0, ">=", "")
            details["walk_forward"] = {
                "windows": windows,
                "efficiency": efficiency,
                "profitable_pct": prof,
                "avg_oos_sharpe": summary.get("avg_oos_sharpe"),
            }
        except Exception as exc:  # noqa: BLE001 - keep the gate honest
            checks.append({"name": "walk_forward", "value": None,
                           "threshold": 0, "op": ">=", "unit": "",
                           "passed": False, "error": f"{type(exc).__name__}: {exc}"})
            details["walk_forward"] = {"error": f"{type(exc).__name__}: {exc}"}

    # 6. Deflated Sharpe: correct the IS Sharpe for the number of attempts.
    if cfg.overfitting:
        eq = result.get("daily_eq")
        split = int(result.get("split_day") or 0)
        n_obs = split if split > 0 else (len(eq) if eq is not None else 0)
        dsr = deflated_sharpe_ratio(
            float((result.get("metrics_is") or {}).get("sharpe", 0.0) or 0.0),
            n_obs, max(1, int(attempts)))
        add("deflated_sharpe", dsr, cfg.min_deflated_sharpe, ">=", "")
        details["deflated_sharpe"] = round(dsr, 4)
        details["trials"] = int(max(1, int(attempts)))

    passed = all(c.get("passed") for c in checks)
    return {
        "passed": bool(passed),
        "skipped": False,
        "checks": checks,
        "details": details,
        "score": round(robustness_score({"checks": checks}), 4),
    }


def generation_statistical_gate(
    result: dict[str, Any],
    cfg: RobustnessGate,
    trials: int,
    history: list[dict[int, float]] | None = None,
) -> dict[str, Any]:
    """Cheap statistical gate during generation: Deflated Sharpe vs trials.

    ``trials`` is the full attempt counter of the run, including duplicates and
    errors, so a candidate is corrected for every draw the run has made.

    ``history`` is an optional list of recent candidates' in-sample daily
    returns (each a ``{day_timestamp: return}`` dict).  When enough candidates
    are present it also runs CSCV PBO and White's Reality Check over that
    rolling family, so a stream of candidates that only look good in-sample is
    stopped during generation.
    """
    if not cfg.enabled or not cfg.overfitting:
        return {"passed": True, "skipped": True, "reason": None}
    eq = result.get("daily_eq")
    split = int(result.get("split_day") or 0)
    n_obs = split if split > 0 else (len(eq) if eq is not None else 0)
    sharpe = float((result.get("metrics_is") or {}).get("sharpe", 0.0) or 0.0)
    n_trials = max(1, int(trials))
    dsr = deflated_sharpe_ratio(sharpe, n_obs, n_trials)
    passed = dsr >= float(cfg.min_deflated_sharpe)
    reason = None if passed else "deflated_sharpe"

    pbo: float | None = None
    rc_p: float | None = None
    rolling_n = 0
    if history:
        recent = [h for h in history if h]
        rolling_n = len(recent)
        if rolling_n >= int(cfg.rolling_min_candidates):
            days = sorted({int(d) for h in recent for d in h})
            if len(days) >= 8:
                mat = np.array([[float(h.get(d, 0.0)) for h in recent]
                                for d in days], dtype=np.float64)
                mat = np.nan_to_num(mat, nan=0.0, posinf=0.0, neginf=0.0)
                pbo = cscv_pbo(mat, blocks=min(8, max(4, len(days) // 5)))
                rc_p = reality_check_p(
                    mat, n_bootstrap=cfg.rc_bootstrap,
                    block_size=max(1, int(round(len(days) ** (1.0 / 3.0)))),
                    seed=2026)
                if pbo > float(cfg.max_pbo):
                    passed = False
                    reason = "pbo"
                elif rc_p > float(cfg.max_reality_check_p):
                    passed = False
                    reason = "reality_check"

    return {
        "passed": bool(passed),
        "skipped": False,
        "deflated_sharpe": round(dsr, 4),
        "trials": n_trials,
        "threshold": float(cfg.min_deflated_sharpe),
        "pbo": pbo,
        "reality_check_p": rc_p,
        "rolling_candidates": rolling_n,
        "reason": reason,
    }


def seed_robustness(
    spec: dict[str, Any],
    ctx: Any,
    result: dict[str, Any],
    cfg: RobustnessGate,
    seeds: tuple[int, ...] | list[int] = (2026, 2027, 2028),
    attempts: int = 1,
    run: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run the robustness gate with a small fixed set of seeds.

    Every seed must pass.  The spread is max minus min robustness score across
    seeds, so a candidate whose evidence depends on one lucky draw is visible.
    """
    seed_list = [int(s) for s in seeds]
    if not seed_list or not cfg.enabled:
        return {"passed": True, "skipped": True, "seeds": seed_list,
                "checks": [], "spread": 0.0, "min_score": 1.0,
                "mean_score": 1.0}
    reports: list[dict[str, Any]] = []
    for seed in seed_list:
        rep = robustness_gate(spec, ctx, result, cfg, seed=seed,
                              attempts=attempts, run=run)
        reports.append({
            "seed": seed,
            "passed": bool(rep.get("passed")),
            "score": float(rep.get("score") or 0.0),
            "failed": [str(c.get("name")) for c in (rep.get("checks") or [])
                       if not c.get("passed")],
        })
    scores = [r["score"] for r in reports]
    spread = max(scores) - min(scores) if scores else 0.0
    return {
        "passed": all(r["passed"] for r in reports),
        "skipped": False,
        "seeds": seed_list,
        "checks": reports,
        "spread": round(float(spread), 4),
        "min_score": round(float(min(scores)), 4),
        "mean_score": round(float(np.mean(scores)), 4),
    }


def _result_pnls(result: dict[str, Any]) -> np.ndarray:
    arrays = result.get("trade_arrays")
    if arrays is not None and len(arrays) > 5:
        return np.asarray(arrays[5], dtype=np.float64)
    trades = result.get("trades") or []
    return np.asarray([float(t.get("pnl", 0.0) or 0.0) for t in trades],
                      dtype=np.float64)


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
