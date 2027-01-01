"""Parity backtester: sizing maths, alignment helpers and the EA contract.

No MT5 launch and no engine data: everything here is pure, so the tests run
anywhere the rest of the suite does.
"""

from __future__ import annotations

import pandas as pd
import pytest

from sqx import mt5_backtest as bt
from sqx.mql5_ea import build_ea, build_portfolio_ea
from sqx.mt5 import sizing


# ------------------------------------------------------------------ sizing
def test_lots_for_fixed_percent_and_per_10k():
    assert sizing.lots_for("fixed_lot", balance=10_000, fixed_lot=0.25) == 0.25

    # 1% of 10 000 = 100 USD risk over a 50-pip stop, 10 USD per pip per lot
    assert sizing.lots_for("risk_percent", balance=10_000, risk_percent=1.0,
                           sl_pips=50, pip_value=10.0) == pytest.approx(0.2)

    # 0.5 lots per 10 000 on a 20 000 balance
    assert sizing.lots_for("lot_per_10k", balance=20_000,
                           lot_per_10k=0.5) == pytest.approx(1.0)


def test_risk_percent_without_stop_falls_back_to_per_10k():
    lots = sizing.lots_for("risk_percent", balance=10_000, risk_percent=1.0,
                           sl_pips=0.0, pip_value=10.0, lot_per_10k=0.3)
    assert lots == pytest.approx(0.3)


def test_lots_round_to_volume_step_and_clamp():
    assert sizing.round_lots(0.019, step=0.01) == pytest.approx(0.01)
    assert sizing.round_lots(0.0, step=0.01, min_lot=0.01) == 0.0
    assert sizing.round_lots(0.004, step=0.01, min_lot=0.01) == pytest.approx(0.01)
    assert sizing.round_lots(500.0, step=0.01, max_lot=100.0) == pytest.approx(100.0)


def test_modes_for_spec_hides_risk_without_stop():
    no_sl = {"exit": {"stop_loss": {"mode": "none"}}}
    with_sl = {"exit": {"stop_loss": {"mode": "stop_loss", "type": "fixed",
                                      "pips": 40}}}
    assert "risk_percent" not in sizing.modes_for_spec(no_sl)
    assert "risk_percent" in sizing.modes_for_spec(with_sl)


# ------------------------------------------------------------------ replay
def _trades() -> pd.DataFrame:
    return pd.DataFrame([
        {"entry_ts": 1_600_000_000, "exit_ts": 1_600_003_600, "side": "long",
         "entry": 1.1, "exit": 1.101, "lots": 1.0, "profit": 100.0},
        {"entry_ts": 1_600_086_400, "exit_ts": 1_600_090_000, "side": "short",
         "entry": 1.1, "exit": 1.1005, "lots": 1.0, "profit": -50.0},
    ])


def test_replay_scales_and_compounds():
    out = sizing.replay(_trades(), deposit=1000.0, mode="lot_per_10k",
                        lot_per_10k=1.0, instrument={"pip_size": 0.0001,
                                                     "contract_size": 100_000})
    profits = [t["profit"] for t in out["trades"]]
    assert profits[0] == pytest.approx(10.0)
    # balance is 1010, so the second trade is sized off it (still 0.1 after
    # rounding) and loses a tenth of the unit-lot loss
    assert profits[1] == pytest.approx(-5.0)
    assert out["metrics"]["final_balance"] == pytest.approx(1005.0)
    assert len(out["equity"]) == 2


def test_replay_without_trades_is_empty_not_an_error():
    out = sizing.replay(pd.DataFrame(), deposit=500.0)
    assert out["trades"] == []
    assert out["metrics"]["trades"] == 0
    assert out["metrics"]["final_balance"] == 500.0


# --------------------------------------------------------------- alignment
def test_metric_similarity_is_symmetric_and_bounded():
    assert bt._metric_similarity(10, 10) == 100.0
    assert bt._metric_similarity(10, 5) == 50.0
    assert bt._metric_similarity(5, 10) == 50.0
    assert bt._metric_similarity(0, 3) == 0.0
    assert bt._metric_similarity(None, 3) is None


def test_equity_curves_align_identical_lists():
    # Three separate days: a two-point curve has no meaningful correlation.
    trades = pd.concat([
        _trades(),
        pd.DataFrame([{"entry_ts": 1_600_172_800, "exit_ts": 1_600_176_400,
                       "side": "long", "entry": 1.1, "exit": 1.102,
                       "lots": 1.0, "profit": 20.0}]),
    ], ignore_index=True)
    rows, corr = bt._equity_curves(trades, trades.copy(), 1000.0)
    assert corr == pytest.approx(100.0)
    assert rows[0]["py"] == rows[0]["mt5"]
    assert rows[-1]["py"] == pytest.approx(1070.0)


