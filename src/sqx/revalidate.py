"""Automatic revalidation of banked strategies.

A strategy in the bank was accepted on data that later grew.  Revalidation
re-runs it on today's data, applies the same acceptance rules (segment gates,
decay ratios, quick checks) and stores the comparison, so a bank is a living
record instead of a snapshot.

Only stored strategies are touched: revalidation never edits a spec, it records
what the strategy would do now.
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from .engine import Context, IndicatorCache, load_context, run_backtest
from .holdout import HoldoutLimitError, take_look
from .runtime import load_runtime
from .store import store
from .strategy import Acceptance, Session, SplitPlan
from .validation import evaluate, quick_checks

DEFAULT_SESSION = Session().model_dump()


def _metrics_for_store(metrics: dict[str, Any]) -> dict[str, Any]:
    """Keep the numbers a comparison needs, drop nested/monster values."""
    keys = ("trades", "net_return", "max_dd", "sharpe", "profit_factor",
            "return_dd", "win_rate", "stagnation_days")
    return {k: metrics.get(k) for k in keys}


def compare(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Per-metric change between the stored and the recomputed metrics."""
    out: dict[str, Any] = {}
    for key in ("trades", "net_return", "max_dd", "sharpe", "profit_factor",
                "return_dd", "win_rate"):
        old = (before or {}).get(key)
        new = (after or {}).get(key)
        if isinstance(old, (int, float)) and isinstance(new, (int, float)):
            out[key] = round(float(new) - float(old), 4)
    return out


def revalidate_spec(spec: dict[str, Any], symbol: str, timeframe: str,
                    oos_pct: int = 40, acceptance: Acceptance | None = None,
                    split: SplitPlan | None = None,
                    session: dict[str, Any] | None = None,
                    previous: dict[str, Any] | None = None,
                    with_quick_checks: bool = True,
                    ctx: Context | None = None) -> dict[str, Any]:
    """Re-run one spec on current data and evaluate it."""
    acceptance = acceptance or Acceptance()
    split = split or SplitPlan()
    if ctx is None:
        ctx = load_context(symbol, timeframe, oos_pct,
                           session or DEFAULT_SESSION,
                           execution_timeframe=execution_timeframe(
                               timeframe, (spec.get("meta") or {}).get("precision")),
                           purge_days=split.purge_days)
    result = run_backtest(spec, ctx, IndicatorCache())
    verdict = evaluate(result, acceptance, split)
    quick_cfg = (split.quick_checks if with_quick_checks
                 else split.quick_checks.model_copy(update={"enabled": False}))
    quick = quick_checks(spec, ctx, result, quick_cfg)
    passed = bool(verdict["accepted"] and quick["passed"])
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "status": "passed" if passed else "failed",
        "accepted": passed,
        "gate_segment": verdict["segment"],
        "reason": verdict["reason"] or (
            "quick:" + ",".join(c["name"] for c in quick["checks"]
                                if not c.get("passed")) if not quick["passed"] else ""),
        "ratios": verdict["ratios"],
        "checks": verdict["checks"],
        "quick": quick,
        "metrics": {
            "is": _metrics_for_store(result.get("metrics_is") or {}),
            "oos": _metrics_for_store(result.get("metrics_oos") or {}),
            "all": _metrics_for_store(result.get("metrics_all") or {}),
        },
        "previous": previous or {},
        "delta": compare(previous or {}, result.get("metrics_all") or {}),
        "split_day": int(result.get("split_day") or 0),
    }


