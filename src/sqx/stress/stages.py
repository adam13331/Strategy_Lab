"""The individual robustness stages."""

from __future__ import annotations

import copy
import math
from typing import Any, Callable

import numpy as np
import pandas as pd

from ..engine import Context, IndicatorCache, run_backtest
from ..indicators import INDICATORS
from .config import *
from .prices import *
from .tools import *

__all__ = [
    "_baseline",
    "run_parameter_stage",
    "run_price_cost_stage",
    "run_shuffle_stage",
    "run_monte_carlo_stage",
    "run_cross_market_stage",
    "_trade_metrics",
    "run_skip_trades_stage",
    "run_block_randomize_stage",
    "run_degrade_execution_stage",
    "run_start_bar_stage",
    "run_spread_slippage_stage",
]

# --------------------------------------------------------------- stage runners
def _baseline(spec: dict[str, Any], ctx: Context) -> dict[str, Any]:
    return run_backtest(spec, ctx, IndicatorCache())


def _points(result: dict[str, Any]) -> tuple[list[int], list[float]]:
    """Daily equity of one backtest result as (epoch ts, equity) lists."""
    ts = result.get("day_ts")
    eq = result.get("daily_eq")
    if ts is None or eq is None:
        return [], []
    a_ts = np.asarray(ts, dtype=np.int64)
    a_eq = np.asarray(eq, dtype=np.float64)
    n = min(len(a_ts), len(a_eq))
    if n == 0:
        return [], []
    return [int(v) for v in a_ts[:n]], [round(float(v), 2) for v in a_eq[:n]]


def _add_curve(curves, stage: str, label: str, ts: list[int],
               equity: list[float], **meta: Any) -> None:
    """Record one representative equity curve when a collector is present."""
    if curves is None or not ts:
        return
    curves.append({"stage": stage, "label": label, "ts": ts,
                   "equity": equity, **meta})


def _median_index(values: list[float]) -> int:
    if not values:
        return 0
    med = float(np.median(np.asarray(values, dtype=np.float64)))
    return int(np.argmin([abs(v - med) for v in values]))


def run_parameter_stage(spec, ctx, base, stage: ParameterStage, cfg: StressConfig,
                        pool=None, progress=None, stop_event=None,
                        curves=None) -> dict[str, Any]:
    key = "parameter_sensitivity"

    def scenario(k: int) -> dict[str, Any]:
        # Each scenario gets its own width in the configured +/- band.
        local = np.random.default_rng(scenario_seed(cfg.seed, key, k + 1))
        pct = float(local.uniform(stage.perturb_min_pct, stage.perturb_max_pct))
        sc_spec = perturb_parameters(spec, pct, local)
        return run_backtest(sc_spec, ctx, IndicatorCache())

    def one(k: int) -> dict[str, Any]:
        return scenario(k)["metrics_all"]

    metrics = _run_batch(
        one, list(range(stage.rounds)), pool, 4, key, progress, stop_event,
        abort=lambda res: share_unreachable(res, stage.rounds,
                                            stage.min_profitable_pct),
        adaptive=(lambda res: adaptive_reject(
            res, stage.rounds, stage.min_profitable_pct))
        if cfg.adaptive_rounds else None)
    stopped = stop_event is not None and stop_event.is_set()
    early = len(metrics) < stage.rounds and not stopped
    sharpe_drop = _drop_pct(base["sharpe"], _pct(
        [float(m.get("sharpe", 0.0)) for m in metrics], 50))
    pf_drop = _drop_pct(base["profit_factor"], _pct(
        [float(m.get("profit_factor", 0.0)) for m in metrics], 50))
    profitable = _profitable_share(metrics)
    checks = [
        _check("median_sharpe_drop_pct", sharpe_drop,
               stage.max_sharpe_drop_pct, "<=", "%"),
        _check("median_profit_factor_drop_pct", pf_drop,
               stage.max_profit_factor_drop_pct, "<=", "%"),
        _check("profitable_variants_pct", profitable,
               stage.min_profitable_pct, ">=", "%"),
    ]
    passed = all(c["passed"] for c in checks) and len(metrics) == stage.rounds
    extra = {
        "baseline": {"sharpe": base["sharpe"],
                     "profit_factor": base["profit_factor"]},
        "median_sharpe": _pct([float(m.get("sharpe", 0.0)) for m in metrics], 50),
        "median_profit_factor": _pct(
            [float(m.get("profit_factor", 0.0)) for m in metrics], 50),
        "profitable_variants": sum(
            1 for m in metrics if m.get("net_return", 0.0) > 0),
    }
    extra["aborted_early"] = early
    if curves is not None and metrics:
        k = _median_index([float(m.get("sharpe", 0.0)) for m in metrics])
        _add_curve(curves, key,
                   "Parameter variation - scenario closest to median Sharpe",
                   *_points(scenario(k)))
    return _stage_record(
        key, passed, checks, stage.rounds, metrics, extra,
        status="stopped" if stopped else None)


