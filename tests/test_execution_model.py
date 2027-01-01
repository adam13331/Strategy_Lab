from __future__ import annotations

import numpy as np

from sqx import engine
from test_engine import _spec
from test_spread_model import _context


def _kernel_args(*, lots: float = 0.15, contract: float = 1.0,
                 leverage: float = 100.0, balance: float = 10_000.0):
    n = 2
    op = np.array([100.0, 90.0])
    hi = np.array([100.5, 91.0])
    lo = np.array([99.5, 89.0])
    cl = np.array([100.0, 90.0])
    day_id = np.array([0, 1], dtype=np.int64)
    entry_long = np.array([1, 0], dtype=np.uint8)
    zero_u8 = np.zeros(n, dtype=np.uint8)
    zeros = np.zeros(n, dtype=np.float64)
    ones = np.ones(n, dtype=np.uint8)
    size = 16
    t_entry_i = np.zeros(size, dtype=np.int64)
    t_exit_i = np.zeros(size, dtype=np.int64)
    t_side = np.zeros(size, dtype=np.int64)
    t_entry_px = np.zeros(size, dtype=np.float64)
    t_exit_px = np.zeros(size, dtype=np.float64)
    t_pnl = np.zeros(size, dtype=np.float64)
    t_reason = np.zeros(size, dtype=np.int64)
    args = [
        op, hi, lo, cl, day_id, 2,
        entry_long, zero_u8, zero_u8, zero_u8,
        ones, ones, zero_u8, zero_u8, 2,
        zeros, zeros, zeros,
        1, 2.0, 0, 0.0, 0,
        lots, 0, 0.0, leverage, contract, 0.01, 0,
        zeros, 0.0, 0.0, 0.0, 0.0,
        0, 0, 0, balance,
        zeros,
        t_entry_i, t_exit_i, t_side, t_entry_px, t_exit_px,
        t_pnl, t_reason,
        zero_u8, zero_u8, zero_u8,
        np.zeros(1, dtype=np.int64), np.zeros((1, n), dtype=np.float64), 0,
        np.array([], dtype=np.int64),
    ]
    return args, t_exit_px, t_pnl


def test_lot_rounding_and_min_lot():
    raw, _, pnl_raw = _kernel_args(lots=0.15)
    eq_raw, _, n_raw = engine._simulate_dispatch(*raw)
    rounded, _, pnl_round = _kernel_args(lots=0.15)
    eq_round, _, n_round = engine._simulate_dispatch(
        *rounded, lot_step=0.1, min_lot=0.01)
    assert n_raw == 1 and n_round == 1
    assert pnl_round[0] > pnl_raw[0]          # 0.10 lots loses less than 0.15
    assert eq_round > eq_raw

    # Required minimum lot above the risk-based size skips the trade.
    skipped, _, _ = _kernel_args(lots=0.005)
    _, _, n_skip = engine._simulate_dispatch(
        *skipped, lot_step=0.001, min_lot=0.01)
    assert n_skip == 0


def test_free_margin_caps_lots_and_can_skip_trade():
    args, _, pnl_full = _kernel_args(lots=1.0, contract=1000.0,
                                     leverage=1.0, balance=1000.0)
    eq_full, _, n_full = engine._simulate_dispatch(*args)
    args_cap, _, pnl_cap = _kernel_args(lots=1.0, contract=1000.0,
                                        leverage=1.0, balance=1000.0)
    eq_cap, _, n_cap = engine._simulate_dispatch(
        *args_cap, free_margin_pct=0.5)
    assert n_full == 1 and n_cap == 1
    assert pnl_cap[0] > pnl_full[0]
    assert eq_cap > eq_full

    args_skip, _, _ = _kernel_args(lots=1.0, contract=1000.0,
                                   leverage=1.0, balance=1000.0)
    _, _, n_skip = engine._simulate_dispatch(
        *args_skip, free_margin_pct=0.5, lot_step=0.001, min_lot=0.01)
    assert n_skip == 0


def test_execution_options_are_explicit_and_deterministic(tmp_path, monkeypatch):
    ctx = _context(tmp_path, monkeypatch)
    base = engine.run_backtest(_spec(), ctx, engine.IndicatorCache())
    assert base["execution_model"]["latency_bars"] == 0
    assert base["execution_model"]["reject_rate"] == 0.0
    assert base["execution_model"]["partial_fill_pct"] == 1.0
    assert base["execution_model"]["round_lots"] is False

    latency = engine.run_backtest(
        _spec(), ctx, engine.IndicatorCache(), {"latency_bars": 5})
    assert latency["execution_model"]["latency_bars"] == 5
    assert latency["final_equity"] != base["final_equity"]

    opts = {"reject_rate": 0.5, "reject_seed": 17, "partial_fill_pct": 0.5,
            "round_lots": True, "lot_step": 0.01, "min_lot": 0.01,
            "free_margin_pct": 0.5}
    first = engine.run_backtest(_spec(), ctx, engine.IndicatorCache(), opts)
    second = engine.run_backtest(_spec(), ctx, engine.IndicatorCache(), opts)
    assert first["final_equity"] == second["final_equity"]
    assert first["execution_model"]["reject_rate"] == 0.5
    assert first["execution_model"]["reject_seed"] == 17
    assert first["execution_model"]["partial_fill_pct"] == 0.5
    assert first["execution_model"]["round_lots"] is True
    assert first["execution_model"]["free_margin_pct"] == 0.5
    assert (first["metrics_all"]["trades"]
            <= base["metrics_all"]["trades"])
