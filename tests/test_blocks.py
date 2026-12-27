"""Phase 2: the block registry, price-series operands, time blocks, schema v2."""

from __future__ import annotations

import random
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from sqx import blocks, conditions, engine, indicators
from sqx.strategy import default_config, describe, sample_strategy

ATR = "SqATR"


# ------------------------------------------------------------------ registry
def test_registry_covers_every_block_family():
    assert len(blocks.indicator_blocks()) == len(indicators.INDICATORS)
    assert set(blocks.COMPARISON_KEYS) == {
        "gt", "lt", "ge", "le", "cross_above", "cross_below", "is_true"}
    assert "close" in blocks.PRICE_SERIES and "weekly_low" in blocks.PRICE_SERIES
    # Bid/Ask and Spread are deliberately absent: no tick source exists.
    assert "bid" not in blocks.PRICE_SERIES and "spread" not in blocks.PRICE_SERIES
    assert len(blocks.blocks("time")) == 3
    # Every registered indicator block exposes the catalogue's outputs.
    for ind in indicators.INDICATORS.values():
        block = blocks.block(ind.id)
        assert block is not None and block.category == "indicator"
        assert [o.key for o in block.outputs] == [o.key for o in ind.outputs]


def test_operators_carry_their_opposite():
    assert blocks.block("gt").opposite == "lt"
    assert blocks.block("cross_above").opposite == "cross_below"
    assert blocks.block("is_true").opposite is None


# ------------------------------------------------------------------ grammar
def _v1(key: str = ATR, output: str = "atr", operand=None, op: str = "gt") -> dict:
    return {"indicator": key, "output": output, "operator": op,
            "params": {"period": 14},
            "operand": operand or {"kind": "level", "value": 0.5}, "shift": 0}


def test_v1_and_v2_normalise_to_the_same_condition():
    v1 = _v1()
    v2 = {"lhs": {"block": ATR, "output": "atr", "params": {"period": 14}},
          "op": "gt", "rhs": {"kind": "level", "value": 0.5}}
    assert conditions.normalize(v1).key() == conditions.normalize(v2).key()
    assert engine._cond_key(v1, pd.DataFrame({"close": [1.0]})) == \
        engine._cond_key(v2, pd.DataFrame({"close": [1.0]}))


def test_v2_ref_reports_both_blocks():
    v2 = {"lhs": {"block": ATR, "output": "atr", "params": {"period": 5}},
          "op": "cross_above",
          "rhs": {"kind": "ref", "block": "SqADX", "output": "adx",
                  "params": {"period": 14}}}
    refs = conditions.condition_refs(v2)
    assert [r.block for r in refs] == [ATR, "SqADX"]
    pairs = conditions.param_refs(v2)
    assert [p[0] for p in pairs] == [ATR, "SqADX"]
    # The raw dicts are handed back, so a clamp sticks to the caller's copy.
    pairs[0][1]["period"] = 7
    assert v2["lhs"]["params"]["period"] == 7


def test_condition_grammar_rejects_unknown_blocks():
    with pytest.raises(ValueError):
        conditions.normalize({"indicator": "NoSuchBlock", "output": "x"})
    with pytest.raises(ValueError):
        conditions.normalize({"lhs": {"block": ATR, "output": "atr"},
                              "op": "roughly_equals",
                              "rhs": {"kind": "level", "value": 1}})
    with pytest.raises(ValueError):
        conditions.normalize(_v1(operand={"kind": "series", "series": "bid"}))
    with pytest.raises(ValueError):
        conditions.normalize({"lhs": {"block": ATR, "output": "not_a_buffer"}})
    with pytest.raises(ValueError):
        conditions.normalize({"lhs": {"block": "BarHourIs", "value": 24}})


def test_time_block_condition_shape():
    cond = conditions.normalize(
        {"lhs": {"block": "BarDayOfWeekIs", "value": 2}, "op": "is_true",
         "rhs": {"kind": "none"}})
    assert cond.time_block == "BarDayOfWeekIs" and cond.time_value == 2
    assert cond.refs() == []


# ------------------------------------------------------------------ evaluation
def _frame(days: int = 4, bars_per_day: int = 24) -> tuple[pd.DataFrame, np.ndarray]:
    n = days * bars_per_day
    # 2026-01-05 is a Monday, so weekday 0 is the first day.
    ts = 1767571200 + np.arange(n, dtype=np.int64) * 3600
    base = 1.10 + np.arange(n) * 0.0001
    df = pd.DataFrame({
        "open": base, "high": base + 0.001, "low": base - 0.001,
        "close": base + 0.0002, "volume": np.full(n, 100.0),
    })
    return df, ts