def revalidate_strategy(strategy_id: str, bank_id: str | None = None,
                        **kwargs: Any) -> dict[str, Any]:
    """Revalidate one stored strategy (bank copy first, then the run record)."""
    record = store.get_bank_strategy(bank_id, strategy_id) if bank_id else None
    if record is None:
        record = store.get_strategy(strategy_id)
    if record is None:
        raise ValueError(f"Unknown strategy: {strategy_id}")
    spec = record.get("spec") or {}
    previous = record.get("metrics_oos") or {}
    take_look("revalidation", strategy_id=strategy_id, bank_id=bank_id or "",
              detail={"oos_pct": kwargs.get("oos_pct", 40)})
    result = revalidate_spec(spec, record.get("symbol") or spec.get("symbol"),
                             record.get("timeframe") or spec.get("timeframe"),
                             previous=previous, **kwargs)
    result["strategy_id"] = strategy_id
    result["bank_id"] = bank_id
    try:
        store.clear_revalidation_marks(bank_id=bank_id, strategy_id=strategy_id)
    except Exception:  # noqa: BLE001 - marking is advisory
        pass
    return result


def revalidate_bank(bank_id: str, limit: int | None = None,
                    persist: bool = True, **kwargs: Any) -> dict[str, Any]:
    """Revalidate every strategy of a bank, newest acceptance rules included."""
    rows = store.list_bank_strategies(bank_id, limit=limit or 500)
    out: list[dict[str, Any]] = []
    contexts: dict[tuple[str, str], Context] = {}
    split = kwargs.pop("split", None) or SplitPlan()
    spec_kwargs = {k: v for k, v in kwargs.items()
                   if k in ("oos_pct", "acceptance", "with_quick_checks")}

    # One context per market/timeframe, loaded before the pool starts.
    for row in rows:
        spec = row.get("spec") or {}
        symbol = row.get("symbol") or spec.get("symbol")
        timeframe = row.get("timeframe") or spec.get("timeframe")
        key = (symbol, timeframe)
        if key not in contexts:
            contexts[key] = load_context(
                symbol, timeframe, kwargs.get("oos_pct", 40),
                kwargs.get("session") or DEFAULT_SESSION,
                execution_timeframe=execution_timeframe(
                    timeframe, (spec.get("meta") or {}).get("precision")),
                purge_days=split.purge_days)

    def one(row: dict[str, Any]) -> dict[str, Any]:
        spec = row.get("spec") or {}
        symbol = row.get("symbol") or spec.get("symbol")
        timeframe = row.get("timeframe") or spec.get("timeframe")
        try:
            take_look("revalidation",
                      strategy_id=row.get("strategy_id") or "",
                      bank_id=bank_id,
                      detail={"oos_pct": spec_kwargs.get("oos_pct", 40)})
            return revalidate_spec(spec, symbol, timeframe,
                                   previous=row.get("metrics_oos") or {},
                                   split=split, ctx=contexts[(symbol, timeframe)],
                                   **spec_kwargs)
        except HoldoutLimitError as exc:
            return {"strategy_id": row.get("strategy_id"), "bank_id": bank_id,
                    "symbol": symbol, "timeframe": timeframe,
                    "status": "blocked", "accepted": False, "reason": str(exc)}
        except Exception as exc:  # noqa: BLE001 - one bad row must not stop the bank
            return {"strategy_id": row.get("strategy_id"), "bank_id": bank_id,
                    "symbol": symbol, "timeframe": timeframe,
                    "status": "error", "accepted": False,
                    "reason": f"{type(exc).__name__}: {exc}"}

    # The rows are independent and the contexts are read-only, so the bank is
    # revalidated with the same worker count a run uses.
    workers = max(1, load_runtime().effective_workers())
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, rows))

    for res in results:            # persistence stays on the calling thread
        res["strategy_id"] = res.get("strategy_id")
        res["bank_id"] = bank_id
        out.append(res)
        if persist:
            store.insert_revalidation(res)
    if persist:
        try:
            store.clear_revalidation_marks(bank_id=bank_id)
        except Exception:  # noqa: BLE001 - marking is advisory
            pass
    passed = sum(1 for r in out if r.get("accepted"))
    return {
        "bank_id": bank_id,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "total": len(out),
        "passed": passed,
        "failed": len(out) - passed,
        "pass_rate": round(passed / len(out), 4) if out else 0.0,
        "results": out,
    }


def run_id() -> str:
    return "rev_" + uuid.uuid4().hex[:10]
