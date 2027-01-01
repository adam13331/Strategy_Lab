"""Deterministic replay of a stored strategy.

Re-runs one spec from its stored record on current data and compares the
recorded metrics with the new result.  A match proves the record still
reproduces the same strategy and that the data/manifest has not changed in a
way that moves the numbers.
"""

from __future__ import annotations

from typing import Any

from .engine import IndicatorCache, execution_timeframe, load_context, run_backtest
from .revalidate import _metrics_for_store, compare
from .store import store
from .strategy import Session

DEFAULT_TOLERANCE: dict[str, float] = {
    "trades": 0.0,
    "net_return": 0.01,
    "max_dd": 0.01,
    "sharpe": 0.001,
    "profit_factor": 0.001,
    "return_dd": 0.001,
    "win_rate": 0.01,
}

DEFAULT_SESSION = Session().model_dump()


def replay_record(
    record: dict[str, Any],
    ctx: Any,
    *,
    tolerance: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Replay one stored record against an already loaded context."""
    spec = record.get("spec") or {}
    result = run_backtest(spec, ctx, IndicatorCache())
    recomputed = {
        "is": _metrics_for_store(result.get("metrics_is") or {}),
        "oos": _metrics_for_store(result.get("metrics_oos") or {}),
        "all": _metrics_for_store(result.get("metrics_all") or {}),
    }
    recorded = {
        "is": record.get("metrics_is") or {},
        "oos": record.get("metrics_oos") or {},
        "all": record.get("metrics_all") or {},
    }
    tol = {**DEFAULT_TOLERANCE, **(tolerance or {})}
    checks: list[dict[str, Any]] = []
    delta: dict[str, Any] = {}
    for segment in ("is", "oos"):
        old = recorded.get(segment) or {}
        new = recomputed.get(segment) or {}
        if not old:
            continue
        delta[segment] = compare(old, new)
        for key, limit in tol.items():
            if key not in old or key not in new:
                continue
            try:
                a = float(old.get(key))
                b = float(new.get(key))
            except (TypeError, ValueError):
                continue
            diff = abs(b - a)
            checks.append({
                "segment": segment,
                "metric": key,
                "recorded": round(a, 4),
                "replayed": round(b, 4),
                "difference": round(diff, 4),
                "tolerance": float(limit),
                "passed": bool(diff <= float(limit)),
            })
    matched = bool(checks) and all(c["passed"] for c in checks)
    return {
        "strategy_id": record.get("strategy_id"),
        "symbol": record.get("symbol") or spec.get("symbol"),
        "timeframe": record.get("timeframe") or spec.get("timeframe"),
        "matched": matched,
        "checks": checks,
        "failed": [c for c in checks if not c["passed"]],
        "delta": delta,
        "recomputed": recomputed,
        "recorded": recorded,
        "tolerance": tol,
        "provenance": record.get("provenance") or {},
    }


def replay_strategy(
    strategy_id: str,
    bank_id: str | None = None,
    *,
    oos_pct: int = 40,
    tolerance: dict[str, float] | None = None,
    ctx: Any = None,
) -> dict[str, Any]:
    """Replay one stored strategy from the bank or the run records."""
    record = store.get_bank_strategy(bank_id, strategy_id) if bank_id else None
    if record is None:
        record = store.get_strategy(strategy_id)
    if record is None:
        raise ValueError(f"Unknown strategy: {strategy_id}")
    if bank_id is not None:
        record.setdefault("strategy_id", strategy_id)
    spec = record.get("spec") or {}
    symbol = record.get("symbol") or spec.get("symbol")
    timeframe = record.get("timeframe") or spec.get("timeframe")
    if ctx is None:
        ctx = load_context(
            symbol, timeframe, oos_pct,
            spec.get("session") or DEFAULT_SESSION,
            execution_timeframe=execution_timeframe(
                timeframe, (spec.get("meta") or {}).get("precision")),
            purge_days=2)
    out = replay_record(record, ctx, tolerance=tolerance)
    out["bank_id"] = bank_id
    return out
