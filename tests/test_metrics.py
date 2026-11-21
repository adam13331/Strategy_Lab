"""Goldens for the SQX metric ports.

Expected values are worked out by hand from the Java snippets (see
``docs/sqx-parity/01-settings-schema.md`` for provenance), not by calling the
implementation twice.  The trade set is deliberately small enough to check on
paper:

    +100, -50, +200, -25, +50      (net 275, gross profit 350, gross loss 75)
    closes on 2024-01-01 .. 2024-01-05, data window 2024-01-01 .. 2024-03-01
    (60 days -> 0.1643 years, which is what CAGR and Calmar use)
"""

from __future__ import annotations

import numpy as np
import pytest

from sqx import metrics as m


def _ts(day: int) -> int:
    # 2024-01-01T12:00:00Z + (day-1) days
    return 1704106800 + (day - 1) * 86400


def _segment() -> m.Segment:
    pl = np.array([100.0, -50.0, 200.0, -25.0, 50.0])
    side = np.array(["long", "short", "long", "short", "long"], dtype=object)
    entry = np.array([_ts(d) - 3600 for d in range(1, 6)], dtype=np.int64)
    exit_ = np.array([_ts(d) for d in range(1, 6)], dtype=np.int64)
    return m.Segment(
        trades=m.TradeSet(pl=pl, side=side, entry_ts=entry, exit_ts=exit_),
        initial_capital=10000.0,
        data_start_ts=1704067200,   # 2024-01-01T00:00Z
        data_end_ts=1709251200,     # 2024-03-01T00:00Z (60 days)
    )


def test_trade_and_profit_stats():
    s = m.compute(_segment())
    assert s["NumberOfTrades"] == 5
    assert s["NumberOfProfits"] == 3
    assert s["NumberOfLosses"] == 2
    assert s["NetProfit"] == 275.0
    assert s["GrossProfit"] == 350.0
    # SQX sums Math.abs of losers: GrossLoss and AvgLoss are positive.
    assert s["GrossLoss"] == 75.0
    assert s["AvgTrade"] == 55.0
    assert s["AvgWin"] == pytest.approx(116.67, abs=1e-9)
    assert s["AvgLoss"] == 37.5
    assert s["WinningPct"] == 60.0
    assert s["Expectancy"] == 55.0


def test_profit_factor_caps_and_rounds():
    s = m.compute(_segment())
    # 350 / 75 = 4.666.. -> 4.67
    assert s["ProfitFactor"] == pytest.approx(4.67, abs=1e-9)

    no_losses = m.Segment(
        trades=m.TradeSet(pl=np.array([10.0, 20.0]),
                          side=np.array(["long", "long"], dtype=object),
                          entry_ts=np.array([_ts(1), _ts(2)]),
                          exit_ts=np.array([_ts(1), _ts(2)])),
        initial_capital=1000.0)
    assert m.compute(no_losses)["ProfitFactor"] == 5.0

    flat = m.Segment(trades=m.TradeSet(pl=np.array([0.0, 0.0])))
    assert m.compute(flat)["ProfitFactor"] == 0.0


def test_standard_dev_is_population_around_rounded_mean():
    # (45^2 + 105^2 + 145^2 + 80^2 + 5^2) / 5 = 8100 -> 90
    assert m.compute(_segment())["StandardDev"] == 90.0


def test_r_expectancy_is_van_tharp():
    # 275 / (5 * 37.5) = 1.466666.. -> 1.4667
    assert m.compute(_segment())["RExpectancy"] == pytest.approx(1.4667, abs=1e-9)


def test_sqn_matches_hand_computation():
    # r multiples: 2.666667, -1.333333, 5.333333, -0.666667, 1.333333
    # mean 1.466667, population sd 2.4 -> 1.466667 / 2.4 * sqrt(5) = 1.3663
    assert m.compute(_segment())["SQN"] == pytest.approx(1.37, abs=1e-9)


