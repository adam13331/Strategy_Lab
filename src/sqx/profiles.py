"""One user-editable portfolio profile over every metric the composer imports.

There are no fixed prop-firm, personal or broker profiles any more.  The
catalog below lists every metric a composed portfolio reports.  The user sets
``>=`` or ``<=``, a threshold and a weight per metric; weight 0 keeps the metric
in the table but leaves it out of the score.
"""

from __future__ import annotations

from typing import Any

DEFAULT_PROFILE = "custom"

# key -> label, unit, default op, default threshold, default weight, rule text
METRIC_CATALOG: list[dict[str, Any]] = [
    {"key": "net_return", "label": "Net return", "unit": "%", "op": ">=",
     "threshold": 0.0, "weight": 0.0,
     "rule": "Total return over the composed window"},
    {"key": "ann_return", "label": "Annualised return", "unit": "%", "op": ">=",
     "threshold": 0.0, "weight": 0.0,
     "rule": "Compound annual return"},
    {"key": "ann_vol", "label": "Annualised volatility", "unit": "%", "op": "<=",
     "threshold": 20.0, "weight": 5.0,
     "rule": "Keeps leverage and margin swings manageable"},
    {"key": "sharpe", "label": "Sharpe ratio", "unit": "", "op": ">=",
     "threshold": 1.0, "weight": 20.0,
     "rule": "Return per unit of total risk"},
    {"key": "sortino", "label": "Sortino ratio", "unit": "", "op": ">=",
     "threshold": 1.5, "weight": 15.0,
     "rule": "Return per unit of downside risk"},
    {"key": "max_dd", "label": "Max drawdown", "unit": "%", "op": "<=",
     "threshold": 20.0, "weight": 20.0,
     "rule": "Deepest peak-to-trough fall"},
    {"key": "return_dd", "label": "Return / drawdown", "unit": "x", "op": ">=",
     "threshold": 2.0, "weight": 10.0,
     "rule": "Net return divided by max drawdown"},
    {"key": "calmar", "label": "Calmar ratio", "unit": "", "op": ">=",
     "threshold": 1.0, "weight": 15.0,
     "rule": "Annual return divided by max drawdown"},
    {"key": "monthly_win_rate", "label": "Monthly win rate", "unit": "%",
     "op": ">=", "threshold": 55.0, "weight": 10.0,
     "rule": "Share of positive months"},
    {"key": "best_month", "label": "Best month", "unit": "%", "op": ">=",
     "threshold": 0.0, "weight": 0.0,
     "rule": "Best monthly return"},
    {"key": "worst_month", "label": "Worst month", "unit": "%", "op": ">=",
     "threshold": -10.0, "weight": 0.0,
     "rule": "Worst monthly return"},
    {"key": "max_daily_loss", "label": "Worst daily loss", "unit": "%", "op": "<=",
     "threshold": 5.0, "weight": 0.0,
     "rule": "Largest single-day loss"},
    {"key": "var95_daily", "label": "Daily VaR (95%)", "unit": "%", "op": "<=",
     "threshold": 3.0, "weight": 0.0,
     "rule": "5th percentile daily loss"},
    {"key": "var95_monthly", "label": "Monthly VaR (95%)", "unit": "%", "op": "<=",
     "threshold": 6.5, "weight": 0.0,
     "rule": "5th percentile monthly loss"},
    {"key": "best_day_share", "label": "Best day share of profit", "unit": "%",
     "op": "<=", "threshold": 50.0, "weight": 0.0,
     "rule": "Share of gross profit from the best day"},
    {"key": "active_days", "label": "Active days", "unit": "", "op": ">=",
     "threshold": 0.0, "weight": 0.0,
     "rule": "Days with a non-zero return"},
    {"key": "last_6m_return", "label": "Return, last 6 months", "unit": "%",
     "op": ">=", "threshold": 0.0, "weight": 0.0,
     "rule": "Trailing six-month return"},
    {"key": "max_dd_6m", "label": "Max drawdown, last 6 months", "unit": "%",
     "op": "<=", "threshold": 15.0, "weight": 0.0,
     "rule": "Recent drawdown depth"},
    {"key": "underwater_days", "label": "Longest underwater period", "unit": "d",
     "op": "<=", "threshold": 365.0, "weight": 5.0,
     "rule": "Recovery time from a new high"},
    {"key": "risk_stability", "label": "Risk stability", "unit": "%", "op": ">=",
     "threshold": 60.0, "weight": 0.0,
     "rule": "Stability of rolling volatility"},
    {"key": "months", "label": "Track record", "unit": "m", "op": ">=",
     "threshold": 6.0, "weight": 0.0,
     "rule": "Months of return history"},
    {"key": "exposure", "label": "Exposure", "unit": "x", "op": "<=",
     "threshold": 2.0, "weight": 0.0,
     "rule": "Portfolio exposure multiplier"},
    {"key": "avg_corr", "label": "Avg pairwise correlation", "unit": "", "op": "<=",
     "threshold": 0.5, "weight": 0.0,
     "rule": "Average correlation between selected strategies"},
    {"key": "diversification_ratio", "label": "Diversification ratio",
     "unit": "", "op": ">=", "threshold": 1.0, "weight": 0.0,
     "rule": "Weighted strategy volatility divided by portfolio volatility"},
    {"key": "trades", "label": "Trades", "unit": "", "op": ">=",
     "threshold": 0.0, "weight": 0.0,
     "rule": "Total closed trades in the portfolio"},
]

