from __future__ import annotations

import numpy as np

from sqx import engine


def _run_gap_case(side: int, gap_open: float, gap_fill: int):
    n = 4
    op = np.array([100.0, gap_open, gap_open, gap_open], dtype=np.float64)
    hi = np.array([100.5, gap_open + 1.0, gap_open + 1.0, gap_open + 1.0],
                  dtype=np.float64)
    lo = np.array([99.5, gap_open - 1.0, gap_open - 1.0, gap_open - 1.0],
                  dtype=np.float64)
    cl = np.array([100.0, gap_open, gap_open, gap_open], dtype=np.float64)
    zeros = np.zeros(n, dtype=np.float64)
    ones = np.ones(n, dtype=np.uint8)
    zeros_i = np.zeros(n, dtype=np.int64)
    zeros_u8 = np.zeros(n, dtype=np.uint8)
    entry_long = np.zeros(n, dtype=np.uint8)
    entry_short = np.zeros(n, dtype=np.uint8)
    if side == 1:
        entry_long[0] = 1
    else:
        entry_short[0] = 1
    t_entry_i = np.zeros(16, dtype=np.int64)
    t_exit_i = np.zeros(16, dtype=np.int64)
    t_side = np.zeros(16, dtype=np.int64)
    t_entry_px = np.zeros(16, dtype=np.float64)
    t_exit_px = np.zeros(16, dtype=np.float64)
    t_pnl = np.zeros(16, dtype=np.float64)
    t_reason = np.zeros(16, dtype=np.int64)
    args = [
        op, hi, lo, cl, zeros_i, 1,                     # prices, day_id, n_days
        entry_long, entry_short, zeros_u8, zeros_u8,    # entries, exits
        ones, ones, zeros_u8, zeros_u8, n,              # masks, split_idx
        zeros, zeros, zeros,                            # atr arrays
        1, 2.0, 0, 0.0, 0,                              # sl fixed 2.0, no tp
        0.1, 0, 0.0, 100.0, 1.0, 0.01, 0,               # sizing/economics
        zeros, 0.0, 0.0, 0.0, 0.0,                      # costs/swap
        0, 0, 0, 10000.0,                               # exits, bars, balance
        np.zeros(1, dtype=np.float64),                  # daily_eq
        t_entry_i, t_exit_i, t_side, t_entry_px, t_exit_px,
        t_pnl, t_reason,
        zeros_u8, zeros_u8, zeros_u8,                   # skip/random_close
        np.zeros(1, dtype=np.int64), np.zeros((1, n), dtype=np.float64), 0,
        np.array([], dtype=np.int64),                   # events (Rust only)
    ]
    _, _, trade_n = engine._simulate_dispatch(*args, gap_fill=gap_fill)
    return int(trade_n), float(t_exit_px[0])


def test_gap_through_stop_fills_at_open_in_gap_mode():
    # Long stop is 98.0 (entry 100, stop 2.0). Bar 1 opens at 90.
    n_mt5, px_mt5 = _run_gap_case(1, 90.0, gap_fill=0)
    n_gap, px_gap = _run_gap_case(1, 90.0, gap_fill=1)
    assert n_mt5 == 1 and n_gap == 1
    assert px_mt5 == 98.0
    assert px_gap == 90.0
    assert px_gap < px_mt5

    # Short stop is 102.0. Bar 1 opens at 106: the gap fill is worse.
    n_mt5, px_mt5 = _run_gap_case(-1, 106.0, gap_fill=0)
    n_gap, px_gap = _run_gap_case(-1, 106.0, gap_fill=1)
    assert n_mt5 == 1 and n_gap == 1
    assert px_mt5 == 102.0
    assert px_gap == 106.0
    assert px_gap > px_mt5


def test_no_gap_fill_keeps_mt5_compatibility_default():
    # A normal touch (open above the long stop) still fills at the stop.
    _, px_stop = _run_gap_case(1, 99.0, gap_fill=0)
    assert px_stop == 98.0
    _, px_gap = _run_gap_case(1, 99.0, gap_fill=1)
    assert px_gap == 98.0