def run_price_cost_stage(spec, ctx, base, stage: PriceCostStage,
                         cfg: StressConfig, pool=None,
                         progress=None, stop_event=None,
                         curves=None) -> dict[str, Any]:
    key = "price_cost_sensitivity"
    risk = spec.get("risk", {})
    explicit_baseline = (stage.baseline_slippage_pips is not None
                         or stage.baseline_commission_per_lot is not None)
    base_slip = (float(stage.baseline_slippage_pips)
                 if stage.baseline_slippage_pips is not None
                 else float(risk.get("slippage_pips", 0.0)))
    base_comm = (float(stage.baseline_commission_per_lot)
                 if stage.baseline_commission_per_lot is not None
                 else float(risk.get("commission_per_lot", 0.0)))
    fallback = False
    if not explicit_baseline and base_slip == 0 and base_comm == 0:
        # 2x/3x zero is still zero. Give the cost test a small, conservative
        # floor so a strategy with no configured costs is still stressed.
        base_slip = max(0.1, float(risk.get("spread_pips", 0.0)) * 0.5)
        base_comm = 1.0
        fallback = True

    def price_result(k: int) -> dict[str, Any]:
        local = np.random.default_rng(scenario_seed(cfg.seed, key, k + 1))
        pct = float(local.uniform(stage.noise_min_pct, stage.noise_max_pct))
        sc_ctx = perturb_price_noise(ctx, local, pct / 100.0)
        return run_backtest(spec, sc_ctx, IndicatorCache())

    def cost_result(k: int) -> dict[str, Any]:
        local = np.random.default_rng(
            scenario_seed(cfg.seed, key, 10_000 + k + 1))
        mult = float(local.uniform(stage.cost_multiplier_min,
                                   stage.cost_multiplier_max))
        opts = {"slippage_pips": base_slip * mult,
                "commission_per_lot": base_comm * mult}
        return run_backtest(spec, ctx, IndicatorCache(), opts)

    def price_one(k: int) -> dict[str, Any]:
        return price_result(k)["metrics_all"]

    def cost_one(k: int) -> dict[str, Any]:
        return cost_result(k)["metrics_all"]

    price_metrics = _run_batch(price_one, list(range(stage.rounds)), pool, 2,
                               key, progress, stop_event)
    stopped = stop_event is not None and stop_event.is_set()
    cost_metrics: list[dict[str, Any]] = []
    if not stopped:
        cost_metrics = _run_batch(
            cost_one, list(range(stage.rounds)), pool, 4, key, progress,
            stop_event,
            abort=lambda res: share_unreachable(res, stage.rounds,
                                                stage.min_profitable_pct),
            adaptive=(lambda res: adaptive_reject(
                res, stage.rounds, stage.min_profitable_pct))
            if cfg.adaptive_rounds else None)
        stopped = stop_event is not None and stop_event.is_set()
    early = (len(price_metrics) < stage.rounds
             or len(cost_metrics) < stage.rounds) and not stopped

    price_sharpe_drop = _drop_pct(
        base["sharpe"],
        _pct([float(m.get("sharpe", 0.0)) for m in price_metrics], 50))
    cost_profitable = _profitable_share(cost_metrics)
    checks = [
        _check("price_noise_median_sharpe_drop_pct", price_sharpe_drop,
               stage.max_sharpe_drop_pct, "<=", "%"),
        _check("cost_stress_profitable_pct", cost_profitable,
               stage.min_profitable_pct, ">=", "%"),
    ]
    passed = (all(c["passed"] for c in checks)
              and len(price_metrics) == stage.rounds
              and len(cost_metrics) == stage.rounds)
    all_metrics = price_metrics + cost_metrics
    extra = {
        "price_noise": {
            "rounds": len(price_metrics),
            "median_sharpe": _pct(
                [float(m.get("sharpe", 0.0)) for m in price_metrics], 50),
            "median_net_return": _pct(
                [float(m.get("net_return", 0.0)) for m in price_metrics], 50),
            "profitable_pct": _profitable_share(price_metrics),
        },
        "cost_stress": {
            "rounds": len(cost_metrics),
            "median_net_return": _pct(
                [float(m.get("net_return", 0.0)) for m in cost_metrics], 50),
            "profitable_pct": cost_profitable,
            "baseline_slippage_pips": base_slip,
            "baseline_commission_per_lot": base_comm,
            "baseline_fallback": fallback,
        },
    }
    extra["aborted_early"] = early
    if curves is not None and price_metrics:
        k = _median_index([float(m.get("sharpe", 0.0)) for m in price_metrics])
        _add_curve(curves, key,
                   "Price noise - scenario closest to median Sharpe",
                   *_points(price_result(k)))
    if curves is not None and cost_metrics:
        k = _median_index([float(m.get("net_return", 0.0))
                           for m in cost_metrics])
        _add_curve(curves, key,
                   "Cost stress - scenario closest to median net return",
                   *_points(cost_result(k)))
    return _stage_record(
        key, passed, checks, stage.rounds * 2, all_metrics, extra,
        status="stopped" if stopped else None)