def test_sqn_uses_expectancy_over_stdev_above_100_trades():
    rng = np.random.default_rng(7)
    pl = rng.normal(10.0, 100.0, size=150)
    seg = m.Segment(trades=m.TradeSet(pl=pl, entry_ts=np.arange(150),
                                      exit_ts=np.arange(150)),
                    initial_capital=10000.0)
    s = m.compute(seg)
    expected = m.safe_div(s["Expectancy"], s["StandardDev"]) * 10.0
    assert s["SQN"] == pytest.approx(m.round2(expected), abs=1e-9)


def test_drawdown_path_return_dd_and_ulcer():
    s = m.compute(_segment())
    # equity path 10100, 10050, 10250, 10225, 10275 -> worst DD 50 at 10100
    assert s["Drawdown"] == 50.0
    assert s["DrawdownPct"] == pytest.approx(0.5, abs=1e-9)      # 50/10100*100
    assert s["ReturnDDRatio"] == pytest.approx(5.5, abs=1e-9)    # 275/50
    # PctDD at each close: 0, 0.49505, 0, 0.24390, 0 -> sqrt(sum sq)/5 = 0.11
    assert s["UlcerIndex"] == pytest.approx(0.11, abs=1e-9)
    # AvgDrawdown is the mean per-trade drawdown: (0+50+0+25+0)/5 = 15
    assert s["AvgDrawdown"] == 15.0
    assert s["AvgPctDrawdown"] == pytest.approx(0.15, abs=1e-9)


def test_recovery_and_calmar_use_rounded_dependencies():
    s = m.compute(_segment())
    # NetProfitInPct 2.75 / DrawdownPct 0.5
    assert s["RecoveryFactor"] == pytest.approx(5.5, abs=1e-9)
    # 60 days = 0.16427 years: (10275/10000)^(1/0.16427)-1 = 17.96%
    assert s["CAGR"] == pytest.approx(17.96, abs=0.01)
    # rounded CAGR / rounded DrawdownPct = 17.96 / 0.5
    assert s["CalmarRatio"] == pytest.approx(35.92, abs=1e-9)


def test_stability_is_squared_correlation_with_the_trend_line():
    s = m.compute(_segment())
    # DailyEquityComputer appends two trailing days: 100,50,250,225,275,275,275.
    # The trend line is drawn to x2 = length, so it ends at 250, not 275:
    # corr = 0.8276 -> r^2 = 0.685 -> 0.68
    assert s["Stability"] == pytest.approx(0.68, abs=1e-9)


def test_stability_is_negative_for_a_losing_system():
    seg = m.Segment(
        trades=m.TradeSet(pl=np.array([-10.0, -20.0, -30.0]),
                          entry_ts=np.array([_ts(1), _ts(2), _ts(3)]),
                          exit_ts=np.array([_ts(1), _ts(2), _ts(3)])),
        initial_capital=1000.0)
    assert m.compute(seg)["Stability"] <= 0


def test_stagnation_counts_days_without_a_new_high():
    # high at day 1, new high only at day 31 -> 30 days of stagnation
    pl = np.array([10.0, -5.0, -5.0, 20.0])
    entry = np.array([_ts(1), _ts(11), _ts(21), _ts(31)], dtype=np.int64)
    exit_ = entry + 3600
    seg = m.Segment(trades=m.TradeSet(pl=pl, entry_ts=entry, exit_ts=exit_),
                    initial_capital=1000.0)
    s = m.compute(seg)
    assert s["Stagnation"] == 30
    assert s["StagnationPct"] == pytest.approx(round(30 / 30 * 100, 2), abs=1e-9)


def test_exposure_and_ambiguous_trades():
    pl = np.array([10.0, -5.0])
    entry = np.array([1704067200 + 3600, 1704067200 + 5 * 3600], dtype=np.int64)
    exit_ = entry + 3600
    seg = m.Segment(
        trades=m.TradeSet(pl=pl, entry_ts=entry, exit_ts=exit_,
                          bars=np.array([0, 4])),
        initial_capital=1000.0,
        data_start_ts=1704067200,
        data_end_ts=1704067200 + 100 * 3600,
    )
    s = m.compute(seg)
    # two separate held hours out of 100
    assert s["Exposure"] == pytest.approx(2.0, abs=1e-9)
    assert s["AmbiguousTrades"] == 1
    assert s["AvgBarsInTrade"] == 2.0


