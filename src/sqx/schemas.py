"""Request/response bodies for the HTTP API.

They live here, away from the routes, so the transport types stay readable and
can be imported (or generated into TypeScript) without pulling in FastAPI.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from .strategy import GenerateConfig
from .stress import StressConfig


class ImportRequest(BaseModel):
    path: str
    symbol: str | None = None


class ResampleRequest(BaseModel):
    symbol: str
    timeframes: list[str]


class InstrumentUpdate(BaseModel):
    """Editable contract economics for one imported symbol."""

    contract_size: float | None = None
    pip_size: float | None = None
    tick_size: float | None = None
    digits: int | None = None
    min_lot: float | None = None
    lot_step: float | None = None
    commission_per_lot: float | None = None
    spread_pips: float | None = None
    slippage_pips: float | None = None
    swap_long_per_lot: float | None = None
    swap_short_per_lot: float | None = None
    swap_triple_day: int | None = None
    market_hours: dict[str, Any] | None = None
    quote_currency: str | None = None
    account_currency: str | None = None
    conversion: str | None = None
    conversion_rate: float | None = None


class RunRequest(BaseModel):
    config: GenerateConfig
    name: str | None = None
    clear_banks: bool = False


class GenerationTemplateRequest(BaseModel):
    """A saved generation config: the whole setup under one name."""

    name: str
    config: GenerateConfig


class StressRequest(BaseModel):
    config: StressConfig
    name: str | None = None
    clear_banks: bool = False



class SettingsRequest(BaseModel):
    max_ram_mb: int = 0
    performance: str = "high_throughput"
    workers: int = 0
    clear_cache_after_run: bool = True
    rust_only: bool = True
    notify_enabled: bool = False
    notify_telegram_token: str = ""
    notify_telegram_chat_id: str = ""
    notify_generation: bool = True
    notify_accept: bool = False
    notify_stress: bool = True
    notify_mt5: bool = True


class CredentialsRequest(BaseModel):
    username: str = ""
    password: str = ""


class Mt5PathRequest(BaseModel):
    path: str = ""


class Mt5BuildRequest(BaseModel):
    path: str = ""
    bank_id: str = ""
    strategy_ids: list[str] = []

class Mt5PortfolioBuildRequest(BaseModel):
    path: str = ""
    bank_id: str = ""
    strategy_ids: list[str] = []

class PortfolioExportRequest(BaseModel):
    bank_id: str = ""
    strategy_ids: list[str] = []
    path: str = ""          # MT5 folder, so the EA loads the SQX indicators


class Mt5TesterRequest(BaseModel):
    path: str = ""
    bank_id: str = ""
    strategy_id: str = ""
    symbol: str = ""
    from_date: str = ""
    to_date: str = ""
    deposit: float = 10000
    leverage: str = "1:30"
    model: int = 0          # 0 every tick .. 4 every tick based on real ticks
    launch: bool = True
    login: str = ""
    password: str = ""
    server: str = ""


class Mt5BacktestRequest(BaseModel):
    """A parity run: exported EAs in the real tester against our engine."""

    path: str = ""
    bank_id: str = ""
    strategy_ids: list[str] = []
    name: str | None = None
    symbol: str = ""
    data_symbol: str = ""          # lab dataset symbol; empty = strategy symbol
    model: int = 1                 # 1 = 1 minute OHLC
    from_date: str = ""
    to_date: str = ""
    deposit: float = 10000
    leverage: str = "1:30"
    lots: float = 0.1
    use_strategy_sizing: bool = True
    spread_pips: float = 0.0
    slippage_pips: float = 0.0
    commission_per_lot: float = 0.0
    server_offset_hours: int = 0
    tolerances: dict[str, float] = {}
    timeout_sec: float = 1800
    launch: bool = True
    login: str = ""
    password: str = ""
    server: str = ""


class Mt5CompareRequest(BaseModel):
    path: str = ""
    bank_id: str = ""
    strategy_id: str = ""
    threshold: float = 0.7
    from_date: str = ""
    to_date: str = ""


class PortfolioRequest(BaseModel):
    bank_id: str = ""
    strategy_ids: list[str] = []
    max_corr: float = 0.5
    vol_target: float = 0.12
    use_vol_target: bool = False
    min_months: int = 6
    min_strategies: int = 1
    max_strategies: int = 999
    profile_rules: dict[str, Any] = {}
    weight_bounds: dict[str, Any] = {}
    weight_shuffles: int = 30
    exposure: float = 1.0
    max_p95_dd: float = 20.0
    max_symbol_weight: float = 1.0
    cost_bps: float = 0.0
    benchmark_symbol: str = ""
    participation_rate: float = 0.01


class ValidateSpecRequest(BaseModel):
    spec: dict[str, Any]
    symbol: str = ""
    timeframe: str = ""
    oos_pct: int = 40


class ManualStrategyRequest(BaseModel):
    spec: dict[str, Any]
    bank_id: str = ""
    symbol: str = ""
    timeframe: str = ""


class ArchiveRequest(BaseModel):
    name: str | None = None
    bank_id: str | None = None


class OptimizeBody(BaseModel):
    bank_id: str = ""
    metric: str = "sharpe"
    max_variants: int = 24
    max_params: int = 4
    seed: int = 2026


class ProfileBody(BaseModel):
    bank_id: str = ""
    rounds: int = 40
    pct: float = 15.0
    min_profitable_pct: float = 60.0
    min_uniformity: float = 0.3
    seed: int = 2026


class Mt5PortfolioRequest(BaseModel):
    strategy_ids: list[str] = []
    max_corr: float = 0.5
    vol_target: float = 0.12
    use_vol_target: bool = False
    min_months: int = 6
    min_strategies: int = 1
    max_strategies: int = 999
    profile_rules: dict[str, Any] = {}


class PermanentPortfolioRequest(BaseModel):
    """Compose from permanent archives with bounded weight shuffles."""

    strategy_ids: list[str] = []
    max_corr: float = 0.5
    vol_target: float = 0.12
    min_months: int = 6
    min_strategies: int = 1
    max_strategies: int = 999
    profile_rules: dict[str, Any] = {}
    weights: dict[str, float] = {}
    weight_bounds: dict[str, Any] = {}
    weight_shuffles: int = 30
    exposure: float = 1.0
    use_vol_target: bool = False
    prop_rules: dict[str, Any] = {}
    shuffle_rounds: int = 2000
    seed: int = 2026
    max_p95_dd: float = 20.0
    max_symbol_weight: float = 1.0
    cost_bps: float = 0.0
    benchmark_symbol: str = ""
    participation_rate: float = 0.01


class PermanentPortfolioExportRequest(BaseModel):
    strategy_ids: list[str] = []
    weights: dict[str, float] = {}
    exposure: float = 1.0
    path: str = ""


class PortfolioBacktestRequest(BaseModel):
    """Run one composed portfolio EA in the real MT5 tester."""

    strategy_ids: list[str] = []
    weights: dict[str, float] = {}
    exposure: float = 1.0
    label: str = ""
    path: str = ""
    symbol: str = ""
    data_symbol: str = ""
    symbol_map: dict[str, str] = {}
    data_symbol_map: dict[str, str] = {}
    model: int = 1
    from_date: str = ""
    to_date: str = ""
    deposit: float = 10000
    leverage: str = "1:30"
    lots: float = 0.1
    use_strategy_sizing: bool = True
    spread_pips: float = 0.0
    slippage_pips: float = 0.0
    commission_per_lot: float = 0.0
    server_offset_hours: int = 0
    tolerances: dict[str, float] = {}
    timeout_sec: float = 1800
    launch: bool = True
    login: str = ""
    password: str = ""
    server: str = ""


class IndicatorParityRequest(BaseModel):
    """One bar-by-bar indicator check in the MT5 Strategy Tester."""

    indicator: str
    symbol: str = ""
    timeframe: str = "M30"
    from_date: str = ""
    to_date: str = ""
    params: dict[str, Any] = {}
    data_symbol: str = ""
    terminal: str = ""
    csv_path: str = ""
    abs_tol: float = 1e-4
    rel_tol: float = 1e-6
    warmup_bars: int = 600
    model: int = 1
    wait: int = 600