def run_shuffle_stage(base, stage: ShuffleStage, cfg: StressConfig,
                      progress=None, stop_event=None,
                      curves=None) -> dict[str, Any]:
    key = "trade_shuffling"
    pnls = np.asarray(base.get("_pnls", []), dtype=np.float64)
    balance = float(base.get("_balance", 10_000.0))
    base_dd = float(base["metrics_all"]["max_dd"])
    effective_base_dd = max(base_dd, 1e-6)
    if stop_event is not None and stop_event.is_set():
        return _stage_record(key, False, [], stage.rounds, [], status="stopped")
    if len(pnls) < 2:
        checks = [_check("closed_trades", len(pnls), 2, ">=", "")]
        return _stage_record(key, False, checks, stage.rounds, [],
                             {"baseline_max_dd": base_dd})

    rng = np.random.default_rng(scenario_seed(cfg.seed, key, 1))
    drawdowns = shuffled_max_drawdowns(pnls, balance, stage.rounds, rng)
    if progress:
        progress(key, stage.rounds)
    p95 = float(np.percentile(drawdowns, 95))
    p99 = float(np.percentile(drawdowns, 99))
    checks = [
        _check("p95_max_dd_multiple", p95 / effective_base_dd,
               stage.p95_max_dd_multiple, "<=", "x"),
        _check("p99_max_dd_multiple", p99 / effective_base_dd,
               stage.p99_max_dd_multiple, "<=", "x"),
    ]
    passed = all(c["passed"] for c in checks)
    extra = {
        "baseline_max_dd": base_dd,
        "p95_max_dd": round(p95, 4),
        "p99_max_dd": round(p99, 4),
        "max_dd": _distribution([float(v) for v in drawdowns]),
        "closed_trades": len(pnls),
    }
    if curves is not None:
        prior = np.concatenate(([0.0], np.cumsum(pnls)[:-1]))
        eq_before = balance + prior
        rets = np.divide(pnls, eq_before, out=np.zeros_like(pnls),
                         where=np.abs(eq_before) > 1e-9)
        target = float(np.percentile(drawdowns, 50))
        local = np.random.default_rng(scenario_seed(cfg.seed, key, 900_001))
        best_err = None
        best_curve = None
        for _ in range(60):
            draws = local.permutation(rets)
            eqc = balance * np.cumprod(1.0 + draws)
            curve = np.concatenate(([balance], eqc))
            peak = np.maximum.accumulate(curve)
            ddv = float(np.max((peak - curve)
                               / np.where(peak > 0, peak, 1.0))) * 100.0
            if best_err is None or abs(ddv - target) < best_err:
                best_err = abs(ddv - target)
                best_curve = eqc
        ts_all = list(base.get("_exit_ts") or [])
        n_pts = min(len(ts_all), len(best_curve) if best_curve is not None else 0)
        if n_pts:
            _add_curve(curves, key,
                       "Shuffled sequence - drawdown near the median",
                       [int(t) for t in ts_all[:n_pts]],
                       [round(float(v), 2) for v in best_curve[:n_pts]])
    return _stage_record(key, passed, checks, stage.rounds, [], extra,
                         tests_run_override=stage.rounds)


