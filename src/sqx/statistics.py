"""Institutional statistical controls for strategy search.

These tools answer two questions the search process must control:

1. **How should validation splits be built?**  ``purged_cpcv_splits`` returns
   combinatorial purged cross-validation (CPCV) train/test indices.  Every
   observation near a test block is removed from training (the purge gap), so
   overlapping labels and indicator warm-up do not leak information into the
   test score.

2. **Is the best result better than what data mining alone produces?**
   ``reality_check_p`` is White's Reality Check with a circular block
   bootstrap.  It tests the null hypothesis that no candidate beats the
   benchmark after accounting for the whole family of trials.  A low p-value
   means the best candidate is unlikely to be a product of chance.

Both functions are deterministic for a fixed seed and are independent of the
backtest engine so they can be unit-tested directly.
"""

from __future__ import annotations

import itertools
import math
from typing import Any

import numpy as np

__all__ = ["purged_cpcv_splits", "reality_check_p",
           "block_bootstrap_drawdown"]


def purged_cpcv_splits(
    n_obs: int,
    groups: int = 6,
    test_groups: int = 2,
    purge: int = 0,
) -> list[dict[str, Any]]:
    """Combinatorial purged cross-validation splits over ``n_obs`` rows.

    The series is cut into ``groups`` contiguous blocks.  Each split tests on
    ``test_groups`` blocks and trains on the remaining blocks.  ``purge``
    removes training rows within that many observations of any test block.

    Returns a list of ``{"train_idx", "test_idx", "test_groups"}`` in a stable
    order.  A split with no training or no test rows is skipped.
    """
    n = int(n_obs)
    g = int(groups)
    k = int(test_groups)
    p = max(0, int(purge))
    if n < 2:
        raise ValueError("n_obs must be at least 2")
    if g < 2:
        raise ValueError("groups must be at least 2")
    if k < 1 or k >= g:
        raise ValueError("test_groups must be between 1 and groups - 1")

    edges = np.linspace(0, n, g + 1, dtype=int)
    parts = [np.arange(edges[i], edges[i + 1], dtype=int) for i in range(g)]
    out: list[dict[str, Any]] = []
    for combo in itertools.combinations(range(g), k):
        keep = np.zeros(n, dtype=bool)
        for i in combo:
            keep[edges[i]:edges[i + 1]] = True
        test_idx = np.flatnonzero(keep)
        if len(test_idx) == 0:
            continue
        blocked = keep.copy()
        if p > 0:
            for i in combo:
                lo = max(0, int(edges[i]) - p)
                hi = min(n, int(edges[i + 1]) + p)
                blocked[lo:hi] = True
        train_idx = np.flatnonzero(~blocked)
        if len(train_idx) == 0:
            continue
        out.append({
            "train_idx": train_idx,
            "test_idx": test_idx,
            "test_groups": tuple(int(i) for i in combo),
        })
    return out


def _circular_block_indices(
    n: int, block: int, rng: np.random.Generator
) -> np.ndarray:
    """Row indices for one circular block-bootstrap sample of length ``n``."""
    block = max(1, min(int(block), int(n)))
    chunks: list[np.ndarray] = []
    total = 0
    while total < n:
        start = int(rng.integers(0, n))
        offsets = (start + np.arange(block)) % n
        chunks.append(offsets)
        total += block
    return np.concatenate(chunks)[:n]


def reality_check_p(
    returns: Any,
    benchmark: float = 0.0,
    n_bootstrap: int = 1000,
    block_size: int | None = None,
    seed: int = 2026,
) -> float:
    """White's Reality Check p-value for the best strategy in the family.

    ``returns`` is a ``T observations x N candidates`` matrix of per-period
    returns (or P&L).  The statistic is the best mean excess return over
    ``benchmark`` across all candidates.  The bootstrap resamples rows in
    moving blocks, which keeps serial dependence in the null distribution.

    A p-value below the chosen threshold (for example 0.05) rejects the null
    that no candidate has a positive edge.  Fewer than three observations or
    fewer than one candidate returns ``1.0``.
    """
    mat = np.asarray(returns, dtype=np.float64)
    if mat.ndim == 1:
        mat = mat.reshape(-1, 1)
    if mat.ndim != 2 or mat.shape[0] < 3 or mat.shape[1] < 1:
        return 1.0
    mat = np.nan_to_num(mat, nan=0.0, posinf=0.0, neginf=0.0)
    n_obs, n_cand = mat.shape
    excess = mat - float(benchmark)
    means = excess.mean(axis=0)
    observed = math.sqrt(n_obs) * float(np.max(means))
    centred = excess - means
    block = int(block_size) if block_size else max(
        1, int(round(n_obs ** (1.0 / 3.0))))
    rounds = max(1, int(n_bootstrap))
    rng = np.random.default_rng(int(seed))
    exceed = 0
    for _ in range(rounds):
        idx = _circular_block_indices(n_obs, block, rng)
        sample = centred[idx]
        stat = math.sqrt(n_obs) * float(np.max(sample.mean(axis=0)))
        if stat >= observed:
            exceed += 1
    return round((exceed + 1) / (rounds + 1), 6)