def test_verdict_needs_match_rate_structure_and_correlation():
    parity = {"counts": {"python": 10, "mt5": 10, "matched": 10,
                         "missing_in_mt5": 0, "extra_in_mt5": 0, "side_flips": 0}}
    summary = {"equity_correlation": 99.0,
               "metrics": {"trades": {"similarity": 100.0}}}
    verdict, score = bt._verdict(parity, summary, 0.95)
    assert verdict == "pass" and score > 0

    parity["counts"]["matched"] = 5
    verdict, _ = bt._verdict(parity, summary, 0.95)
    assert verdict == "fail"

    parity["counts"]["matched"] = 10
    summary["equity_correlation"] = 20.0
    verdict, _ = bt._verdict(parity, summary, 0.95)
    assert verdict == "fail"


# ------------------------------------------------------------------- the EA
def _spec() -> dict:
    return {
        "symbol": "USDJPY", "timeframe": "H1", "direction": "both",
        "entry": {"long": [], "short": []},
        "execution": {"orders": [{"type": "market"}]},
        "exit": {"conditions": [], "stop_loss": {"mode": "stop_loss",
                                                 "type": "fixed", "pips": 40},
                 "take_profit": {"mode": "none"},
                 "trailing": {"mode": "none"}, "max_bars_in_trade": 0,
                 "cooldown_bars": 0, "opposite_signal": "ignore"},
        "session": {}, "risk": {"sizing": "risk_percent", "risk_percent": 1.0,
                                "fixed_lot": 0.1, "lot_per_10k": 0.2},
    }


def test_ea_carries_sizing_inputs_and_reasons():
    code = build_ea(_spec(), "parity_1")
    assert "input ENUM_SQX_SIZING InpSizing = SQX_RISK_PERCENT;" in code
    assert "InpLotsPer10K" in code and "InpServerOffsetHours" in code
    assert "double SQX_Lots(double slDist)" in code
    assert "SQX_Close(posTicket, 4)" in code          # exit signal
    assert "IntegerToString(rsn)" in code             # journal reason, not -1
    assert "trade.Buy(SQX_Lots(riskDist)" in code
    assert "InpRiskAtrMult * atr_risk" in code        # risk % works without SL too
    # Instrument costs and sizes come from the custom symbol, not inputs.
    for name in ("InpPipSize", "InpContractSize", "InpDigits",
                 "InpSpreadPips", "InpSlippagePips", "InpCommissionPerLot"):
        assert f"input " not in "\n".join(
            line for line in code.splitlines() if name in line)
    assert "SQX_PipSize()" in code and "SYMBOL_TRADE_CONTRACT_SIZE" in code
    for group in ("General", "Entry", "Exit", "Management",
                  "Position sizing (risk management)"):
        assert f'input group "{group}"' in code


def test_portfolio_ea_namespaces_the_new_helpers():
    code = build_portfolio_ea([_spec(), _spec()], ["a", "b"])
    assert "s0_SQX_Lots" in code and "s1_SQX_ExitReason" in code
    assert "s0_OnTick" in code and "s1_OnTick" in code
    assert "s0_InpRiskAtrPeriod" in code and "s1_InpSizing" in code
    # One shared header: duplicate enums/properties make MetaEditor fail.
    assert code.count("enum ENUM_SQX_SIZING") == 1
    assert code.count("#property version") == 1
    assert code.count("#include <Trade\\Trade.mqh>") == 1
    assert 'input group "Strategy 1 [a] - Entry"' in code
    assert 'input group "Strategy 2 [b] - Entry"' in code


# ------------------------------------------------------- tester symbol mapping
def test_tester_symbol_maps_to_the_lab_base_symbol(tmp_path):
    (tmp_path / "XAUUSD").mkdir()
    (tmp_path / "XAUUSD" / "m30.parquet").write_bytes(b"")
    assert bt.resolve_data_symbol("XAUUSD.TICK", "M30", tmp_path) == "XAUUSD"
    assert bt.resolve_data_symbol("xauusd.tick", "m30", tmp_path) == "XAUUSD"
    # An exact match wins when the lab really stores the suffixed name.
    (tmp_path / "XAUUSD.TICK").mkdir()
    (tmp_path / "XAUUSD.TICK" / "m30.parquet").write_bytes(b"")
    assert bt.resolve_data_symbol("XAUUSD.TICK", "M30", tmp_path) == "XAUUSD.TICK"