def run_monte_carlo_stage(spec, ctx, base, stage: MonteCarloStage,
                          cfg: StressConfig, pool=None,
                          progress=None, stop_event=None,
                          curves=None) -> dict[str, Any]:
    key = "monte_carlo"
    shape = price_shape(ctx)
    n = len(ctx.m1_close)

    def scenario(k: int) -> dict[str, Any]:
        local = np.random.default_rng(scenario_seed(cfg.seed, key, k + 1))
        if stage.method == "garch":
            returns = garch_returns(shape, local)
        else:
            returns = block_bootstrap_returns(shape, local, stage.block_size)
        sc_ctx = synthetic_context(ctx, shape, returns)
        return run_backtest(spec, sc_ctx, IndicatorCache())

    def one(k: int) -> dict[str, Any]:
        return scenario(k)["metrics_all"]

    metrics = _run_batch(
        one, list(range(stage.rounds)), pool, 2, key, progress, stop_event,
        abort=lambda res: share_unreachable(res, stage.rounds,
                                            stage.min_profitable_pct),
        adaptive=(lambda res: adaptive_reject(
            res, stage.rounds, stage.min_profitable_pct))
        if cfg.adaptive_rounds else None)
    stopped = stop_event is not None and stop_event.is_set()
    early = len(metrics) < stage.rounds and not stopped
    profitable = _profitable_share(metrics)
    checks = [_check("profitable_paths_pct", profitable,
                     stage.min_profitable_pct, ">=", "%")]
    passed = (all(c["passed"] for c in checks)
              and len(metrics) == stage.rounds)
    extra = {
        "aborted_early": early,
        "method": stage.method,
        "block_size": stage.block_size if stage.method == "block_bootstrap" else None,
        "profitable_paths": sum(
            1 for m in metrics if m.get("net_return", 0.0) > 0),
        "bars": n,
    }
    if curves is not None and metrics:
        k = _median_index([float(m.get("net_return", 0.0)) for m in metrics])
        _add_curve(curves, key,
                   "Monte Carlo path - scenario closest to median net return",
                   *_points(scenario(k)))
    return _stage_record(
        key, passed, checks, stage.rounds, metrics, extra,
        status="stopped" if stopped else None)


def run_cross_market_stage(spec, alternates: list[tuple[str, Context]],
                           stage: CrossMarketStage, cfg: StressConfig,
                           pool=None, progress=None,
                           stop_event=None,
                           curves=None) -> dict[str, Any]:
    key = "cross_market_validation"

    def scenario(k: int) -> tuple[str, dict[str, Any]]:
        symbol, alt_ctx = alternates[k]
        return symbol, run_backtest(spec, alt_ctx, IndicatorCache())

    def one(k: int) -> dict[str, Any]:
        symbol, res = scenario(k)
        return {"symbol": symbol, **res["metrics_all"]}

    metrics = _run_batch(one, list(range(len(alternates))), pool, 2, key,
                         progress, stop_event)
    stopped = stop_event is not None and stop_event.is_set()
    pfs = [float(m.get("profit_factor", 0.0)) for m in metrics]
    avg_pf = float(np.mean(pfs)) if pfs else 0.0
    checks = [_check("average_profit_factor", avg_pf,
                     stage.min_avg_profit_factor, ">", "")]
    if not alternates:
        checks.append({"name": "alternate_markets", "value": 0,
                       "threshold": 1, "op": ">=", "unit": "",
                       "passed": False})
    passed = all(c["passed"] for c in checks) and len(metrics) == len(alternates)
    extra = {
        "markets": [
            {"symbol": m.get("symbol"), "profit_factor": m.get("profit_factor"),
             "net_return": m.get("net_return"), "trades": m.get("trades")}
            for m in metrics
        ],
        "markets_tested": len(metrics),
    }
    if curves is not None and metrics:
        k = _median_index([float(m.get("profit_factor", 0.0))
                           for m in metrics])
        symbol, res = scenario(k)
        _add_curve(curves, key,
                   f"Cross-market - {symbol} (profit factor near the median)",
                   *_points(res))
    return _stage_record(
        key, passed, checks, len(alternates), metrics, extra,
        status="stopped" if stopped else None)


