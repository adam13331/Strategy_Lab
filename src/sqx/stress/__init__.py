"""Sequential five-stage strategy robustness pipeline.

This is the single robustness-testing pipeline: it runs a fixed, ordered
pipeline over an *accepted* strategy.  A strategy has to clear every enabled
stage before the next one is attempted:

1. parameter sensitivity (perturb the optimised parameters by +/-10-20%),
2. price noise and cost stress,
3. trade-sequence shuffling (drawdown distribution),
4. block-bootstrap / GARCH Monte Carlo price paths,
5. cross-market validation on alternate instruments.

The implementation is split by concern: ``config`` holds the pydantic stage
models, ``tools`` the seed/percentile/aggregation helpers, ``prices`` the
synthetic price paths, ``stages`` the individual stage runners and ``pipeline``
the ordered execution over them.
"""

from .tools import *  # noqa: F401,F403
from .prices import *  # noqa: F401,F403
from .pipeline import *  # noqa: F401,F403
from .config import *  # noqa: F401,F403
from .stages import *  # noqa: F401,F403

__all__ = [
    "scenario_seed",
    "_pct",
    "_distribution",
    "_drop_pct",
    "_profitable_share",
    "_check",
    "OPTIMIZE_SCENARIOS",
    "share_unreachable",
    "_run_batch",
    "_stage_record",
    "METRIC_KEYS",
    "_pct",
    "summarize",
    "_clamp_param",
    "_jitter_condition",
    "jitter_spec",
    "merge_stage_metrics",
    "perturb_parameters",
    "perturb_price_noise",
    "_PriceShape",
    "price_shape",
    "synthetic_context",
    "block_bootstrap_returns",
    "_garch_loop",
    "garch_returns",
    "shuffled_max_drawdowns",
    "run_pipeline",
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
    "_baseline",
    "run_parameter_stage",
    "run_price_cost_stage",
    "run_shuffle_stage",
    "run_monte_carlo_stage",
    "run_cross_market_stage",
    "_trade_metrics",
    "run_skip_trades_stage",
    "run_block_randomize_stage",
    "run_degrade_execution_stage",
    "run_start_bar_stage",
    "run_spread_slippage_stage",
]
