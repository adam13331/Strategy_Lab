"""Stage configuration models for the robustness pipeline."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

__all__ = [
    "BASE_STAGES",
    "OPTIONAL_STAGES",
    "STAGES",
    "EXECUTION_ORDER",
    "STAGE_LABELS",
    "ParameterStage",
    "PriceCostStage",
    "ShuffleStage",
    "MonteCarloStage",
    "CrossMarketStage",
    "SkipTradesStage",
    "BlockRandomizeStage",
    "DegradeExecutionStage",
    "StartBarStage",
    "SpreadSlippageStage",
    "StressConfig",
    "default_stress_config",
]

# The five stages every pipeline always reports (disabled ones show as
# "skipped").  Optional retest/manipulation stages live in ``OPTIONAL_STAGES``:
# they keep their slot in ``STAGES`` (so scenario seeds never shift) but only
# appear in a report when they are enabled.
BASE_STAGES = (
    "parameter_sensitivity",
    "price_cost_sensitivity",
    "trade_shuffling",
    "monte_carlo",
    "cross_market_validation",
)

OPTIONAL_STAGES = (
    "trade_skipping",
    "block_randomization",
    "execution_degradation",
    "starting_bar",
    "spread_slippage",
)

# Canonical stage list. Index is used by scenario seeds, so keep it stable.
STAGES = [*BASE_STAGES, *OPTIONAL_STAGES]

# Execution order for the pipeline. Cheapest / fastest-to-fail stages first.
# This keeps seeds and config stable, but runs cheaper checks before expensive ones.
EXECUTION_ORDER = [
    "trade_shuffling",
    "parameter_sensitivity",
    "price_cost_sensitivity",
    "monte_carlo",
    "cross_market_validation",
    *OPTIONAL_STAGES,
]

STAGE_LABELS = {
    "parameter_sensitivity": "Parameter sensitivity",
    "price_cost_sensitivity": "Price & cost sensitivity",
    "trade_shuffling": "Trade shuffling",
    "monte_carlo": "Monte Carlo price permutation",
    "cross_market_validation": "Cross-market validation",
    "trade_skipping": "Randomly skip trades",
    "block_randomization": "Block trade randomization",
    "execution_degradation": "Randomly degrade execution",
    "starting_bar": "Randomize starting bar",
    "spread_slippage": "Randomize spread & slippage",
}


# --------------------------------------------------------------------- config
class ParameterStage(BaseModel):
    enabled: bool = True
    rounds: int = Field(30, ge=15, le=50)
    perturb_min_pct: float = Field(10.0, ge=0, le=100)
    perturb_max_pct: float = Field(20.0, ge=0, le=100)
    max_sharpe_drop_pct: float = Field(25.0, ge=0, le=100)
    max_profit_factor_drop_pct: float = Field(30.0, ge=0, le=100)
    min_profitable_pct: float = Field(80.0, ge=0, le=100)

    @model_validator(mode="after")
    def _ordered(self) -> "ParameterStage":
        if self.perturb_max_pct < self.perturb_min_pct:
            raise ValueError("perturb_max_pct must be >= perturb_min_pct")
        return self


class PriceCostStage(BaseModel):
    enabled: bool = True
    rounds: int = Field(20, ge=1, le=50)
    noise_min_pct: float = Field(0.05, ge=0, le=5)
    noise_max_pct: float = Field(0.10, ge=0, le=5)
    max_sharpe_drop_pct: float = Field(25.0, ge=0, le=100)
    cost_multiplier_min: float = Field(2.0, ge=1.0, le=10.0)
    cost_multiplier_max: float = Field(3.0, ge=1.0, le=10.0)
    min_profitable_pct: float = Field(100.0, ge=0, le=100)
    # Optional explicit baselines. When unset, the strategy's own costs are
    # multiplied; a strategy with zero costs can otherwise make this sub-test
    # trivial.
    baseline_slippage_pips: float | None = Field(None, ge=0)
    baseline_commission_per_lot: float | None = Field(None, ge=0)

    @model_validator(mode="after")
    def _ordered(self) -> "PriceCostStage":
        if self.noise_max_pct < self.noise_min_pct:
            raise ValueError("noise_max_pct must be >= noise_min_pct")
        if self.cost_multiplier_max < self.cost_multiplier_min:
            raise ValueError("cost_multiplier_max must be >= cost_multiplier_min")
        return self


class ShuffleStage(BaseModel):
    enabled: bool = True
    rounds: int = Field(2000, ge=1000, le=5000)
    p95_max_dd_multiple: float = Field(1.5, ge=1.0, le=10.0)
    p99_max_dd_multiple: float = Field(2.0, ge=1.0, le=10.0)


class MonteCarloStage(BaseModel):
    enabled: bool = True
    rounds: int = Field(500, ge=10, le=1000)
    method: Literal["block_bootstrap", "garch"] = "block_bootstrap"
    block_size: int = Field(240, ge=10, le=5000)
    min_profitable_pct: float = Field(75.0, ge=0, le=100)


class CrossMarketStage(BaseModel):
    enabled: bool = True
    alternate_symbols: list[str] | None = None
    min_avg_profit_factor: float = Field(1.0, ge=0.0)

    @field_validator("alternate_symbols")
    @classmethod
    def _ids(cls, v: list[str] | None) -> list[str] | None:
        return sorted(set(v)) if v else None


class SkipTradesStage(BaseModel):
    """MC manipulation: lose a random share of the trades."""

    enabled: bool = False
    rounds: int = Field(1000, ge=100, le=5000)
    skip_pct: float = Field(0.10, ge=0.01, le=0.5)
    min_profitable_pct: float = Field(75.0, ge=0, le=100)
    max_median_sharpe_drop_pct: float = Field(50.0, ge=0, le=100)


class BlockRandomizeStage(BaseModel):
    """MC manipulation: permute blocks of consecutive trades."""

    enabled: bool = False
    rounds: int = Field(1000, ge=100, le=5000)
    block_size: int = Field(20, ge=2, le=500)
    min_profitable_pct: float = Field(75.0, ge=0, le=100)
    p95_max_dd_multiple: float = Field(1.5, ge=1.0, le=10.0)


class DegradeExecutionStage(BaseModel):
    """MC manipulation: shave winners and deepen losers by a random share."""

    enabled: bool = False
    rounds: int = Field(500, ge=100, le=2000)
    degrade_min_pct: float = Field(10.0, ge=0, le=100)
    degrade_max_pct: float = Field(30.0, ge=0, le=100)
    min_profitable_pct: float = Field(75.0, ge=0, le=100)

    @model_validator(mode="after")
    def _ordered(self) -> "DegradeExecutionStage":
        if self.degrade_max_pct < self.degrade_min_pct:
            raise ValueError("degrade_max_pct must be >= degrade_min_pct")
        return self


class StartBarStage(BaseModel):
    """MC retest: start the backtest from a later, random bar."""

    enabled: bool = False
    rounds: int = Field(10, ge=3, le=50)
    max_sharpe_drop_pct: float = Field(40.0, ge=0, le=100)
    min_profitable_pct: float = Field(60.0, ge=0, le=100)


class SpreadSlippageStage(BaseModel):
    """MC retest: random spread/slippage/commission multipliers."""

    enabled: bool = False
    rounds: int = Field(50, ge=10, le=200)
    spread_multiplier_max: float = Field(3.0, ge=1.0, le=10.0)
    slippage_multiplier_max: float = Field(3.0, ge=1.0, le=10.0)
    min_profitable_pct: float = Field(75.0, ge=0, le=100)
    min_median_profit_factor: float = Field(1.0, ge=0.0)


class StressConfig(BaseModel):
    # Empty when the caller picks strategies directly (``strategy_ids``): the
    # run they came from is then only used for timeframe/OOS/session defaults.
    source_run_id: str = ""
    bank_name: str | None = None
    seed: int = 2026
    strategy_ids: list[str] | None = None
    # Adaptive rounds: after a small first batch, stop a stage early when the
    # first results are clearly below the pass threshold. Set False to always
    # run every round (except the existing mathematical fail-fast).
    adaptive_rounds: bool = True
    parameter: ParameterStage = Field(default_factory=ParameterStage)
    price_cost: PriceCostStage = Field(default_factory=PriceCostStage)
    shuffle: ShuffleStage = Field(default_factory=ShuffleStage)
    monte_carlo: MonteCarloStage = Field(default_factory=MonteCarloStage)
    cross_market: CrossMarketStage = Field(default_factory=CrossMarketStage)
    skip_trades: SkipTradesStage = Field(default_factory=SkipTradesStage)
    block_randomize: BlockRandomizeStage = Field(default_factory=BlockRandomizeStage)
    degrade_execution: DegradeExecutionStage = Field(
        default_factory=DegradeExecutionStage)
    start_bar: StartBarStage = Field(default_factory=StartBarStage)
    spread_slippage: SpreadSlippageStage = Field(default_factory=SpreadSlippageStage)

    @field_validator("strategy_ids")
    @classmethod
    def _ids(cls, v: list[str] | None) -> list[str] | None:
        return sorted(set(v)) if v else None

    def stage_config(self, key: str) -> Any:
        return {
            "parameter_sensitivity": self.parameter,
            "price_cost_sensitivity": self.price_cost,
            "trade_shuffling": self.shuffle,
            "monte_carlo": self.monte_carlo,
            "cross_market_validation": self.cross_market,
            "trade_skipping": self.skip_trades,
            "block_randomization": self.block_randomize,
            "execution_degradation": self.degrade_execution,
            "starting_bar": self.start_bar,
            "spread_slippage": self.spread_slippage,
        }[key]

    def enabled_stages(self) -> list[str]:
        return [k for k in STAGES if self.stage_config(k).enabled]


def default_stress_config(source_run_id: str = "") -> StressConfig:
    return StressConfig(source_run_id=source_run_id)