def test_symmetry_follows_sqx_including_the_equal_one_percent_case():
    same = m.Segment(
        trades=m.TradeSet(pl=np.array([10.0, 10.0]),
                          side=np.array(["long", "short"], dtype=object),
                          entry_ts=np.array([_ts(1), _ts(1)]),
                          exit_ts=np.array([_ts(1), _ts(1)])),
        initial_capital=1000.0)
    s = m.compute(same)
    # SQX returns 1 (not 100) when the two sides are exactly equal.
    assert s["Symmetry"] == 1.0
    assert s["TradesSymmetry"] == 100.0

    mixed = m.Segment(
        trades=m.TradeSet(pl=np.array([30.0, -10.0]),
                          side=np.array(["long", "short"], dtype=object),
                          entry_ts=np.array([_ts(1), _ts(1)]),
                          exit_ts=np.array([_ts(1), _ts(1)])),
        initial_capital=1000.0)
    assert m.compute(mixed)["Symmetry"] == 0.0


def test_empty_segment_is_all_zero_not_an_error():
    s = m.compute(m.Segment(trades=m.TradeSet(pl=np.array([]))))
    assert s["NumberOfTrades"] == 0
    assert s["ProfitFactor"] == 0
    assert s["Stability"] == 0
    assert s["SQN"] == 0
    assert s["Exposure"] == 0


def test_legacy_aliases_keep_the_engine_key_names():
    s = m.compute(_segment())
    aliases = m.legacy(s, sharpe=0.42)
    assert set(aliases) == {"trades", "net_return", "max_dd", "return_dd",
                            "stagnation_days", "profit_factor", "win_rate",
                            "avg_trade", "sharpe"}
    assert aliases["trades"] == 5
    assert aliases["profit_factor"] == s["ProfitFactor"]
    assert aliases["sharpe"] == 0.42


def test_rounding_is_half_up_like_sqx():
    assert m.round2(2.345) == 2.35
    assert m.round2(1.005) == 1.01
    assert m.round2(-2.345) == -2.35
    assert m.round4(1.00005) == 1.0001


def test_avg_trade_keeps_four_decimals():
    seg = m.Segment(
        trades=m.TradeSet(pl=np.array([1.0, 1.0, 1.0]),
                          entry_ts=np.array([_ts(1)] * 3),
                          exit_ts=np.array([_ts(1)] * 3)),
        initial_capital=1000.0)
    # 3 / 3 = 1, but a repeating value keeps its 4th decimal
    assert m.compute(seg)["AvgTrade"] == 1.0
    seg2 = m.Segment(trades=m.TradeSet(pl=np.array([1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 2.0]),
                                       entry_ts=np.array([_ts(1)] * 7),
                                       exit_ts=np.array([_ts(1)] * 7)),
                     initial_capital=1000.0)
    assert m.compute(seg2)["AvgTrade"] == pytest.approx(1.1429, abs=1e-9)


def test_catalogue_exposes_the_sqx_column_metadata():
    by_id = {row["id"]: row for row in m.catalogue()}
    assert by_id["ProfitFactor"]["goal"] == "max"
    assert by_id["Stagnation"]["goal"] == "min"
    assert by_id["NumberOfTrades"]["format"] == "int"
    assert "SQN" in by_id["SQNScore"]["depends"]
    assert by_id["Stability"]["source"].endswith("Stability.java")
    assert set(m.available()) >= {"ProfitFactor", "SQN", "Stability", "Exposure"}


def test_metric_without_per_trade_data_is_not_invented():
    # No bars -> AmbiguousTrades is 0, not a guess; MAE-based metrics are
    # excluded from the registry entirely.
    s = m.compute(_segment())
    assert s["AmbiguousTrades"] == 0
    assert "BiggestMAE" not in s
    assert "BiggestMAE" in m.UNSUPPORTED
