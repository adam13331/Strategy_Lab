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


class RunRequest(BaseModel):
    config: GenerateConfig
    name: str | None = None
    clear_banks: bool = False


class StressRequest(BaseModel):
    config: StressConfig
    name: str | None = None
    clear_banks: bool = False



class SettingsRequest(BaseModel):
    max_ram_mb: int = 0
    performance: str = "balanced"
    workers: int = 0
    clear_cache_after_run: bool = True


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
    min_months: int = 6
    min_strategies: int = 1
    max_strategies: int = 999
    profile: str = "personal"
    profile_overrides: dict[str, float] = {}
    stages: dict[str, dict[str, Any]] = {}
