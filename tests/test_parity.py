from __future__ import annotations

import pandas as pd

from sqx.mql5_ea import build_ea
from sqx.parity import (
    compare_trades,
    equity_metrics,
    format_report,
    load_python_trades,
    load_trade_journal,
    window_trade_count,
)


def _python_frame() -> pd.DataFrame:
    return pd.DataFrame({
        "entry_ts": ["2020-01-06 10:00:00", "2020-01-07 11:00:00"],
        "exit_ts": ["2020-01-06 12:00:00", "2020-01-07 13:00:00"],
        "side": ["long", "short"],
        "entry": [1.1000, 1.1100],
        "exit": [1.1050, 1.1050],
        "pnl": [5.0, 5.0],
        "reason": [2, 1],
    })


def _journal(path, rows) -> None:
    header = ("position_id;entry_epoch;exit_epoch;side;entry_price;exit_price;"
              "lots;reason;symbol;magic\n")
    path.write_text(header + "".join(rows))


def test_load_python_trades_normalizes_timestamps():
    df = load_python_trades(_python_frame())
    assert df["entry_ts"].tolist() == [1578304800, 1578394800]
    assert df["side"].tolist() == ["long", "short"]
    assert df["reason"].tolist() == [2, 1]


def test_compare_exact_match_passes(tmp_path):
    journal = tmp_path / "j.csv"
    _journal(journal, [
        "1;1578304800;1578312000;long;1.1000;1.1050;0.1;-1;X;1\n",
        "2;1578394800;1578402000;short;1.1100;1.1050;0.1;-1;X;1\n",
    ])
    py = load_python_trades(_python_frame())
    mt5 = load_trade_journal(journal)
    result = compare_trades(py, mt5, pip_size=0.0001)
    assert result["passed"]
    assert result["counts"]["matched"] == 2
    assert "PASS" in format_report(result)


def test_compare_reports_missing_extra_and_drift(tmp_path):
    journal = tmp_path / "j.csv"
    _journal(journal, [
        # first trade shifted by 60 seconds and 3 pips on entry
        "1;1578304860;1578312000;long;1.1003;1.1050;0.1;-1;X;1\n",
        # extra trade that Python does not have
        "2;1578350000;1578353600;long;1.1000;1.1010;0.1;-1;X;1\n",
    ])
    py = load_python_trades(_python_frame())
    mt5 = load_trade_journal(journal)
    result = compare_trades(py, mt5, pip_size=0.0001, time_tolerance_sec=0,
                            price_tolerance_pips=2.0)
    assert not result["passed"]
    assert result["counts"]["missing_in_mt5"] == 1
    assert result["counts"]["extra_in_mt5"] == 1
    assert result["counts"]["outside_tolerance"] == 1
    assert result["deltas"]["entry_price_pips"]["max_abs"] == 3.0
    assert result["mismatches"]


def test_compare_within_tolerance_passes(tmp_path):
    journal = tmp_path / "j.csv"
    _journal(journal, [
        "1;1578304800;1578312000;long;1.1001;1.1051;0.1;-1;X;1\n",
        "2;1578394800;1578402000;short;1.1100;1.1050;0.1;-1;X;1\n",
    ])
    py = load_python_trades(_python_frame())
    mt5 = load_trade_journal(journal)
    result = compare_trades(py, mt5, pip_size=0.0001,
                            price_tolerance_pips=2.0)
    assert result["passed"]


def test_side_flip_is_not_a_match(tmp_path):
    journal = tmp_path / "j.csv"
    _journal(journal, [
        "1;1578304800;1578312000;short;1.1000;1.1050;0.1;-1;X;1\n",
        "2;1578394800;1578402000;short;1.1100;1.1050;0.1;-1;X;1\n",
    ])
    py = load_python_trades(_python_frame())
    mt5 = load_trade_journal(journal)
    result = compare_trades(py, mt5, pip_size=0.0001)
    assert not result["passed"]
    assert result["counts"]["side_flips"] == 1


def test_ea_contains_trade_journal():
    spec = {
        "symbol": "TEST", "timeframe": "H1", "direction": "both",
        "entry": {"long": [], "short": []},
        "exit": {"conditions": [], "opposite_signal": "ignore",
                 "stop_loss": {"mode": "none"}, "take_profit": {"mode": "none"},
                 "trailing": {"mode": "none"}, "max_bars_in_trade": 0,
                 "cooldown_bars": 0, "close_at_session_end": False},
        "session": {}, "risk": {}, "meta": {},
    }
    code = build_ea(spec, "sid")
    assert "InpJournal" in code
    assert "SQX_WriteJournalFromHistory" in code
    assert "double OnTester()" in code
    assert "DEAL_ENTRY_IN" in code