def alpha_beta(
    returns: Any,
    benchmark_returns: Any,
    rf_annual: float = 0.0,
) -> dict[str, Any]:
    """Annualised alpha, beta, tracking error and information ratio.

    Both inputs are per-period (usually daily) simple return series aligned on
    the same index.  ``rf_annual`` is the annual risk-free rate.
    """
    a = np.asarray(returns, dtype=np.float64)
    b = np.asarray(benchmark_returns, dtype=np.float64)
    n = min(a.size, b.size)
    base = {"valid": False, "observations": 0, "alpha": 0.0, "beta": 0.0,
            "tracking_error": 0.0, "information_ratio": 0.0,
            "correlation": 0.0}
    if n < 10:
        return base
    a = a[-n:]
    b = b[-n:]
    mask = np.isfinite(a) & np.isfinite(b)
    a = a[mask]
    b = b[mask]
    if a.size < 10:
        return base
    var_b = float(np.var(b, ddof=1))
    if var_b <= 1e-18:
        return {**base, "observations": int(a.size)}
    beta = float(np.cov(a, b, ddof=1)[0, 1] / var_b)
    rf = (1.0 + float(rf_annual)) ** (1.0 / 252.0) - 1.0
    alpha_daily = float(np.mean(a) - (rf + beta * (np.mean(b) - rf)))
    alpha_annual = alpha_daily * 252.0
    active = a - b
    te = float(np.std(active, ddof=1) * math.sqrt(252.0))
    mean_active = float(np.mean(active) * 252.0)
    corr = float(np.corrcoef(a, b)[0, 1]) if a.std() > 1e-18 else 0.0
    return {
        "valid": True,
        "observations": int(a.size),
        "alpha": round(alpha_annual * 100.0, 4),
        "beta": round(beta, 4),
        "tracking_error": round(te * 100.0, 4),
        "information_ratio": round(mean_active / te, 4) if te > 1e-12 else 0.0,
        "correlation": round(corr, 4),
    }


def block_bootstrap_drawdown(
    returns: Any,
    block_size: int = 10,
    rounds: int = 400,
    seed: int = 2026,
) -> dict[str, Any]:
    """Max drawdown percentiles from a circular block bootstrap of returns.

    Blocks preserve short-run dependence that a trade shuffle destroys.  The
    result reports drawdown as a percentage of peak equity (0-100).
    """
    arr = np.asarray(returns, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    n = int(arr.size)
    base = {"valid": False, "rounds": 0, "block_size": 0,
            "p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    if n < 5:
        return base
    block = max(2, min(int(block_size or 10), n))
    n_rounds = max(50, min(5000, int(rounds or 400)))
    rng = np.random.default_rng(int(seed or 2026))
    n_blocks = int(math.ceil(n / block))
    starts = rng.integers(0, n, size=(n_rounds, n_blocks))
    offsets = np.arange(block)
    idx = (starts[:, :, None] + offsets[None, None, :]) % n
    paths = arr[idx.reshape(n_rounds, -1)[:, :n]]
    curves = np.cumprod(1.0 + paths, axis=1)
    peaks = np.maximum.accumulate(curves, axis=1)
    safe = np.where(peaks > 0, peaks, 1.0)
    dd = np.where(peaks > 0, 1.0 - curves / safe, 0.0)
    max_dd = dd.max(axis=1) * 100.0
    return {
        "valid": True,
        "rounds": n_rounds,
        "block_size": block,
        "p50": round(float(np.percentile(max_dd, 50)), 4),
        "p95": round(float(np.percentile(max_dd, 95)), 4),
        "p99": round(float(np.percentile(max_dd, 99)), 4),
        "max": round(float(max_dd.max()), 4),
    }
