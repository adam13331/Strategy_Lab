from __future__ import annotations

import pandas as pd
import pytest

from sqx.data import ticks_to_m1


def test_ticks_to_m1_builds_mid_ohlc_volume_and_spread():
    ticks = pd.DataFrame({
        "ts": pd.to_datetime([
            "2024-01-02 00:00:01", "2024-01-02 00:00:20",
            "2024-01-02 00:00:59", "2024-01-02 00:01:10",
        ]),
        "bid": [1.1000, 1.1005, 1.0995, 1.1010],
        "ask": [1.1002, 1.1009, 1.0997, 1.1014],
    })
    out = ticks_to_m1(ticks)
    assert len(out) == 2
    first = out.iloc[0]
    # Mid prices for the first minute: 1.1001, 1.1007, 1.0996
    assert first["open"] == pytest.approx(1.1001)
    assert first["high"] == pytest.approx(1.1007)
    assert first["low"] == pytest.approx(1.0996)
    assert first["close"] == pytest.approx(1.0996)
    assert first["volume"] == 3
    assert first["spread"] == pytest.approx(
        (0.0002 + 0.0004 + 0.0002) / 3)
    second = out.iloc[1]
    assert second["open"] == pytest.approx(1.1012)
    assert second["volume"] == 1


def test_ticks_to_m1_rejects_bad_input_and_skips_invalid_ticks():
    with pytest.raises(ValueError):
        ticks_to_m1(pd.DataFrame({"ts": ["2024-01-02"], "price": [1.1]}))
    ticks = pd.DataFrame({
        "timestamp": ["2024-01-02 00:00:01", "2024-01-02 00:00:02"],
        "bid": [1.1000, 1.1000],
        "ask": [1.1002, 1.0990],   # second tick is crossed
    })
    out = ticks_to_m1(ticks)
    assert len(out) == 1
    assert out.iloc[0]["volume"] == 1
