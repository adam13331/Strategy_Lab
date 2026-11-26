from __future__ import annotations

from sqx import engine


def test_execution_grid_follows_fill_quality():
    # 1 minute OHLC (the UI's only fill quality, and the spec default) fills on M1.
    assert engine.execution_timeframe("H4", "m1_ohlc") == "M1"
    assert engine.execution_timeframe("H4", "1min_ohlc") == "M1"
    assert engine.execution_timeframe("H4", None) == "M1"
    # The fast approximation simulates on the signal bars themselves.
    assert engine.execution_timeframe("H4", "base") == "H4"
    assert engine.execution_timeframe("h1", "signal") == "H1"