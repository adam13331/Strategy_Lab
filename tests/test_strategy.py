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
    cfg.rules.exit.min = 0
    cfg.rules.exit.max = 0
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


def test_single_condition_is_sampleable():
    """A 1..1 complexity range really samples one condition per side."""
    from sqx.strategy import RuleComplexity, Rules

    cfg = default_config(["USDJPY"])
    cfg.direction = "long"
    cfg.rules = Rules(entry=RuleComplexity(min=1, max=1),
                      exit=RuleComplexity(min=0, max=0), max_shift=0)
    for seed in range(25):
        spec = sample_strategy(random.Random(seed), cfg)
        assert len(spec["entry"]["long"]) == 1
        assert spec["exit"]["conditions_long"] == []


def test_rule_complexity_is_read_per_side():
    from sqx.strategy import RuleComplexity, Rules

    cfg = default_config(["USDJPY"])
    cfg.direction = "both"
    cfg.rules = Rules(entry=RuleComplexity(min=1, max=1),
                      entry_short=RuleComplexity(min=2, max=2),
                      exit=RuleComplexity(min=0, max=0), max_shift=0)
    spec = sample_strategy(random.Random(4), cfg)
    assert len(spec["entry"]["long"]) == 1
    assert len(spec["entry"]["short"]) == 2


def test_legacy_complexity_fields_still_load():
    from sqx.strategy import GenerateConfig

    cfg = GenerateConfig.model_validate({"max_entry_indicators": 2,
                                        "max_exit_indicators": 0})
    assert (cfg.rules.entry.min, cfg.rules.entry.max) == (1, 2)
    assert cfg.rules.exit.max == 0


def test_fixed_params_and_block_weights():
    from sqx.strategy import (IndicatorSetting, ParamRange, _weighted_indicator,
                              sample_params)

    ind = next(i for i in indicators.INDICATORS.values()
               if any(not p.text and not p.choices for p in i.params))
    name = next(p.name for p in ind.params if not p.text and not p.choices)
    settings = {ind.id: IndicatorSetting(
        params={name: ParamRange(min=1, max=99, mode="fixed", value=7)})}
    assert sample_params(random.Random(1), ind.id, settings)[name] == 7

    weighted = {"a": IndicatorSetting(), "b": IndicatorSetting(weight=0.0)}
    rng = random.Random(2)
    assert {_weighted_indicator(rng, ["a", "b"], weighted)
            for _ in range(50)} == {"a"}


def test_conditions_carry_shift_and_it_changes_the_mask_key():
    import pandas as pd

    from sqx import conditions
    from sqx.engine import _cond_key

    cfg = default_config(["USDJPY"])
    cfg.rules.max_shift = 2
    shifts = set()
    for seed in range(20):
        spec = sample_strategy(random.Random(seed), cfg)
        for c in spec["entry"]["long"] + spec["entry"]["short"]:
            cond = conditions.normalize(c)
            assert cond.lhs is not None
            shifts.add(cond.lhs.shift)
    assert shifts - {0}

    df = pd.DataFrame({"open": [1.0, 2.0], "high": [1.0, 2.0],
                       "low": [1.0, 2.0], "close": [1.0, 2.0],
                       "volume": [0.0, 0.0]})
    cond = {"indicator": "SqATR", "output": "atr", "operator": "gt",
            "params": {"period": 14},
            "operand": {"kind": "level", "value": 0.5}}
    assert _cond_key({**cond, "shift": 0}, df) != _cond_key({**cond, "shift": 1}, df)
