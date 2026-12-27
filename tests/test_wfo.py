from __future__ import annotations

import numpy as np
import pandas as pd

from sqx.engine import Context
from sqx.revalidate import compare, revalidate_spec
from sqx.wfo import (WalkForwardConfig, _masked_context, candidates_for,
                     matrix, plan_windows, walk_forward)


def daily_ctx(n: int = 400, split: int = 300) -> Context:
    """One bar per day, so day-based windows line up with bar indices."""
    ts = np.arange(n, dtype=np.int64) * 86400
    trend = np.linspace(100.0, 140.0, n)
    wave = 0.8 * np.sin(np.arange(n) / 6.0)
    close = trend + wave
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + 0.3
    low = np.minimum(open_, close) - 0.3
    tf_df = pd.DataFrame({"open": open_, "high": high, "low": low,
                          "close": close, "volume": np.ones(n)})
    entry_ok = np.ones(n, dtype=np.uint8)
    entry_ok[split:] = 0
    idx = np.arange(n, dtype=np.int64)
    return Context(
        symbol="TEST", timeframe="D1", tf_seconds=86400, tf_df=tf_df,
        tf_ts=ts, tf_close_ts=ts + 86400, tf_to_m1=idx, m1_prev_tf=idx,
        m1_ts=ts, m1_open=open_, m1_high=high, m1_low=low, m1_close=close,
        m1_day_id=idx, day_ts=ts, entry_ok=entry_ok,
        m1_spread=np.zeros(n, dtype=np.float64),
        force_close=np.zeros(n, dtype=np.uint8), split_idx=split,
        split_day=split, start_ts=int(ts[0]), end_ts=int(ts[-1]),
        m1_tf_idx=idx,
    )


def spec() -> dict:
    above = {"indicator": "SqHullMovingAverage", "params": {"period": 10, "divisor": 2.0, "price": 1}, "output": "value",
             "operator": "gt", "operand": {"kind": "price"}}
    below = {"indicator": "SqHullMovingAverage", "params": {"period": 10, "divisor": 2.0, "price": 1}, "output": "value",
             "operator": "lt", "operand": {"kind": "price"}}
    return {
        "symbol": "TEST", "timeframe": "D1", "direction": "both",
        "entry": {"long": [above], "short": [below]},
        "exit": {
            "conditions": [], "opposite_signal": "reverse",
            "stop_loss": {"mode": "stop_loss", "type": "fixed", "pips": 50},
            "take_profit": {"mode": "none", "type": None},
            "trailing": {"mode": "none"}, "max_bars_in_trade": 10,
            "cooldown_bars": 0, "close_at_session_end": False,
        },
        "risk": {"sizing": "fixed_lot", "fixed_lot": 0.1, "risk_percent": 1.0,
                 "leverage": 30, "balance": 10000.0, "spread_pips": 0.2,
                 "slippage_pips": 0.1, "commission_per_lot": 0.0},
    }


def test_plan_windows_rolls_and_fits():
    cfg = WalkForwardConfig(is_days=100, oos_days=50)
    windows = plan_windows(400, cfg)
    assert [w.is_start_day for w in windows] == [0, 50, 100, 150, 200, 250]
    assert windows[-1].oos_end_day == 400
    # step can be wider than the OOS window
    wide = plan_windows(400, WalkForwardConfig(is_days=100, oos_days=50,
                                               step_days=100))
    assert [w.is_start_day for w in wide] == [0, 100, 200]


def test_candidates_include_the_original_spec():
    cands = candidates_for(spec(), WalkForwardConfig(candidates=4, jitter_pct=10),
                           seed=3)
    assert cands[0][0] == "base"
    assert cands[0][1] == spec()
    assert len(cands) == 4
    assert cands[1][1]["entry"]["long"][0]["params"]["period"] != 0


def test_masked_context_restricts_entries():
    ctx = daily_ctx()
    masked = _masked_context(ctx, 100, 150)
    assert masked.entry_ok[:100].sum() == 0
    assert masked.entry_ok[100:150].sum() == 50
    assert masked.entry_ok[150:].sum() == 0
    assert masked.force_close[149] == 1
    assert masked.split_day == len(ctx.day_ts)


def test_walk_forward_scores_each_window():
    cfg = WalkForwardConfig(is_days=60, oos_days=20, candidates=2, jitter_pct=5,
                            min_trades=1)
    report = walk_forward(spec(), daily_ctx(), cfg, seed=11)
    assert report["summary"]["windows"] >= 5
    assert report["summary"]["scored"] + sum(
        1 for w in report["windows"] if w["status"] != "ok"
    ) == report["summary"]["windows"]
    ok = [w for w in report["windows"] if w["status"] == "ok"]
    assert ok and all("oos" in w and "is" in w for w in ok)
    assert 0 <= report["summary"]["profitable_pct"] <= 100


def test_matrix_covers_the_grid_and_caps_cells():
    cfg = WalkForwardConfig(candidates=1, min_trades=1)
    out = matrix(spec(), daily_ctx(), is_grid=[60, 90], oos_grid=[20],
                 cfg=cfg, max_cells=2)
    assert [(c["is_days"], c["oos_days"]) for c in out["cells"]] == [
        (60, 20), (90, 20)]


def test_compare_reports_deltas():
    d = compare({"sharpe": 1.0, "trades": 10}, {"sharpe": 1.5, "trades": 8})
    assert d == {"sharpe": 0.5, "trades": -2}
    assert compare({}, {}) == {}


def test_revalidate_spec_reports_segments():
    res = revalidate_spec(spec(), "TEST", "D1", ctx=daily_ctx(),
                          with_quick_checks=False)
    assert res["status"] in ("passed", "failed")
    assert set(res["metrics"]) == {"is", "oos", "all"}
    assert res["split_day"] == 300
    assert "delta" in res
