"""Promotion scoring, metric normalisation and overfitting statistics.

The generation loop uses this module to rank strategies that already passed the
gates.  Every raw metric is mapped to a bounded 0..1 scale before it is
weighted, so a large profit factor or a huge return/DD cannot dominate a small
Sharpe.  Robustness evidence (walk-forward and stress checks) multiplies the
base score down when a strategy is fragile.
"""

from __future__ import annotations

import itertools
import math
from typing import Any

import numpy as np

# Weights per segment.  They sum to 100 but are renormalised over the metrics
# that are actually present in a result.
SEGMENT_WEIGHTS: dict[str, float] = {
    "sharpe": 22.0,
    "profit_factor": 14.0,
    "return_dd": 12.0,
    "calmar": 8.0,
    "sortino": 8.0,
    "consistency": 12.0,
    "max_dd": 12.0,
    "profit_concentration": 7.0,
    "trades": 5.0,
}

# The promotion score is built from the out-of-sample metrics only: Sharpe,
# profit factor, return / max drawdown and the number of trades.
OOS_SCORE_WEIGHTS: dict[str, float] = {
    "sharpe": 0.35,
    "profit_factor": 0.25,
    "return_dd": 0.25,
    "trades": 0.15,
}


def clamp01(value: Any, default: float = 0.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v):
        return default
    return max(0.0, min(1.0, v))


def normalize_metric(name: str, value: Any) -> float | None:
    """Map one raw metric to 0..1 with a fixed, monotonic scale.

    Fixed scales keep the score stable while a run is still filling its bank;
    the score does not change when another strategy is accepted.
    """
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    if name == "sharpe":
        return clamp01(v / 2.0)
    if name == "profit_factor":
        return clamp01((v - 1.0) / 1.5)
    if name == "return_dd":
        return clamp01(v / 4.0)
    if name == "calmar":
        return clamp01(v / 2.0)
    if name == "sortino":
        return clamp01(v / 2.5)
    if name == "consistency":
        return clamp01(v / 100.0)
    if name == "max_dd":
        return clamp01(1.0 - v / 30.0)
    if name == "profit_concentration":
        # Share of gross profit from the best few trades.  20% is good,
        # 80% or more means the edge sits in a handful of trades.
        return clamp01(1.0 - (v - 0.20) / 0.60)
    if name == "trades":
        return clamp01(v / 100.0)
    return clamp01(v)


def segment_quality(metrics: dict[str, Any] | None) -> tuple[float, dict[str, float]]:
    """Weighted 0..1 quality of one segment, with the normalised components."""
    metrics = metrics or {}
    total = 0.0
    weighted = 0.0
    parts: dict[str, float] = {}
    for name, weight in SEGMENT_WEIGHTS.items():
        norm = normalize_metric(name, metrics.get(name))
        if norm is None:
            continue
        parts[name] = round(norm, 4)
        total += weight
        weighted += weight * norm
    if total <= 0:
        return 0.0, parts
    return weighted / total, parts