def default_rules() -> list[dict[str, Any]]:
    return [dict(rule) for rule in METRIC_CATALOG]


def default_profile() -> dict[str, Any]:
    return {
        "id": DEFAULT_PROFILE,
        "label": "Custom profile",
        "subtitle": "Set your own direction, threshold and weight for every portfolio metric. Weight 0 leaves a metric out of the score.",
        "rules": default_rules(),
        "notes": [
            "Every metric the composer reports is listed here.",
            "Changes apply to the next composition.",
        ],
        "sources": [],
    }


def get_profile(profile_id: str | None = None) -> dict[str, Any]:
    # Old ids (personal, propfirm, darwinex) map to the single custom profile.
    return default_profile()


def list_profiles() -> list[dict[str, Any]]:
    return [default_profile()]


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


def _ratio(op: str, value: float | None, threshold: float) -> tuple[float, bool]:
    if value is None:
        return 0.0, False
    if op == ">=":
        ok = value >= threshold
        ratio = (value / threshold) if threshold > 0 else (1.0 if ok else 0.0)
    else:
        ok = value <= threshold
        if threshold <= 0:
            ratio = 1.0 if ok else 0.0
        else:
            ratio = (threshold / value) if value > 0 else 1.0
    return _clamp(ratio), ok


def evaluate(profile_id: str | None, metrics: dict[str, Any],
             profile_rules: dict[str, Any] | None = None) -> dict[str, Any]:
    """Score a portfolio against the user's metric thresholds (0-100).

    ``profile_rules`` maps a metric key to ``{op, threshold, weight}``; missing
    keys fall back to the defaults. All metrics stay in ``checks``; weight 0
    marks a metric as disabled for scoring.
    """
    profile = get_profile(profile_id)
    profile_rules = profile_rules or {}
    base_by_key = {r["key"]: r for r in profile["rules"]}
    # Include any custom rule key the caller sends, even beyond the catalog.
    keys = list(base_by_key)
    for key in profile_rules:
        if key not in base_by_key:
            keys.append(key)
    checks: list[dict[str, Any]] = []
    total_weight = 0.0
    earned = 0.0
    active_count = 0
    passed_count = 0
    for key in keys:
        base = base_by_key.get(key) or {
            "key": key, "label": key.replace("_", " ").title(), "unit": "",
            "op": ">=", "threshold": 0.0, "weight": 0.0, "rule": "",
        }
        custom = profile_rules.get(key)
        if not isinstance(custom, dict):
            custom = {}
        op = str(custom.get("op", base["op"]))
        if op not in (">=", "<="):
            op = base["op"]
        try:
            threshold = float(custom.get("threshold", base["threshold"]))
        except (TypeError, ValueError):
            threshold = float(base["threshold"])
        try:
            weight = float(custom.get("weight", base["weight"]))
        except (TypeError, ValueError):
            weight = float(base["weight"])
        weight = max(0.0, weight)
        enabled = weight > 0
        value = metrics.get(key)
        if enabled:
            ratio, ok = _ratio(op, value, threshold)
            total_weight += weight
            earned += ratio * weight
            active_count += 1
            if ok:
                passed_count += 1
            points = round(ratio * weight, 1)
        else:
            ok = True
            ratio = 0.0
            points = 0.0
        checks.append({
            "key": key,
            "label": base["label"],
            "value": value,
            "op": op,
            "threshold": round(threshold, 4),
            "default_threshold": base["threshold"],
            "custom": bool(custom),
            "unit": base["unit"],
            "weight": weight,
            "rule": base["rule"],
            "enabled": enabled,
            "ok": ok,
            "points": points,
        })
    score = round(100.0 * earned / total_weight, 1) if total_weight > 0 else 0.0
    return {
        "id": profile["id"],
        "label": profile["label"],
        "score": score,
        "rules_passed": passed_count,
        "rules_total": active_count,
        "all_passed": active_count > 0 and passed_count == active_count,
        "weight_total": round(total_weight, 2),
        "checks": checks,
    }
