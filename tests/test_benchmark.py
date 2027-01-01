from __future__ import annotations

import numpy as np

from sqx import statistics


def test_alpha_beta_perfect_tracking():
    rng = np.random.default_rng(7)
    bench = rng.normal(0.0004, 0.01, 400)
    out = statistics.alpha_beta(bench, bench)
    assert out["valid"] is True
    assert out["observations"] == 400
    assert abs(out["beta"] - 1.0) <= 1e-3
    assert abs(out["alpha"]) <= 1e-2
    assert abs(out["tracking_error"]) <= 1e-2
    assert abs(out["correlation"] - 1.0) <= 1e-3


def test_alpha_beta_detects_outperformance_and_beta():
    rng = np.random.default_rng(11)
    bench = rng.normal(0.0002, 0.01, 500)
    strategy = 0.0004 + 1.5 * bench + rng.normal(0.0, 0.002, 500)
    out = statistics.alpha_beta(strategy, bench)
    assert out["valid"] is True
    assert abs(out["beta"] - 1.5) < 0.05
    assert out["alpha"] > 5.0
    assert out["tracking_error"] > 0.0
    assert out["information_ratio"] > 0.0


def test_alpha_beta_rejects_short_or_flat_input():
    short = statistics.alpha_beta([0.01] * 5, [0.01] * 5)
    assert short["valid"] is False
    flat = statistics.alpha_beta(np.zeros(60), np.zeros(60))
    assert flat["valid"] is False
