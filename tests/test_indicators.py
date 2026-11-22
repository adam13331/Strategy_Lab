from __future__ import annotations

import time

import numpy as np
import pandas as pd
import pytest

from sqx import indicators


def make_df(n: int = 400) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    steps = rng.normal(0, 0.15, n).cumsum()
    close = 150.0 + steps
    open_ = close + rng.normal(0, 0.05, n)
    high = np.maximum(open_, close) + rng.random(n) * 0.2
    low = np.minimum(open_, close) - rng.random(n) * 0.2
    vol = rng.integers(50, 500, n).astype(float)
    return pd.DataFrame({
        "open": open_, "high": high, "low": low, "close": close, "volume": vol,
    })


@pytest.mark.parametrize("ind", indicators.catalogue(), ids=lambda d: d["id"])
def test_every_indicator_computes(ind):
    df = make_df()
    params = {p["name"]: p["default"] for p in ind["params"]}
    out = indicators.compute(ind["id"], df, params)
    assert set(out) >= {o["key"] for o in ind["outputs"]}
    for key, arr in out.items():
        assert len(arr) == len(df), f"{ind['id']}.{key} length mismatch"
        assert np.isfinite(np.nan_to_num(arr)).all(), f"{ind['id']}.{key} has infinity"
        assert not np.isnan(arr).all(), f"{ind['id']}.{key} is all NaN"


def test_wpr_bounds():
    df = make_df()
    wpr = indicators.compute("SqWPR", df, {"period": 14})["value"]
    finite = wpr[np.isfinite(wpr)]
    assert finite.min() >= -100.0
    assert finite.max() <= 0.0


def test_keltner_band_order():
    df = make_df()
    out = indicators.compute("SqKeltnerChannel", df, {"period": 20, "atr_period": 10,
                                                     "multiplier": 2.0})
    lower, upper = out["lower"], out["upper"]
    ok = np.isfinite(lower) & np.isfinite(upper)
    assert np.all(lower[ok] <= upper[ok])


def test_unknown_indicator():
    with pytest.raises(KeyError):
        indicators.compute("nope", make_df(), {})


def test_catalogue_defaults_match_ranges():
    for ind in indicators.catalogue():
        for p in ind["params"]:
            if p["choices"]:
                assert p["default"] in p["choices"], (ind["id"], p["name"])
                continue
            if p.get("text"):
                continue
            assert p["min"] <= p["default"] <= p["max"], (ind["id"], p["name"])


def test_indicator_cost_ceiling():
    """A2: every indicator stays under a per-call ceiling on a realistic frame.

    The first call of each id is a warm-up (numba compiles on first use); the
    second is measured. A regression to a Python per-bar loop shows up here as
    hundreds of milliseconds.
    """
    df = make_df(4000)
    ceiling_ms = 250.0
    slow = []
    for ind in indicators.catalogue():
        params = {p["name"]: p["default"] for p in ind["params"]}
        indicators.compute(ind["id"], df, params)
        start = time.perf_counter()
        indicators.compute(ind["id"], df, params)
        elapsed = (time.perf_counter() - start) * 1000.0
        if elapsed > ceiling_ms:
            slow.append((ind["id"], round(elapsed, 1)))
    assert not slow, f"over {ceiling_ms:.0f} ms: {slow}"