def _trade_metrics(pnls: np.ndarray, balance: float) -> dict[str, Any]:
    """Metrics of a trade list with no bar context.

    Net return, drawdown and profit factor follow the same arithmetic as the
    engine.  ``sharpe`` is a per-trade approximation (mean/stdev of trade
    returns, scaled by sqrt(252)); it is only used to compare a stressed trade
    list against the baseline of the same kind, never reported to users as the
    backtest Sharpe.
    """
    n = int(len(pnls))
    if n == 0:
        return {"trades": 0, "net_return": 0.0, "max_dd": 0.0,
                "profit_factor": 0.0, "sharpe": 0.0, "win_rate": 0.0}
    curve = np.concatenate(([balance], balance + np.cumsum(pnls)))
    peak = np.maximum.accumulate(curve)
    dd = float(np.max((peak - curve) / np.where(peak == 0, np.nan, peak))) * 100.0
    wins = float(pnls[pnls > 0].sum())
    losses = float(abs(pnls[pnls < 0].sum()))
    pf = wins / losses if losses > 0 else (99.0 if wins > 0 else 0.0)
    rets = pnls / balance
    sd = float(rets.std(ddof=1)) if n > 1 else 0.0
    sharpe = float(rets.mean() / sd * np.sqrt(252)) if sd > 0 else 0.0
    return {"trades": n,
            "net_return": round((float(curve[-1]) / balance - 1.0) * 100.0, 4),
            "max_dd": round(dd, 4), "profit_factor": round(pf, 4),
            "sharpe": round(sharpe, 4),
            "win_rate": round(100.0 * float((pnls > 0).sum()) / n, 4)}


def _trade_curve(base: dict[str, Any], pnls: np.ndarray,
                 exits: list[int] | None = None) -> tuple[list[int], list[float]]:
    """Equity after each trade, dated by the trade exit timestamps."""
    ts_all = list(base.get("_exit_ts") or [])
    if exits is not None:
        ts_all = [ts_all[i] for i in exits if 0 <= i < len(ts_all)]
    n = min(len(ts_all), len(pnls))
    if n == 0:
        return [], []
    balance = float(base.get("_balance", 10_000.0))
    eq = balance + np.cumsum(np.asarray(pnls[:n], dtype=np.float64))
    return [int(t) for t in ts_all[:n]], [round(float(v), 2) for v in eq]


