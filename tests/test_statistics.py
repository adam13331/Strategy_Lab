from __future__ import annotations

import numpy as np

from sqx.statistics import (block_bootstrap_drawdown, purged_cpcv_splits,
                            reality_check_p)


def test_cpcv_splits_cover_every_row_and_never_overlap():
    splits = purged_cpcv_splits(120, groups=6, test_groups=2, purge=0)
    assert len(splits) == 15
    for split in splits:
        train, test = split["train_idx"], split["test_idx"]
        assert len(test) == 40
        assert len(train) == 80
        assert set(train.tolist()).isdisjoint(test.tolist())
        assert set(train.tolist()) | set(test.tolist()) == set(range(120))
        seen = set()
        for group in split["test_groups"]:
            seen.add(group)
        assert len(seen) == 2


def test_cpcv_purge_removes_rows_next_to_test_blocks():
    splits = purged_cpcv_splits(120, groups=6, test_groups=1, purge=5)
    assert len(splits) == 6
    for split in splits:
        train = split["train_idx"]
        test = split["test_idx"]
        gap = np.min(np.abs(train[:, None] - test[None, :]))
        # Group edges are multiples of 20, so training keeps at least 5 rows
        # away from the test block except where the series ends.
        assert gap >= 5 or len(train) == 0


def test_cpcv_rejects_bad_configuration():
    for kwargs in ({"n_obs": 1}, {"n_obs": 20, "groups": 1},
                   {"n_obs": 20, "groups": 4, "test_groups": 0},
                   {"n_obs": 20, "groups": 4, "test_groups": 4}):
        try:
            purged_cpcv_splits(**kwargs)
        except ValueError:
            pass
        else:
            raise AssertionError(kwargs)


def test_reality_check_detects_no_skill():
    rng = np.random.default_rng(11)
    noise = rng.normal(0.0, 0.01, size=(500, 8))
    p = reality_check_p(noise, n_bootstrap=300, block_size=10, seed=3)
    assert p > 0.10


def test_reality_check_detects_a_real_edge():
    rng = np.random.default_rng(12)
    noise = rng.normal(0.0, 0.01, size=(500, 8))
    noise[:, 0] += 0.0025
    p = reality_check_p(noise, n_bootstrap=300, block_size=10, seed=3)
    assert p < 0.05


def test_reality_check_handles_degenerate_input():
    assert reality_check_p(np.empty((0, 3))) == 1.0
    assert reality_check_p(np.array([0.1, 0.2])) == 1.0
    assert 0.0 <= reality_check_p(np.zeros((50, 2))) <= 1.0


def test_block_bootstrap_drawdown_is_deterministic_and_bounded():
    rng = np.random.default_rng(21)
    rets = rng.normal(0.0005, 0.01, 400)
    a = block_bootstrap_drawdown(rets, block_size=10, rounds=150, seed=5)
    b = block_bootstrap_drawdown(rets, block_size=10, rounds=150, seed=5)
    assert a == b
    assert a["valid"] is True
    assert 0.0 <= a["p50"] <= a["p95"] <= a["p99"] <= a["max"]
    assert block_bootstrap_drawdown([0.01, -0.01])["valid"] is False
