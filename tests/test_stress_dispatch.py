"""Every stage in the pipeline must have a runner in the stress orchestrator.

The orchestrator used to dispatch only the five base stages and raise a bare
``ValueError("trade_skipping")`` (or any other optional stage) when one was
enabled, so the run crashed before the first verdict.
"""

from __future__ import annotations

import pytest

from sqx import stress_runner as sr
from sqx.stress import STAGES, default_stress_config

# Stage key -> the runner it must reach.
EXPECTED = {
    "parameter_sensitivity": "run_parameter_stage",
    "price_cost_sensitivity": "run_price_cost_stage",
    "trade_shuffling": "run_shuffle_stage",
    "monte_carlo": "run_monte_carlo_stage",
    "cross_market_validation": "run_cross_market_stage",
    "trade_skipping": "run_skip_trades_stage",
    "block_randomization": "run_block_randomize_stage",
    "execution_degradation": "run_degrade_execution_stage",
    "starting_bar": "run_start_bar_stage",
    "spread_slippage": "run_spread_slippage_stage",
}


def test_dispatch_table_matches_the_stage_list():
    assert set(EXPECTED) == set(STAGES)


@pytest.mark.parametrize("key", STAGES)
def test_every_stage_dispatches_to_its_runner(key, monkeypatch):
    called: dict[str, str] = {}

    def make(name: str):
        def fake(*args, **kwargs):
            called["name"] = name
            return {"stage": name}
        return fake

    for runner in EXPECTED.values():
        monkeypatch.setattr(sr, runner, make(runner))

    prepared = {"spec": {}, "ctx": None, "alternates": [],
                "base": {"metrics_all": {}}}
    cfg = default_stress_config("run")
    out = sr.run_stage_for(key, prepared, cfg.stage_config(key), cfg)
    assert out == {"stage": EXPECTED[key]}
    assert called["name"] == EXPECTED[key]


def test_planned_tests_counts_the_optional_stages():
    cfg = default_stress_config("run")
    before = sr.planned_tests(cfg, alternates=0)
    cfg = cfg.model_copy(update={
        "skip_trades": cfg.skip_trades.model_copy(update={
            "enabled": True, "rounds": 1000}),
    })
    assert sr.planned_tests(cfg, alternates=0) == before + 1000