def run_skip_trades_stage(base, stage: SkipTradesStage, cfg: StressConfig,
                          progress=None, stop_event=None,
                          curves=None) -> dict[str, Any]:
    key = "trade_skipping"
    pnls = np.asarray(base.get("_pnls", []), dtype=np.float64)
    balance = float(base.get("_balance", 10_000.0))
    base_sharpe = float(base["metrics_all"].get("sharpe", 0.0))
    if stop_event is not None and stop_event.is_set():
        return _stage_record(key, False, [], stage.rounds, [], status="stopped")
    if len(pnls) < 5:
        return _stage_record(key, False, [_check("closed_trades", len(pnls), 5, ">=")],
                             stage.rounds, [], {"skip_pct": stage.skip_pct})

    def one(k: int) -> dict[str, Any]:
        local = np.random.default_rng(scenario_seed(cfg.seed, key, k + 1))
        keep = local.random(len(pnls)) >= stage.skip_pct
        return _trade_metrics(pnls[keep], balance)

    metrics = _run_batch(one, list(range(stage.rounds)), None, stage.rounds,
                         key, progress, stop_event,
                         abort=lambda res: share_unreachable(
                             res, stage.rounds,
                             stage.min_profitable_pct))
    stopped = stop_event is not None and stop_event.is_set()
    early = len(metrics) < stage.rounds and not stopped
    profitable = _profitable_share(metrics)
    med_sharpe = _pct([float(m["sharpe"]) for m in metrics], 50)
    checks = [
        _check("profitable_paths_pct", profitable, stage.min_profitable_pct, ">=", "%"),
        _check("median_sharpe_drop_pct", _drop_pct(base_sharpe, med_sharpe),
               stage.max_median_sharpe_drop_pct, "<=", "%"),
    ]
    passed = all(c["passed"] for c in checks) and len(metrics) == stage.rounds
    extra = {
        "aborted_early": early,"skip_pct": stage.skip_pct, "closed_trades": len(pnls),
             "median_net_return": _pct([m["net_return"] for m in metrics], 50)}
    if curves is not None and metrics:
        k = _median_index([float(m.get("net_return", 0.0)) for m in metrics])
        local = np.random.default_rng(scenario_seed(cfg.seed, key, k + 1))
        keep = local.random(len(pnls)) >= stage.skip_pct
        ts_pts, eq_pts = _trade_curve(base, pnls[keep],
                                      np.flatnonzero(keep).tolist())
        _add_curve(curves, key,
                   "Skipped trades - scenario closest to median net return",
                   ts_pts, eq_pts)
    return _stage_record(key, passed, checks, stage.rounds, metrics, extra,
                         status="stopped" if stopped else None)


def run_block_randomize_stage(base, stage: BlockRandomizeStage, cfg: StressConfig,
                              progress=None, stop_event=None,
                              curves=None) -> dict[str, Any]:
    key = "block_randomization"
    pnls = np.asarray(base.get("_pnls", []), dtype=np.float64)
    balance = float(base.get("_balance", 10_000.0))
    base_dd = max(float(base["metrics_all"].get("max_dd", 0.0)), 1e-6)
    if stop_event is not None and stop_event.is_set():
        return _stage_record(key, False, [], stage.rounds, [], status="stopped")
    if len(pnls) < stage.block_size:
        return _stage_record(
            key, False,
            [_check("closed_trades", len(pnls), stage.block_size, ">=")],
            stage.rounds, [], {"block_size": stage.block_size})
    blocks = [pnls[i:i + stage.block_size]
              for i in range(0, len(pnls), stage.block_size)]

    def one(k: int) -> dict[str, Any]:
        local = np.random.default_rng(scenario_seed(cfg.seed, key, k + 1))
        order = local.permutation(len(blocks))
        return _trade_metrics(np.concatenate([blocks[i] for i in order]), balance)

    metrics = _run_batch(one, list(range(stage.rounds)), None, stage.rounds,
                         key, progress, stop_event,
                         abort=lambda res: share_unreachable(
                             res, stage.rounds,
                             stage.min_profitable_pct))
    stopped = stop_event is not None and stop_event.is_set()
    early = len(metrics) < stage.rounds and not stopped
    p95_dd = _pct([float(m["max_dd"]) for m in metrics], 95)
    checks = [_check("p95_max_dd_multiple", p95_dd / base_dd,
                     stage.p95_max_dd_multiple, "<=", "x"),
              _check("profitable_paths_pct", _profitable_share(metrics),
                     stage.min_profitable_pct, ">=", "%")]
    passed = all(c["passed"] for c in checks) and len(metrics) == stage.rounds
    extra = {
        "aborted_early": early,"block_size": stage.block_size, "p95_max_dd": round(p95_dd, 4),
             "blocks": len(blocks)}
    if curves is not None and metrics:
        k = _median_index([float(m.get("net_return", 0.0)) for m in metrics])
        local = np.random.default_rng(scenario_seed(cfg.seed, key, k + 1))
        order = local.permutation(len(blocks))
        pnls_sc = np.concatenate([blocks[i] for i in order])
        ts_all = list(base.get("_exit_ts") or [])
        bs = stage.block_size
        ts_blocks = [ts_all[i * bs:(i + 1) * bs] for i in range(len(blocks))]
        ts_sc = [int(t) for i in order for t in ts_blocks[i]]
        n_pts = min(len(ts_sc), len(pnls_sc))
        if n_pts:
            balance = float(base.get("_balance", 10_000.0))
            eq_sc = balance + np.cumsum(pnls_sc[:n_pts])
            _add_curve(curves, key,
                       "Block randomization - scenario closest to median net return",
                       ts_sc[:n_pts], [round(float(v), 2) for v in eq_sc])
    return _stage_record(key, passed, checks, stage.rounds, metrics, extra,
                         status="stopped" if stopped else None)


