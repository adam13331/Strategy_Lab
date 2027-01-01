from __future__ import annotations

import numpy as np

from sqx.strategy import RobustnessGate
from sqx.validation import generation_statistical_gate


def _result(sharpe: float) -> dict:
    return {
        "metrics_is": {"sharpe": sharpe},
        "daily_eq": np.cumprod(np.full(200, 1.001)) * 10_000.0,
        "split_day": 150,
    }


def test_generation_gate_corrects_for_trial_count():
    cfg = RobustnessGate(enabled=True, overfitting=True, min_deflated_sharpe=0.5)
    few = generation_statistical_gate(_result(1.5), cfg, trials=1)
    many = generation_statistical_gate(_result(1.5), cfg, trials=5000)
    assert few["passed"] is True
    assert many["passed"] is False
    assert many["reason"] == "deflated_sharpe"
    assert many["trials"] == 5000
    assert many["deflated_sharpe"] < few["deflated_sharpe"]


def test_generation_gate_skips_when_disabled():
    cfg = RobustnessGate(enabled=False)
    out = generation_statistical_gate(_result(0.0), cfg, trials=10)
    assert out["passed"] is True and out["skipped"] is True


def test_generation_gate_runs_rolling_pbo_and_reality_check():
    rng = np.random.default_rng(3)
    history = [
        {day: float(-0.001 + rng.normal(0.0, 0.002)) for day in range(60)}
        for _ in range(6)
    ]
    cfg = RobustnessGate(
        enabled=True, overfitting=True, min_deflated_sharpe=0.0,
        rolling_min_candidates=5, max_pbo=0.0, max_reality_check_p=0.0,
        rc_bootstrap=50)
    out = generation_statistical_gate(_result(5.0), cfg, trials=1,
                                      history=history)
    assert out["rolling_candidates"] == 6
    assert out["pbo"] is not None
    assert out["reality_check_p"] is not None
    assert out["passed"] is False
    assert out["reason"] in ("pbo", "reality_check")

    small = generation_statistical_gate(
        _result(5.0), cfg, trials=1, history=history[:2])
    assert small["passed"] is True
    assert small["pbo"] is None
    assert small["rolling_candidates"] == 2