def test_ea_reads_shifted_conditions_further_back():
    cond = {"indicator": "SqATR", "output": "atr", "operator": "gt",
            "params": {"period": 14}, "shift": 2,
            "operand": {"kind": "level", "value": 0.001}}
    spec = {
        "symbol": "TEST", "timeframe": "H1", "direction": "long",
        "entry": {"long": [cond], "short": []},
        "exit": {"conditions_long": [], "conditions_short": [],
                 "opposite_signal": "ignore",
                 "stop_loss": {"mode": "none"}, "take_profit": {"mode": "none"},
                 "trailing": {"mode": "none"}, "max_bars_in_trade": 0,
                 "cooldown_bars": 0, "close_at_session_end": False},
        "session": {}, "risk": {}, "meta": {},
    }
    code = build_ea(spec, "sid")
    # Read two bars further back, and copy enough history for it.  The copy
    # starts at buffer shift 1 (last closed bar), so shift 3 sits at index 2.
    assert "buf_0_0[2] > 0.001" in code
    assert "CopyBuffer(h_0, 0, 1, 5, buf_0_0)" in code
    assert "double buf_0_0[5];" in code


def test_ea_exports_v2_series_and_time_rules():
    ref_rule = {"schema": 2,
                "lhs": {"block": "SqATR", "output": "atr",
                        "params": {"period": 5}},
                "op": "cross_above",
                "rhs": {"kind": "ref", "block": "SqATR", "output": "atr",
                        "params": {"period": 14}}}
    series_rule = {"indicator": "SqATR", "output": "atr", "operator": "gt",
                   "params": {"period": 14},
                   "operand": {"kind": "series", "series": "high"}}
    time_rule = {"lhs": {"block": "BarHourIs", "value": 9},
                 "op": "is_true", "rhs": {"kind": "none"}}
    spec = {
        "symbol": "TEST", "timeframe": "H1", "direction": "both",
        "entry": {"long": [ref_rule], "short": [series_rule]},
        "exit": {"conditions_long": [time_rule], "conditions_short": [],
                 "opposite_signal": "ignore",
                 "stop_loss": {"mode": "none"}, "take_profit": {"mode": "none"},
                 "trailing": {"mode": "none"}, "max_bars_in_trade": 0,
                 "cooldown_bars": 0, "close_at_session_end": False},
        "session": {}, "risk": {}, "meta": {},
    }
    code = build_ea(spec, "sid")
    # Both refs of the v2 rule get their own handle and buffer.  With three
    # copied bars starting at shift 1, the last closed bar is index 2 and the
    # bar before it (for cross_above) is index 1.
    assert "buf_0_0[2] > buf_1_0[2]" in code
    assert "buf_0_0[1] <= buf_1_0[1]" in code
    # A series operand reads the bar series instead of close.
    assert "iHigh(SYM(), InpTimeframe, 1)" in code
    # Time blocks get a calendar helper with a Monday-based weekday.
    assert ("SQX_Hour((datetime)(iTime(SYM(), InpTimeframe, 1) "
            "- InpServerOffsetHours * 3600)) == 9") in code
    assert "(d.day_of_week + 6) % 7" in code


def test_equity_metrics_window():
    import pandas as pd
    eq = pd.DataFrame({
        "ts": pd.date_range("2020-01-01", periods=5, freq="D"),
        "equity": [100.0, 102.0, 101.0, 103.0, 105.0],
    })
    m = equity_metrics(eq)
    assert m["days"] == 5
    assert m["net_return"] == 5.0
    assert m["max_dd"] > 0
    # window filter
    m2 = equity_metrics(eq, from_ts=int(pd.Timestamp("2020-01-03", tz="UTC").timestamp()),
                        to_ts=int(pd.Timestamp("2020-01-05", tz="UTC").timestamp()))
    assert m2["days"] == 3


def test_window_trade_count():
    import pandas as pd
    tr = pd.DataFrame({
        "entry_ts": ["2020-01-02 10:00:00", "2020-01-04 10:00:00"],
        "exit_ts": ["2020-01-02 11:00:00", "2020-01-04 11:00:00"],
        "side": ["long", "short"],
        "entry": [1.0, 1.0],
        "exit": [1.01, 0.99],
    })
    n = window_trade_count(tr, from_ts=int(pd.Timestamp("2020-01-03", tz="UTC").timestamp()))
    assert n == 1