def _ctx():
    df, ts = _frame()
    return SimpleNamespace(tf_df=df, tf_ts=ts), engine.IndicatorCache()


def test_v1_and_v2_rules_produce_the_same_mask():
    ctx, cache = _ctx()
    v1 = _v1(operand={"kind": "level", "value": 0.0005})
    v2 = {"lhs": {"block": ATR, "output": "atr", "params": {"period": 14}},
          "op": "gt", "rhs": {"kind": "level", "value": 0.0005}}
    a = engine._eval_condition(v1, cache, ctx)
    b = engine._eval_condition(v2, cache, ctx)
    assert a.any()
    assert np.array_equal(a, b)


def test_price_and_series_operands_read_the_same_close():
    ctx, cache = _ctx()
    price = _v1(op="gt", operand={"kind": "price"})
    series = _v1(op="gt", operand={"kind": "series", "series": "close"})
    assert np.array_equal(engine._eval_condition(price, cache, ctx),
                          engine._eval_condition(series, cache, ctx))


def test_ref_operand_compares_two_blocks():
    ctx, cache = _ctx()
    rule = {"schema": 2,
            "lhs": {"block": ATR, "output": "atr", "params": {"period": 5}},
            "op": "cross_above",
            "rhs": {"kind": "ref", "block": ATR, "output": "atr",
                    "params": {"period": 14}}}
    mask = engine._eval_condition(rule, cache, ctx)
    fast = cache.get(ATR, {"period": 5}, ctx.tf_df, ts=ctx.tf_ts)["atr"]
    slow = cache.get(ATR, {"period": 14}, ctx.tf_df, ts=ctx.tf_ts)["atr"]
    expected = np.zeros(len(fast), dtype=bool)
    expected[1:] = (fast[1:] > slow[1:]) & (fast[:-1] <= slow[:-1])
    expected &= np.isfinite(fast) & np.isfinite(slow)
    assert np.array_equal(mask, expected)


def test_daily_series_is_the_previous_completed_day():
    df = pd.DataFrame({
        "open": [1.0] * 6, "high": [10.0, 10.0, 20.0, 20.0, 30.0, 30.0],
        "low": [9.0, 9.0, 19.0, 19.0, 29.0, 29.0],
        "close": [9.5] * 6, "volume": [1.0] * 6,
    })
    day = 86400
    ts = np.array([day, day + 3600, 2 * day, 2 * day + 3600,
                   3 * day, 3 * day + 3600], dtype=np.int64)
    high = engine._series_values("daily_high", df, ts)
    low = engine._series_values("daily_low", df, ts)
    # Inside day 1 the last closed day does not exist yet.
    assert np.isnan(high[0]) and np.isnan(low[0])
    # Inside day 2 it is day 1's range -- not day 2's own (that would be lookahead).
    assert high[2] == 10.0 and low[2] == 9.0
    assert high[4] == 20.0 and low[4] == 19.0
    assert np.array_equal(engine._series_values("high", df, ts),
                          df["high"].to_numpy())


def test_time_masks_read_the_bar_timestamp():
    ctx, _cache = _ctx()
    hour = conditions.normalize({"lhs": {"block": "BarHourIs", "value": 9}})
    mask = engine._time_mask(hour, ctx)
    assert mask.sum() == len(ctx.tf_ts) // 24
    assert np.all(((ctx.tf_ts % 86400) // 3600)[mask] == 9)

    monday = conditions.normalize({"lhs": {"block": "BarDayOfWeekIs", "value": 0}})
    assert engine._time_mask(monday, ctx).sum() == 24
    january = conditions.normalize({"lhs": {"block": "BarMonthIs", "value": 1}})
    assert engine._time_mask(january, ctx).all()

    shifted = conditions.normalize({"lhs": {"block": "BarHourIs", "value": 9},
                                    "shift": 1})
    lagged = engine._time_mask(shifted, ctx)
    assert not lagged[0] and lagged[1] == mask[0]


# ------------------------------------------------------------------ sampling
def test_sampler_emits_series_operands_and_v2_rules():
    cfg = default_config(["USDJPY"])
    cfg.direction = "both"
    saw_ref = saw_series = False
    for seed in range(40):
        spec = sample_strategy(random.Random(seed), cfg)
        rules = describe(spec)  # every schema has to render
        assert all(isinstance(x, str) and x for x in rules["long"])
        for cond in spec["entry"]["long"] + spec["entry"]["short"]:
            saw_ref = saw_ref or "lhs" in cond
            saw_series = saw_series or (
                (cond.get("operand") or {}).get("kind") == "series")
    assert saw_ref, "no schema-v2 rule was sampled"
    assert saw_series, "no price-series operand was sampled"
