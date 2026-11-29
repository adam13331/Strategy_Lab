"""Diversity filters: families, near-duplicates and the correlation gate."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sqx import diversity as dv
from sqx.strategy import Diversification


def spec(params: int = 14, indicator: str = "rsi", sl: str = "atr") -> dict:
    return {
        "direction": "both",
        "entry": {
            "long": [{"indicator": indicator, "output": indicator, "operator": "lt",
                      "params": {"period": params},
                      "operand": {"kind": "level", "value": 30}}],
            "short": [],
        },
        "execution": {"orders": [{"type": "market"}]},
        "exit": {"conditions": [],
                 "stop_loss": {"mode": "stop_loss", "type": sl,
                               "atr_period": 14, "atr_mult": 2.5, "pips": 40},
                 "take_profit": {"mode": "none"},
                 "trailing": {"mode": "none"},
                 "opposite_signal": "ignore", "max_bars_in_trade": 0},
    }


def returns(seed: int = 1, n: int = 60) -> dict[int, float]:
    rng = np.random.default_rng(seed)
    values = rng.normal(0, 0.01, n)
    return {1_600_000_000 + i * 86_400: float(v) for i, v in enumerate(values)}


# ------------------------------------------------------------------ identities
def test_family_ignores_parameters():
    assert dv.family_key(spec(14)) == dv.family_key(spec(28))


def test_family_changes_with_the_idea():
    assert dv.family_key(spec(14)) != dv.family_key(spec(14, indicator="ema"))
    assert dv.family_key(spec(14, sl="fixed")) != dv.family_key(spec(14, sl="atr"))


def test_fingerprint_catches_neighbouring_parameters_only():
    assert dv.fingerprint(spec(14)) == dv.fingerprint(spec(15))
    assert dv.fingerprint(spec(14)) != dv.fingerprint(spec(40))


def test_is_daily_returns_skips_the_first_day():
    eq = [100.0, 110.0, 99.0]
    days = [10, 20, 30]
    out = dv.is_daily_returns(eq, days, split_day=3)
    assert set(out) == {20, 30}
    assert out[20] == pytest.approx(0.1)
    assert out[30] == pytest.approx(-0.1)


# --------------------------------------------------------------------- tracker
def _tracker(**kw) -> dv.DiversificationTracker:
    return dv.DiversificationTracker(Diversification(**kw), target=100)


def test_correlation_gate_rejects_a_clone():
    tracker = _tracker(max_correlation=0.85, near_duplicate=False)
    series = returns(1)
    tracker.add("a", spec(14), series)
    verdict = tracker.check(spec(28), series, trades=40)
    assert verdict["reject"].startswith("correlation:")
    assert verdict["corr_max"] == pytest.approx(1.0, abs=1e-6)
    assert verdict["nearest"] == "a"


def test_correlation_gate_lets_different_series_through():
    tracker = _tracker(max_correlation=0.85, near_duplicate=False)
    tracker.add("a", spec(14), returns(1))
    verdict = tracker.check(spec(28), returns(2), trades=40)
    assert verdict["reject"] is None


def test_short_history_is_not_correlated():
    tracker = _tracker(max_correlation=0.85, near_duplicate=False, min_trades=20)
    tracker.add("a", spec(14), returns(1))
    verdict = tracker.check(spec(28), returns(1), trades=5)
    assert verdict["reject"] is None


def test_near_duplicate_is_rejected():
    tracker = _tracker(max_correlation=1.0, near_duplicate=True)
    tracker.add("a", spec(14), returns(1))
    verdict = tracker.check(spec(15), returns(2), trades=40)
    assert verdict["reject"].startswith("near_duplicate:a")


def test_family_cap_counts_regardless_of_parameters():
    tracker = _tracker(max_correlation=1.0, near_duplicate=False, family_cap=1)
    tracker.add("a", spec(14), returns(1))
    assert tracker.check(spec(30), returns(2), trades=40)["reject"].startswith("family_cap:")
    # another family is still allowed
    assert tracker.check(spec(14, indicator="ema"), returns(3), trades=40)["reject"] is None


def test_family_cap_from_the_accepted_target():
    tracker = _tracker(max_correlation=1.0, near_duplicate=False,
                       family_cap_pct=10.0)
    assert tracker.cap_per_family == 10


def test_summary_counts_families():
    tracker = _tracker()
    tracker.add("a", spec(14), returns(1))
    tracker.add("b", spec(28), returns(2))
    tracker.add("c", spec(14, indicator="ema"), returns(3))
    assert tracker.summary()["accepted"] == 3
    assert tracker.summary()["families"] == 2
    assert tracker.summary()["largest_family"] == 2


# -------------------------------------------------------------------- clusters
def test_clusters_group_correlated_strategies():
    ids = ["a", "b", "c"]
    corr = pd.DataFrame([[1.0, 0.9, 0.1],
                         [0.9, 1.0, 0.2],
                         [0.1, 0.2, 1.0]], index=ids, columns=ids)
    clusters = dv._clusters(corr, ids, threshold=0.8)
    sizes = sorted(c["size"] for c in clusters)
    assert sizes == [1, 2]
    big = next(c for c in clusters if c["size"] == 2)
    assert big["members"] == ["a", "b"]
