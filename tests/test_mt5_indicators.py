"""Checks for the StrategyQuant MT5 indicator ports.

These assert the behaviour that makes the ports match the MQL5 loops rather
than a generic pandas indicator: the progressive ATR seed, ADX's directional
saturation, Aroon's oldest-bar tie-breaking, Stochastic's 50 warm-up and the
iCustom wiring of an exported EA.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd
import pytest

from sqx import indicators
from sqx.mql5_ea import build_ea, build_portfolio_ea


def _frame(high, low, close, open_=None, volume=None) -> pd.DataFrame:
    high = np.asarray(high, dtype=float)
    low = np.asarray(low, dtype=float)
    close = np.asarray(close, dtype=float)
    return pd.DataFrame({
        "open": np.asarray(open_, dtype=float) if open_ is not None else close,
        "high": high,
        "low": low,
        "close": close,
        "volume": np.asarray(volume, dtype=float) if volume is not None else np.ones(len(close)),
    })


def _ramp(n: int = 240) -> pd.DataFrame:
    x = np.arange(n, dtype=float)
    close = 100.0 + x * 0.1
    return _frame(close + 0.05, close - 0.05, close)


def test_sq_atr_uses_the_progressive_mean_then_wilder():
    df = _frame([10, 11, 12, 13, 14, 15], [9, 10, 11, 12, 13, 14], [9.5, 10.5, 11.5, 12.5, 13.5, 14.5])
    out = indicators.compute("SqATR", df, {"period": 4})["atr"]
    expected = [1.0]
    for i in range(1, len(df)):
        tr = max(abs(df["low"][i] - df["close"][i - 1]),
                 df["high"][i] - df["low"][i],
                 abs(df["high"][i] - df["close"][i - 1]))
        denom = min(i + 1, 4)
        expected.append((((denom - 1) * expected[-1]) + tr) / denom)
    assert out == pytest.approx(expected)


def test_sq_adx_saturates_on_a_one_way_market():
    # Each bar closes at its high and the next bar opens at the previous close,
    # so TR equals +DM and the directional ratio is 100%.
    n = 240
    high = np.arange(n, dtype=float) * 0.2 + 100.0
    df = _frame(high, high - 0.2, high)
    out = indicators.compute("SqADX", df, {"period": 14})
    assert out["plus_di"][-1] == pytest.approx(100.0)
    assert out["minus_di"][-1] == pytest.approx(0.0)
    assert out["adx"][-1] > 95.0


def test_sq_aroon_keeps_the_oldest_bar_on_ties():
    df = _frame([10] * 12, [9] * 12, [9.5] * 12)
    out = indicators.compute("SqAroon", df, {"period": 5, "shift": 0})
    # all bars equal -> strict ">" keeps the first, oldest bar of the window
    assert out["aroon_up"][-1] == pytest.approx(100.0 - 4 * 100.0 / 5)
    assert out["aroon_down"][-1] == pytest.approx(100.0 - 4 * 100.0 / 5)


def test_sq_stochastic_is_flat_50_until_the_window_exists():
    df = _frame([10] * 12, [10] * 12, [10] * 12)
    out = indicators.compute("SqStochastic", df, {"k": 5, "d": 3, "slowing": 3})
    # the raw %K helper returns 50 until k+1 bars exist, then the SMA smooths it
    assert out["k"][:2] == pytest.approx([0.0, 0.0])
    assert out["k"][2:7] == pytest.approx([50.0] * 5)


def test_sq_stochastic_ramp_sits_at_90_percent():
    df = _ramp()
    out = indicators.compute("SqStochastic", df, {"k": 5, "d": 3, "slowing": 3})
    # close at the window high, low four bars back: 0.45 / 0.50
    assert out["k"][-1] == pytest.approx(90.0, abs=1e-6)
    assert 0.0 <= out["k"][-1] <= 100.0


def test_sq_psar_tracks_below_price_in_an_uptrend():
    df = _ramp(120)
    out = indicators.compute("SqParabolicSAR", df, {"step": 0.02, "maximum": 0.2})["sar"]
    finite = np.isfinite(out)
    assert finite.sum() > 100
    # Once the SAR has settled it must sit below the lows for a long uptrend.
    assert np.all(out[finite][-20:] < df["low"].to_numpy()[finite][-20:] + 1e-9)


def test_sq_supertrend_line_is_not_empty_and_flips_side():
    df = _ramp(200)
    out = indicators.compute("SqSuperTrend", df, {"st_mode": 1, "atr_period": 24, "atr_mult": 3.0})
    finite = np.isfinite(out["line"])
    assert finite.sum() > 150
    trend = out["line"][finite] <= df["close"].to_numpy()[finite]
    assert trend.all()


def _ea_spec() -> dict:
    cond = {
        "indicator": "SqStochastic",
        "output": "k",
        "operator": "gt",
        "params": {"k": 5, "d": 3, "slowing": 3, "ma_method": 0, "applied_price": 0},
        "operand": {"kind": "level", "value": 50},
    }
    return {
        "symbol": "TEST", "timeframe": "H1", "direction": "both",
        "entry": {"long": [cond], "short": []},
        "exit": {"conditions": [], "opposite_signal": "ignore",
                 "stop_loss": {"mode": "none"}, "take_profit": {"mode": "none"},
                 "trailing": {"mode": "none"}, "max_bars_in_trade": 0,
                 "cooldown_bars": 0, "close_at_session_end": False},
        "session": {}, "risk": {}, "meta": {},
    }


def test_ea_attaches_sqx_indicators_with_icustom():
    code = build_ea(_ea_spec(), "sid")
    assert "input int     InpEntry0_SqStochastic_k = 5;" in code
    assert "InpEntry0_SqStochastic_applied_price = 0;" in code
    assert ('"SqStochastic", InpEntry0_SqStochastic_k, '
            'InpEntry0_SqStochastic_d, InpEntry0_SqStochastic_slowing, '
            'InpEntry0_SqStochastic_ma_method, '
            'InpEntry0_SqStochastic_applied_price') in code
    assert "CopyBuffer(h_0, 0, 1, 3" in code


def _intraday(days: int = 4, per_day: int = 4) -> tuple[pd.DataFrame, np.ndarray]:
    times = pd.date_range("2024-01-01", periods=days * per_day, freq="6h")
    ts = times.to_numpy(dtype="datetime64[s]").astype("int64")
    close = 100.0 + np.arange(len(ts), dtype=float)
    frame = _frame(close + 1.0, close - 1.0, close, open_=close - 0.2,
                   volume=np.full(len(ts), 10.0))
    return frame, ts


def test_sq_pivots_use_the_previous_session():
    # 30-minute bars over two days: the literal MQL5 scan finds the 23:30
    # closing bar and the 00:00 opening bar of the previous session.
    times = pd.date_range("2024-01-01", periods=96, freq="30min")
    ts = times.to_numpy(dtype="datetime64[s]").astype("int64")
    close = 100.0 + np.arange(96, dtype=float)
    df = _frame(close + 1.0, close - 1.0, close, open_=close - 0.2,
                volume=np.full(96, 10.0))
    out = indicators.compute("SqPivots", df, {"start_hour": 0, "start_minute": 0}, ts=ts)
    day = df.iloc[0:48]
    p = (day["high"].max() + day["low"].min() + day["close"].iloc[-1]) / 3.0
    assert np.allclose(out["p"][48:96], p)
    assert np.allclose(out["r1"][48:96], 2 * p - day["low"].min())
    assert np.allclose(out["s1"][48:96], 2 * p - day["high"].max())
    assert np.allclose(out["p"][:47], 0.0)


def test_sq_fibo_retraces_the_previous_session():
    df, ts = _intraday()
    out = indicators.compute("SqFibo", df, {"fibo_range": 1, "fibo_level": 61.8}, ts=ts)
    day = df.iloc[0:4]
    upper, lower = day["high"].max(), day["low"].min()
    assert np.allclose(out["value"][4:8], upper - 0.618 * (upper - lower))


def test_sq_session_ohlc_reports_the_running_session_open():
    df, ts = _intraday()
    out = indicators.compute("SqSessionOHLC", df, {"price_type": 1}, ts=ts)
    assert np.allclose(out["value"][4:8], df["open"].iloc[4])


def test_sq_anchored_vwap_matches_the_session_accumulation():
    df, ts = _intraday()
    out = indicators.compute("SqAnchoredVWAP", df, {"session_type": 1}, ts=ts)
    day = df.iloc[0:4]
    typical = (day["high"] + day["low"] + day["close"]) / 3.0
    expected = float((typical * day["volume"]).sum() / day["volume"].sum())
    assert out["vwap"][3] == pytest.approx(expected)
    assert out["upper"][3] >= out["vwap"][3] >= out["lower"][3]


def test_sq_highest_and_lowest_in_range_hold_the_completed_window():
    df, ts = _intraday()
    # MT5's state machine skips the first bar and publishes a window on the
    # first bar at/after its end; with time_from == time_to (the defaults) the
    # window never accumulates and the buffer stays at 0.
    flat = indicators.compute("SqHighestInRange", df, {}, ts=ts)["value"]
    assert np.allclose(flat, 0.0)
    params = {"time_from": "00:00", "time_to": "12:00"}
    high = indicators.compute("SqHighestInRange", df, params, ts=ts)["value"]
    low = indicators.compute("SqLowestInRange", df, params, ts=ts)["value"]
    assert np.allclose(high[2:6], df["high"].iloc[1])
    assert np.allclose(high[6:10], df["high"].iloc[4:6].max())
    assert np.allclose(low[2:6], df["low"].iloc[1])
    assert np.allclose(low[6:10], df["low"].iloc[4:6].min())


def test_ea_passes_string_and_pivot_parameters_in_mql_order():
    spec = _ea_spec()
    spec["entry"]["long"][0].update({
        "indicator": "SqHighestInRange", "output": "value",
        "params": {"time_from": "00:00", "time_to": "00:00"},
    })
    code = build_ea(spec, "sid")
    assert 'input string  InpEntry0_SqHighestInRange_time_from = "00:00";' in code
    assert ('"SqHighestInRange", InpEntry0_SqHighestInRange_time_from, '
            'InpEntry0_SqHighestInRange_time_to') in code
    spec["entry"]["long"][0].update({
        "indicator": "SqPivots", "output": "p", "params": {},
    })
    code = build_ea(spec, "sid")
    assert "InpEntry0_SqPivots_start_hour = 8;" in code
    assert "InpEntry0_SqPivots_start_minute = 20;" in code
    assert ('"SqPivots", InpEntry0_SqPivots_start_hour, '
            'InpEntry0_SqPivots_start_minute, '
            'InpEntry0_SqPivots_days_to_plot, '
            'InpEntry0_SqPivots_support_color, '
            'InpEntry0_SqPivots_resistance_color, '
            'InpEntry0_SqPivots_pivot_color, '
            'InpEntry0_SqPivots_fontsize, '
            'InpEntry0_SqPivots_label_shift') in code


def test_sq_vortex_exports_the_vi_data_buffers_not_the_fill_buffers():
    spec = _ea_spec()
    spec["entry"]["long"][0].update({
        "indicator": "SqVortex", "output": "vi_plus", "params": {},
    })
    code = build_ea(spec, "sid")
    assert "InpEntry0_SqVortex_period = 32;" in code
    assert '"SqVortex", InpEntry0_SqVortex_period' in code
    assert "CopyBuffer(h_0, 2," in code
    spec["entry"]["long"][0]["output"] = "vi_minus"
    assert "CopyBuffer(h_0, 4," in build_ea(spec, "sid")


def test_indicator_scan_matches_file_names_case_insensitively(tmp_path):
    from sqx.mt5 import _scan_indicators

    folder = tmp_path / "MQL5" / "Indicators" / "SQX indicators"
    folder.mkdir(parents=True)
    (folder / "SqADX.mq5").write_text("// port")
    (folder / "ihigh.mq5").write_text("// generated")
    result = _scan_indicators(tmp_path / "MQL5")
    assert "SqADX" not in result["missing"]
    assert "iHigh" not in result["missing"]
    assert result["folder"] == "SQX indicators"


def test_portfolio_ea_keeps_each_strategy_isolated():
    """One EA with several strategies must not let them share positions."""
    spec = _ea_spec()
    code = build_portfolio_ea([spec, spec], ["sid_a", "sid_b"])

    # Every module gets its own position lookup and its own journal filter.
    assert code.count("SQX_PosTicket()") >= 2
    assert "POSITION_MAGIC) != s0_InpMagic" in code
    assert "POSITION_MAGIC) != s1_InpMagic" in code
    assert "DEAL_MAGIC) != s0_InpMagic" in code
    assert "DEAL_MAGIC) != s1_InpMagic" in code
    # Position handling may never fall back to "any position on this symbol".
    assert "PositionSelect(SYM())" not in code

    # The master drives every module exactly once.
    assert code.count("s0_OnTick();") == 1
    assert code.count("s1_OnTick();") == 1
    assert "s0_OnInit()" in code and "s1_OnInit()" in code
    assert "if(s0_OnInit() != INIT_SUCCEEDED) return INIT_FAILED;" in code
    assert "if(s1_OnInit() != INIT_SUCCEEDED) return INIT_FAILED;" in code

    # No *top-level* declaration (column 0) is duplicated across the modules;
    # locals inside the two copies of a function are allowed to repeat.
    decls = [line.strip() for line in code.splitlines()
             if line[:1] not in (" ", "\t")
             and re.match(r"^(input\s+)?(int|double|bool|string|ulong|datetime|CTrade)\s+\w+",
                          line.strip())]
    assert len(decls) == len(set(decls)), sorted(
        d for d in set(decls) if decls.count(d) > 1)
