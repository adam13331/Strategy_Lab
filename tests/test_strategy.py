from __future__ import annotations

import random

from sqx import indicators
from sqx.strategy import (EntryOrders, default_config, describe, sample_strategy,
                          spec_hash)


def test_defaults():
    cfg = default_config(["USDJPY"])
    assert cfg.timeframe == "H4"
    assert cfg.oos_pct == 40
    assert cfg.risk.sizing == "fixed_lot"
    assert cfg.risk.fixed_lot == 0.10
    assert cfg.target_accepted == 200
    assert len(cfg.indicators) == len(indicators.INDICATORS)
    assert all(v.enabled for v in cfg.indicators.values())


def test_oos_validation():
    cfg = default_config(["USDJPY"])
    cfg.oos_pct = 40
    assert cfg.oos_pct == 40


def test_sampling_is_seeded():
    cfg = default_config(["USDJPY"])
    cfg.direction = "both"
    a = sample_strategy(random.Random(11), cfg)
    b = sample_strategy(random.Random(11), cfg)
    c = sample_strategy(random.Random(12), cfg)
    assert a == b
    assert spec_hash(a) == spec_hash(b)
    assert spec_hash(a) != spec_hash(c)


def test_spec_shape_and_describe():
    cfg = default_config(["USDJPY"])
    spec = sample_strategy(random.Random(3), cfg, "USDJPY")
    assert spec["symbol"] == "USDJPY"
    assert spec["entry"]["long"] or spec["entry"]["short"]
    assert isinstance(spec["exit"]["conditions_long"], list)
    assert isinstance(spec["exit"]["conditions_short"], list)
    assert spec["exit"]["stop_loss"]["mode"] in ("none", "stop_loss")
    assert spec["risk"]["balance"] > 0

    rules = describe(spec)
    assert set(rules) >= {"long", "short", "exits", "exits_long", "exits_short",
                          "stop_loss", "take_profit", "trailing",
                          "opposite_signal", "max_bars"}
    assert all(isinstance(x, str) for x in rules["long"])


def test_exit_rules_are_per_side_with_shared_fallback():
    """Per-side exit lists win; the legacy shared list still applies to both."""
    from sqx.strategy import exit_conditions

    cond = {"indicator": "rsi", "output": "rsi", "operator": "gt",
            "params": {"period": 14}, "operand": {"kind": "level", "value": 70}}
    legacy = {"conditions": [cond]}
    assert exit_conditions(legacy, "long") == [cond]
    assert exit_conditions(legacy, "short") == [cond]

    # An empty per-side list means "no indicator exit on this side".
    per_side = {"conditions": [cond], "conditions_long": [],
                "conditions_short": [cond]}
    assert exit_conditions(per_side, "long") == []
    assert exit_conditions(per_side, "short") == [cond]


def test_generated_exits_are_sampled_per_side():
    cfg = default_config(["USDJPY"])
    cfg.direction = "long"
    spec = sample_strategy(random.Random(7), cfg, "USDJPY")
    assert spec["exit"]["conditions_short"] == []
    assert "conditions" not in spec["exit"]


def test_guaranteed_exit_path():
    cfg = default_config(["USDJPY"])
    cfg.max_exit_indicators = 0
    cfg.opposite_signal = "ignore"
    cfg.stop_loss.mode = "never"
    cfg.take_profit.mode = "never"
    for seed in range(30):
        spec = sample_strategy(random.Random(seed), cfg)
        ex = spec["exit"]
        assert ex["stop_loss"]["mode"] != "none" or ex["take_profit"]["mode"] != "none"
        assert ex["conditions_long"] or ex["conditions_short"] or ex["stop_loss"]["mode"] != "none"


def test_default_order_type_is_market_only():
    cfg = default_config(["USDJPY"])
    assert cfg.orders.types == ["market"]
    for seed in range(10):
        spec = sample_strategy(random.Random(seed), cfg, "USDJPY")
        assert [o["type"] for o in spec["execution"]["orders"]] == ["market"]
        assert spec["execution"]["expiry_bars"] == 0
        assert isinstance(describe(spec)["orders"], str)


def test_only_one_order_type_can_be_selected():
    assert EntryOrders().types == ["market"]
    assert EntryOrders(types=[]).types == ["market"]
    assert EntryOrders(types=["limit", "stop"]).types == ["limit"]
    assert EntryOrders(types=["stop", "market"]).types == ["market"]


def test_pending_orders_are_all_the_selected_type():
    for typ in ("limit", "stop"):
        cfg = default_config(["USDJPY"])
        cfg.orders.types = [typ]
        cfg.orders.max_orders = 3
        cfg.orders.distance_type = "fixed"
        for seed in range(20):
            spec = sample_strategy(random.Random(seed), cfg, "USDJPY")
            orders = spec["execution"]["orders"]
            assert 1 <= len(orders) <= 3
            assert all(o["type"] == typ for o in orders)
            assert len({o["pips"] for o in orders}) == len(orders)
            assert all(o["pips"] > 0 for o in orders)
            assert spec["execution"]["expiry_bars"] >= 1


def test_market_never_mixes_with_pending_orders():
    cfg = default_config(["USDJPY"])
    cfg.orders.types = ["market"]
    cfg.orders.max_orders = 3
    for seed in range(20):
        spec = sample_strategy(random.Random(seed), cfg, "USDJPY")
        assert len({o["type"] for o in spec["execution"]["orders"]}) == 1




def test_complexity_penalty_is_a_promotion_knob():
    """A7: complexity only biases the promotion score, never the gates."""
    from pydantic import ValidationError
    from sqx.strategy import Acceptance

    assert Acceptance().complexity_penalty == 0.02
    assert Acceptance(complexity_penalty=0.0).complexity_penalty == 0.0
    try:
        Acceptance(complexity_penalty=-1.0)
    except ValidationError:
        pass
    else:
        raise AssertionError("negative complexity penalty accepted")


def test_sampled_grid_is_coarse_enough_to_repeat():
    """A4: a parameter range must not be sampled at full resolution."""
    from sqx.strategy import GRID_MAX_VALUES, _grid

    rng = random.Random(3)
    values = {int(_grid(rng, 5, 40, 1)) for _ in range(400)}
    assert len(values) <= GRID_MAX_VALUES + 2, sorted(values)
    assert 5 in values or min(values) >= 5
    assert max(values) <= 40

    floats = {float(_grid(rng, 30.0, 95.0, 0.5, integer=False)) for _ in range(400)}
    assert len(floats) <= GRID_MAX_VALUES + 2, sorted(floats)
    # A range that already fits the grid keeps its configured step.
    tight = {float(_grid(rng, 1.0, 2.0, 0.25, integer=False)) for _ in range(400)}
    assert tight == {1.0, 1.25, 1.5, 1.75, 2.0}, sorted(tight)