def run_degrade_execution_stage(base, stage: DegradeExecutionStage,
                                cfg: StressConfig, progress=None,
                                stop_event=None,
                                curves=None) -> dict[str, Any]:
    key = "execution_degradation"
    pnls = np.asarray(base.get("_pnls", []), dtype=np.float64)
    balance = float(base.get("_balance", 10_000.0))
    if stop_event is not None and stop_event.is_set():
        return _stage_record(key, False, [], stage.rounds, [], status="stopped")
    if len(pnls) < 5:
        return _stage_record(key, False, [_check("closed_trades", len(pnls), 5, ">=")],
                             stage.rounds, [])

    def one(k: int) -> dict[str, Any]:
        local = np.random.default_rng(scenario_seed(cfg.seed, key, k + 1))
        share = float(local.uniform(stage.degrade_min_pct,
                                    stage.degrade_max_pct)) / 100.0
        degraded = np.where(pnls > 0, pnls * (1.0 - share), pnls * (1.0 + share))
        return _trade_metrics(degraded, balance)

    metrics = _run_batch(one, list(range(stage.rounds)), None, stage.rounds,
                         key, progress, stop_event,
                         abort=lambda res: share_unreachable(
                             res, stage.rounds,
                             stage.min_profitable_pct))
    stopped = stop_event is not None and stop_event.is_set()
    early = len(metrics) < stage.rounds and not stopped
    checks = [_check("profitable_paths_pct", _profitable_share(metrics),
                     stage.min_profitable_pct, ">=", "%")]
    passed = all(c["passed"] for c in checks) and len(metrics) == stage.rounds
    extra = {
        "aborted_early": early,"degrade_pct": [stage.degrade_min_pct, stage.degrade_max_pct]}
    if curves is not None and metrics:
        k = _median_index([float(m.get("net_return", 0.0)) for m in metrics])
        local = np.random.default_rng(scenario_seed(cfg.seed, key, k + 1))
        share = float(local.uniform(stage.degrade_min_pct,
                                    stage.degrade_max_pct)) / 100.0
        degraded = np.where(pnls > 0, pnls * (1.0 - share), pnls * (1.0 + share))
        ts_pts, eq_pts = _trade_curve(base, degraded)
        _add_curve(curves, key,
                   "Degraded execution - scenario closest to median net return",
                   ts_pts, eq_pts)
    return _stage_record(key, passed, checks, stage.rounds, metrics, extra,
                         status="stopped" if stopped else None)


