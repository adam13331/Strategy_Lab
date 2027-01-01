from __future__ import annotations

import pytest

from sqx import holdout
from sqx.holdout import HoldoutLimitError, take_look
from sqx.store import Store


def test_holdout_look_is_recorded_and_filtered(tmp_path):
    s = Store(tmp_path / "holdout.duckdb")
    out = take_look("revalidation", strategy_id="s1", bank_id="b1",
                    detail={"oos_pct": 40}, limit=0, store_obj=s)
    assert out["look_id"].startswith("look_")
    assert out["looks_used"] == 1
    assert s.count_holdout_looks(strategy_id="s1") == 1
    assert s.count_holdout_looks(purpose="revalidation") == 1
    assert s.count_holdout_looks(purpose="stress") == 0
    rows = s.list_holdout_looks(strategy_id="s1")
    assert rows and rows[0]["detail"]["oos_pct"] == 40
    assert rows[0]["purpose"] == "revalidation"
    assert rows[0]["bank_id"] == "b1"


def test_holdout_budget_blocks_extra_looks(tmp_path):
    s = Store(tmp_path / "holdout.duckdb")
    take_look("revalidation", strategy_id="s1", limit=1, store_obj=s)
    with pytest.raises(HoldoutLimitError):
        take_look("walk_forward", strategy_id="s1", limit=1, store_obj=s)
    # A refused look is not written.
    assert s.count_holdout_looks(strategy_id="s1") == 1
    # Another strategy has its own budget.
    take_look("revalidation", strategy_id="s2", limit=1, store_obj=s)
    assert s.count_holdout_looks(strategy_id="s2") == 1


def test_holdout_zero_limit_only_records(tmp_path):
    s = Store(tmp_path / "holdout.duckdb")
    for _ in range(3):
        take_look("revalidation", strategy_id="s1", limit=0, store_obj=s)
    assert s.count_holdout_looks(strategy_id="s1") == 3


def test_holdout_summary_counts_by_purpose(tmp_path):
    s = Store(tmp_path / "holdout.duckdb")
    take_look("revalidation", strategy_id="s1", limit=0, store_obj=s)
    take_look("retest", strategy_id="s1", limit=0, store_obj=s)
    out = holdout.summary(store_obj=s)
    assert out["total"] == 2
    counts = {r["purpose"]: r["looks"] for r in out["by_purpose"]}
    assert counts["revalidation"] == 1
    assert counts["retest"] == 1