def segment_extras(daily_eq: Any, day_ts: Any, pnls: Any,
                   base: float) -> dict[str, float]:
    """Extra score inputs a legacy 9-metric result does not carry.

    Computed from the segment equity curve and its closed-trade P/L list:
    Calmar, Sortino, profitable-month share, profit concentration.
    """
    out: dict[str, float] = {
        "calmar": 0.0, "sortino": 0.0, "consistency": 0.0,
        "profit_concentration": 0.0,
    }
    eq = np.asarray(daily_eq if daily_eq is not None else [], dtype=np.float64)
    if len(eq) == 0 or base <= 0:
        return out
    curve = np.concatenate(([float(base)], eq))
    rets = np.diff(curve) / np.where(curve[:-1] == 0, np.nan, curve[:-1])
    rets = rets[np.isfinite(rets)]
    if len(rets) > 2:
        mean = float(rets.mean())
        std = float(rets.std(ddof=1))
        sharpe = (mean / std * math.sqrt(252)) if std > 0 else 0.0
        down = rets[rets < 0]
        dstd = float(down.std(ddof=1)) if len(down) > 1 else 0.0
        out["sortino"] = round(
            (mean / dstd * math.sqrt(252)) if dstd > 0 else 0.0, 4)
    peak = np.maximum.accumulate(curve)
    dd = np.where(peak > 0, (peak - curve) / peak, 0.0)
    max_dd = float(dd.max())
    net = float(curve[-1] / base - 1.0)
    years = max(len(eq) / 252.0, 1.0 / 252.0)
    if net > -1.0 and years > 0:
        cagr = (1.0 + net) ** (1.0 / years) - 1.0
    else:
        cagr = -1.0
    out["calmar"] = round(
        (cagr * 100.0 / (max_dd * 100.0)) if max_dd > 0 else 0.0, 4)

    ts = np.asarray(day_ts if day_ts is not None else [], dtype=np.int64)
    if len(ts) >= len(eq):
        ts = ts[-len(eq):]
        try:
            months = (ts // 86400 // 30)  # coarse but stable month buckets
            month_eq = np.array([eq[months == m][-1]
                                 for m in np.unique(months)], dtype=np.float64)
            prev = np.concatenate(([float(base)], month_eq[:-1]))
            mret = np.divide(month_eq - prev, prev,
                             out=np.zeros_like(prev),
                             where=np.abs(prev) > 1e-12)
            if len(mret):
                out["consistency"] = round(
                    100.0 * float((mret > 0).mean()), 4)
        except Exception:  # noqa: BLE001 - extras must never break a run
            pass

    pl = np.asarray(pnls if pnls is not None else [], dtype=np.float64)
    gross = float(pl[pl > 0].sum())
    if gross > 0 and len(pl):
        top = np.sort(pl[pl > 0])[-5:]
        out["profit_concentration"] = round(float(top.sum()) / gross, 4)
    return out


def _clean_number(value: Any, default: float = 0.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def robustness_score(robustness: dict[str, Any] | None) -> float:
    """0..1 robustness quality from a pre-bank robustness report."""
    if not robustness or robustness.get("skipped"):
        return 1.0
    checks = [c for c in (robustness.get("checks") or [])
              if not c.get("skipped")]
    if not checks:
        return 1.0
    passed = sum(1 for c in checks if c.get("passed"))
    return clamp01(passed / len(checks))


def oos_quality(metrics: dict[str, Any] | None) -> tuple[float, dict[str, float]]:
    """Weighted 0..1 quality of the out-of-sample segment for the score."""
    metrics = metrics or {}
    total = 0.0
    weighted = 0.0
    parts: dict[str, float] = {}
    for name, weight in OOS_SCORE_WEIGHTS.items():
        norm = normalize_metric(name, metrics.get(name))
        if norm is None:
            continue
        parts[name] = round(norm, 4)
        total += weight
        weighted += weight * norm
    if total <= 0:
        return 0.0, parts
    return weighted / total, parts


def seed_multiplier(seed_report: dict[str, Any] | None) -> float:
    """Score multiplier from a seed-robustness report (1.0 when absent)."""
    if not seed_report or seed_report.get("skipped"):
        return 1.0
    spread = clamp01(seed_report.get("spread"))
    mult = 1.0 - 0.5 * spread
    if not seed_report.get("passed", True):
        mult *= 0.5
    return mult


def score_strategy(is_metrics: dict[str, Any] | None,
                   oos_metrics: dict[str, Any] | None,
                   spec: dict[str, Any] | None = None,
                   complexity_penalty: float = 0.02,
                   robustness: dict[str, Any] | None = None,
                   seed_report: dict[str, Any] | None = None) -> float:
    """Total promotion score (0..100) from the out-of-sample metrics.

    - The score uses OOS Sharpe, profit factor, return / max drawdown and the
      number of trades, each mapped to 0..1 on a fixed scale.
    - Robustness evidence multiplies the score by 0.5..1.0: a strategy that
      fails walk-forward, parameter, cost or shuffle checks loses up to half
      its score.
    - Extra rule count subtracts ``complexity_penalty * 100`` per rule.
    """
    oos_q, _ = oos_quality(oos_metrics)
    base = 100.0 * oos_q
    robust = robustness_score(robustness)
    score = base * (0.5 + 0.5 * robust) * seed_multiplier(seed_report)
    extra_rules = max(0, _rule_count(spec) - 1) if spec is not None else 0
    score -= float(complexity_penalty) * 100.0 * extra_rules
    return round(max(0.0, score), 4)


def score_breakdown(is_metrics: dict[str, Any] | None,
                    oos_metrics: dict[str, Any] | None,
                    spec: dict[str, Any] | None = None,
                    complexity_penalty: float = 0.02,
                    robustness: dict[str, Any] | None = None,
                    seed_report: dict[str, Any] | None = None) -> dict[str, Any]:
    """Human-readable parts behind ``score_strategy``."""
    is_q, is_parts = segment_quality(is_metrics)
    oos_q, oos_parts = oos_quality(oos_metrics)
    base = 100.0 * oos_q
    robust = robustness_score(robustness)
    rules = _rule_count(spec) if spec is not None else 0
    pen = float(complexity_penalty) * 100.0 * max(0, rules - 1)
    return {
        "is_quality": round(is_q, 4),
        "oos_quality": round(oos_q, 4),
        "base": round(base, 4),
        "robustness": round(robust, 4),
        "seed_spread": (round(float(seed_report.get("spread") or 0.0), 4)
                        if seed_report and not seed_report.get("skipped")
                        else 0.0),
        "seed_multiplier": round(seed_multiplier(seed_report), 4),
        "complexity_penalty": round(pen, 4),
        "is_parts": is_parts,
        "oos_parts": oos_parts,
        "score": score_strategy(is_metrics, oos_metrics, spec,
                                complexity_penalty, robustness, seed_report),
    }


def _rule_count(spec: dict[str, Any] | None) -> int:
    if not spec:
        return 0
    from .strategy import all_exit_conditions

    entry = spec.get("entry") or {}
    count = len(entry.get("long") or []) + len(entry.get("short") or [])
    count += len(all_exit_conditions(spec.get("exit") or {}))
    return count


# ----------------------------------------------------------- overfitting tests
def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def probabilistic_sharpe_ratio(sharpe: float, n_obs: int,
                               skew: float = 0.0,
                               kurt: float = 3.0) -> float:
    """Probability that the true Sharpe is above zero (0..1).

    ``sharpe`` is annualised from daily observations, ``n_obs`` is the number
    of daily observations.
    """
    n = int(n_obs)
    if n < 3:
        return 0.0
    sr = _clean_number(sharpe) / math.sqrt(252.0)
    denom = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    if denom <= 0:
        return 0.0
    z = sr * math.sqrt(n - 1.0) / math.sqrt(denom)
    return clamp01(_norm_cdf(z))


def deflated_sharpe_ratio(sharpe: float, n_obs: int, n_trials: int = 1,
                          skew: float = 0.0, kurt: float = 3.0) -> float:
    """Deflated Sharpe probability after correcting for ``n_trials`` tests."""
    n = int(n_obs)
    trials = max(1, int(n_trials))
    if n < 3:
        return 0.0
    sr = _clean_number(sharpe) / math.sqrt(252.0)
    denom = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    if denom <= 0:
        return 0.0
    sr0 = 0.0
    if trials > 1:
        if trials == 2:
            emz = math.sqrt(2.0 * math.log(2.0))
        else:
            log_n = math.log(trials)
            emz = (math.sqrt(2.0 * log_n)
                   - (math.log(log_n) + math.log(4.0 * math.pi))
                   / (2.0 * math.sqrt(2.0 * log_n)))
        sr0 = emz * math.sqrt(denom / max(1, n - 1))
    z = (sr - sr0) * math.sqrt(n - 1.0) / math.sqrt(denom)
    return clamp01(_norm_cdf(z))


def cscv_pbo(returns_matrix: Any, blocks: int = 8) -> float:
    """Probability of backtest overfitting by CSCV (0..1).

    ``returns_matrix`` is T observations x N candidate variants.  Lower is
    better: 0.5 means the in-sample winner lands below the median
    out-of-sample half the time.
    """
    mat = np.asarray(returns_matrix, dtype=np.float64)
    if mat.ndim != 2 or mat.shape[0] < 4 or mat.shape[1] < 2:
        return 0.0
    s = max(4, int(blocks))
    if s % 2:
        s -= 1
    s = min(s, mat.shape[0])
    if s < 4 or s % 2:
        return 0.0
    edges = np.linspace(0, mat.shape[0], s + 1, dtype=int)
    parts = [mat[edges[i]:edges[i + 1]] for i in range(s)]
    combos = list(itertools.combinations(range(s), s // 2))
    if len(combos) > 500:
        combos = combos[:500]
    overfit = 0
    total = 0
    for combo in combos:
        chosen = set(combo)
        is_rows = np.concatenate([parts[i] for i in combo], axis=0)
        oos_rows = np.concatenate([parts[i] for i in range(s)
                                   if i not in chosen], axis=0)
        if len(is_rows) < 2 or len(oos_rows) < 2:
            continue
        is_sharpe = np.array([
            _col_sharpe(is_rows[:, j]) for j in range(mat.shape[1])])
        oos_sharpe = np.array([
            _col_sharpe(oos_rows[:, j]) for j in range(mat.shape[1])])
        best = int(np.nanargmax(is_sharpe))
        order = np.argsort(np.argsort(oos_sharpe))
        rank = float(order[best]) / max(1, mat.shape[1] - 1)
        total += 1
        if rank <= 0.5:
            overfit += 1
    return round(overfit / total, 4) if total else 0.0


def _col_sharpe(col: np.ndarray) -> float:
    vals = col[np.isfinite(col)]
    if len(vals) < 2:
        return -1e9
    std = float(vals.std(ddof=1))
    return float(vals.mean() / std) if std > 1e-12 else -1e9
