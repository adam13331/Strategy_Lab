"""Holdout access ledger and look budget.

The out-of-sample (holdout) slice is the last check of a strategy. Every
evaluation that reads it leaves a record, so repeated checks cannot quietly
turn the holdout into another training set.

Set ``SQX_HOLDOUT_MAX_LOOKS`` to a positive number to limit how many recorded
looks one strategy may have. The default is 0 (record only), because
revalidation is designed to be repeated as new data arrives. When the limit is
set, the next look is refused instead of recorded.
"""

from __future__ import annotations

import os
from typing import Any

from .store import store

MAX_LOOKS_ENV = "SQX_HOLDOUT_MAX_LOOKS"


class HoldoutLimitError(RuntimeError):
    """Raised when a strategy has used its holdout look budget."""


def max_looks() -> int:
    """Configured look limit per strategy (0 = no limit)."""
    raw = os.environ.get(MAX_LOOKS_ENV, "0")
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


def take_look(
    purpose: str,
    *,
    strategy_id: str = "",
    run_id: str = "",
    bank_id: str = "",
    detail: dict[str, Any] | None = None,
    limit: int | None = None,
    store_obj: Any = None,
) -> dict[str, Any]:
    """Check the budget, then record one look in the ledger.

    ``limit`` overrides the environment setting (used by tests and callers).
    A limit of 0 means record only. The budget is per strategy, across purposes.
    """
    st = store_obj or store
    cap = max_looks() if limit is None else max(0, int(limit))
    used = (st.count_holdout_looks(strategy_id=strategy_id)
            if strategy_id else 0)
    if cap > 0 and strategy_id and used >= cap:
        raise HoldoutLimitError(
            f"Holdout look budget reached for {strategy_id} ({used}/{cap}). "
            "Use a new data snapshot or a research split.")
    look_id = st.record_holdout_look(
        purpose=purpose, run_id=run_id, bank_id=bank_id,
        strategy_id=strategy_id, detail=detail)
    return {
        "look_id": look_id,
        "purpose": purpose,
        "looks_used": used + 1,
        "limit": cap,
    }


def summary(store_obj: Any = None) -> dict[str, Any]:
    """Counts by purpose plus the configured limit."""
    st = store_obj or store
    counts = st.holdout_counts()
    return {
        "max_looks": max_looks(),
        "by_purpose": counts,
        "total": sum(int(r.get("looks") or 0) for r in counts),
    }