def run_start_bar_stage(spec, ctx, base, stage: StartBarStage,
                        cfg: StressConfig, pool=None, progress=None,
                        stop_event=None,
                        curves=None) -> dict[str, Any]:
    key = "starting_bar"
    n = len(ctx.m1_ts)
    is_end = int(ctx.split_idx)
    span = max(1, int(max(is_end, 1) * 0.5))
    base_sharpe = float(base.get("sharpe", 0.0))

    def scenario(k: int) -> tuple[int, dict[str, Any]]:
        offset = min(int(span * (k + 1) / (stage.rounds + 1)), max(0, n - 1))
        res = run_backtest(spec, ctx, IndicatorCache(),
                           {"start_bar": offset})
        return offset, res

    def one(k: int) -> dict[str, Any]:
        offset, res = scenario(k)
        return {**res["metrics_all"], "offset": offset}

    metrics = _run_batch(one, list(range(stage.rounds)), pool, 2, key,
                         progress, stop_event,
                         abort=lambda res: share_unreachable(
                             res, stage.rounds,
                             stage.min_profitable_pct),
                         adaptive=(lambda res: adaptive_reject(
                             res, stage.rounds, stage.min_profitable_pct))
                         if cfg.adaptive_rounds else None)
    stopped = stop_event is not None and stop_event.is_set()
    early = len(metrics) < stage.rounds and not stopped
    worst = min((float(m.get("sharpe", 0.0)) for m in metrics), default=0.0)
    checks = [
        _check("worst_sharpe_drop_pct", _drop_pct(base_sharpe, worst),
               stage.max_sharpe_drop_pct, "<=", "%"),
        _check("profitable_starts_pct", _profitable_share(metrics),
               stage.min_profitable_pct, ">=", "%"),
    ]
    passed = all(c["passed"] for c in checks) and len(metrics) == stage.rounds
    extra = {
        "aborted_early": early,"offsets": [int(m["offset"]) for m in metrics],
             "worst_sharpe": round(worst, 4)}
    if curves is not None and metrics:
        k = _median_index([float(m.get("net_return", 0.0)) for m in metrics])
        _offset, res = scenario(k)
        _add_curve(curves, key,
                   "Starting bar - scenario closest to median net return",
                   *_points(res))
    return _stage_record(key, passed, checks, stage.rounds, metrics, extra,
                         status="stopped" if stopped else None)


def run_spread_slippage_stage(spec, ctx, stage: SpreadSlippageStage,
                              cfg: StressConfig, pool=None,
                              progress=None, stop_event=None,
                              curves=None) -> dict[str, Any]:
    key = "spread_slippage"
    risk = spec.get("risk") or {}
    spread = float(risk.get("spread_pips", 0.0) or 0.0)
    slippage = float(risk.get("slippage_pips", 0.0) or 0.0)
    commission = float(risk.get("commission_per_lot", 0.0) or 0.0)
    base_spread = spread if spread > 0 else 0.3
    base_slippage = slippage if slippage > 0 else base_spread / 2.0

    def scenario(k: int) -> dict[str, Any]:
        local = np.random.default_rng(scenario_seed(cfg.seed, key, k + 1))
        sm = float(local.uniform(1.0, stage.spread_multiplier_max))
        lm = float(local.uniform(1.0, stage.slippage_multiplier_max))
        res = run_backtest(spec, ctx, IndicatorCache(), {
            "spread_pips": base_spread * sm,
            "slippage_pips": base_slippage * lm,
            "commission_per_lot": commission * sm,
        })
        return res, sm, lm

    def one(k: int) -> dict[str, Any]:
        res, sm, lm = scenario(k)
        m = res["metrics_all"]
        return {**m, "spread_multiplier": round(sm, 4),
                "slippage_multiplier": round(lm, 4)}

    metrics = _run_batch(one, list(range(stage.rounds)), pool, 2, key,
                         progress, stop_event,
                         abort=lambda res: share_unreachable(
                             res, stage.rounds,
                             stage.min_profitable_pct),
                         adaptive=(lambda res: adaptive_reject(
                             res, stage.rounds, stage.min_profitable_pct))
                         if cfg.adaptive_rounds else None)
    stopped = stop_event is not None and stop_event.is_set()
    early = len(metrics) < stage.rounds and not stopped
    med_pf = _pct([float(m.get("profit_factor", 0.0)) for m in metrics], 50)
    checks = [
        _check("profitable_paths_pct", _profitable_share(metrics),
               stage.min_profitable_pct, ">=", "%"),
        _check("median_profit_factor", med_pf,
               stage.min_median_profit_factor, ">=", ""),
    ]
    passed = all(c["passed"] for c in checks) and len(metrics) == stage.rounds
    extra = {
        "aborted_early": early,"baseline_spread_pips": base_spread,
             "baseline_slippage_pips": base_slippage,
             "baseline_commission_per_lot": commission}
    if curves is not None and metrics:
        k = _median_index([float(m.get("net_return", 0.0)) for m in metrics])
        res, _sm, _lm = scenario(k)
        _add_curve(curves, key,
                   "Spread and slippage - scenario closest to median net return",
                   *_points(res))
    return _stage_record(key, passed, checks, stage.rounds, metrics, extra,
                         status="stopped" if stopped else None)