def test_missing_timeframe_names_what_the_lab_has(tmp_path):
    (tmp_path / "XAUUSD").mkdir()
    (tmp_path / "XAUUSD" / "m1.parquet").write_bytes(b"")
    with pytest.raises(FileNotFoundError, match="XAUUSD has M1"):
        bt.resolve_data_symbol("XAUUSD.TICK", "M30", tmp_path)


# ------------------------------------------------------------------- journals
def test_journal_is_found_in_the_shared_wine_common_folder(tmp_path):
    from sqx.mt5.compile import find_journal, journal_name
    mql5 = tmp_path / "drive_c" / "Program Files" / "MetaTrader 5" / "MQL5"
    mql5.mkdir(parents=True)
    common = (tmp_path / "drive_c" / "users" / "andris" / "AppData" / "Roaming"
              / "MetaQuotes" / "Terminal" / "Common" / "Files")
    common.mkdir(parents=True)
    name = journal_name("XAUUSD_M30_1")
    (common / name).write_text("position_id;entry_epoch\n")
    found = find_journal(mql5, "XAUUSD_M30_1")
    assert found is not None and found.name == name
    assert found.parent == common


# ------------------------------------------------------ multi-symbol portfolios
def test_portfolio_ea_uses_each_strategy_symbol():
    a = {**_spec(), "symbol": "EURUSD"}
    b = {**_spec(), "symbol": "XAUUSD"}
    code = build_portfolio_ea([a, b], ["a", "b"],
                              weights={"a": 0.5, "b": 0.5})
    assert 's0_InpSymbol    = "EURUSD"' in code
    assert 's1_InpSymbol    = "XAUUSD"' in code
    assert "SymbolSelect(s0_SYM(), true)" in code
    assert "SymbolSelect(s1_SYM(), true)" in code
    # Single-strategy export still defaults to the chart symbol.
    single = build_ea(a, "a")
    assert 'InpSymbol    = ""' in single


def test_portfolio_symbol_plan_maps_each_symbol():
    tester, data, chart = bt._portfolio_symbol_plan(
        ["EURUSD", "XAUUSD"],
        {"symbol_map": {"XAUUSD": "XAUUSD.TICK"},
         "data_symbol_map": {"EURUSD": "EURUSD.LAB"},
         "symbol": ""})
    assert tester == ["EURUSD", "XAUUSD.TICK"]
    assert data == ["EURUSD.LAB", "XAUUSD"]
    assert chart == "EURUSD"

    tester, data, chart = bt._portfolio_symbol_plan(
        ["EURUSD"], {"symbol": "EURUSD.TICK", "data_symbol": "EURUSD"})
    assert tester == ["EURUSD.TICK"]
    assert data == ["EURUSD"]
    assert chart == "EURUSD.TICK"


def test_load_trade_journal_keeps_symbol(tmp_path):
    from sqx.parity import load_trade_journal
    journal = tmp_path / "trades.csv"
    journal.write_text(
        "position_id;entry_epoch;exit_epoch;side;entry_price;exit_price;lots;"
        "commission;swap;profit;reason;symbol;magic\n"
        "1;100;200;long;1.1;1.2;0.1;0;0;10;1;XAUUSD.TICK;123\n")
    df = load_trade_journal(journal)
    assert list(df["symbol"]) == ["XAUUSD.TICK"]


def test_portfolio_stem_is_short_random_name():
    import re
    from sqx.mt5.compile import portfolio_stem
    one = portfolio_stem(["very_long_strategy_id_a", "very_long_strategy_id_b"])
    two = portfolio_stem(["very_long_strategy_id_a", "very_long_strategy_id_b"])
    assert re.fullmatch(r"portfolio_[a-z0-9]{16}", one)
    assert one.startswith("portfolio_")
    assert len(one) <= 26
    assert one != two


def test_compare_trades_does_not_match_different_symbols():
    from sqx.parity import compare_trades
    py = pd.DataFrame([{
        "entry_ts": 100, "exit_ts": 200, "side": "long",
        "entry": 1.1, "exit": 1.2, "symbol": "EURUSD",
    }])
    mt5 = pd.DataFrame([{
        "entry_ts": 100, "exit_ts": 200, "side": "long",
        "entry": 1.1, "exit": 1.2, "symbol": "XAUUSD",
    }])
    out = compare_trades(py, mt5, pip_size=0.0001)
    assert out["counts"]["matched"] == 0
    assert out["passed"] is False
    same = compare_trades(py, mt5.assign(symbol="EURUSD.TICK"), pip_size=0.0001)
    assert same["counts"]["matched"] == 1
    assert same["passed"] is True
