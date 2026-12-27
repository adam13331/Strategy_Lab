from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Tests and side-by-side runs can point at another data directory; the app's
# default stays <repo>/data.
DATA_DIR = Path(os.environ.get("SQX_DATA_DIR") or (ROOT / "data"))
RAW_DIR = DATA_DIR / "raw"
PARQUET_DIR = DATA_DIR / "parquet"
CACHE_DIR = DATA_DIR / "cache"
INDICATOR_CACHE_DIR = CACHE_DIR / "indicators"
RESULTS_DIR = DATA_DIR / "results"
DB_PATH = DATA_DIR / "sqx.duckdb"

# Bar storage backend: "parquet" (default, data/parquet/<SYM>/<tf>.parquet) or
# "arctic" (ArcticDB LMDB under data/arctic). See sqx.bars.
STORE_BACKEND = (os.environ.get("SQX_STORE") or "parquet").strip().lower()
ARCTIC_DIR = DATA_DIR / "arctic"
# LMDB reserves the whole map on disk (NTFS included), so keep this near the
# real bar size; raise it with SQX_ARCTIC_MAP_SIZE before a big import.
ARCTIC_MAP_SIZE = os.environ.get("SQX_ARCTIC_MAP_SIZE") or "8GB"
WEB_DIST = ROOT / "web" / "dist"

TIMEFRAMES = ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"]

TF_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
    "W1": 604800,
    "MN1": 2592000,
}

TF_PANDAS = {
    "M1": "1min",
    "M5": "5min",
    "M15": "15min",
    "M30": "30min",
    "H1": "1h",
    "H4": "4h",
    "D1": "1D",
    "W1": "1W-MON",
    "MN1": "1MS",
}


def ensure_dirs() -> None:
    for p in (RAW_DIR, PARQUET_DIR, CACHE_DIR, INDICATOR_CACHE_DIR, RESULTS_DIR):
        p.mkdir(parents=True, exist_ok=True)


def m1_path(symbol: str) -> Path:
    return PARQUET_DIR / symbol / "m1.parquet"


def tf_path(symbol: str, timeframe: str) -> Path:
    return PARQUET_DIR / symbol / f"{timeframe.lower()}.parquet"


def result_dir(run_id: str) -> Path:
    p = RESULTS_DIR / run_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def bank_dir(bank_id: str) -> Path:
    p = RESULTS_DIR / "banks" / bank_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def stress_dir(stress_id: str) -> Path:
    """Parquet artefacts of one stress run (representative equity curves)."""
    p = RESULTS_DIR / "stress" / stress_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def mt5_dir(strategy_id: str) -> Path:
    p = RESULTS_DIR / "mt5" / strategy_id
    p.mkdir(parents=True, exist_ok=True)
    return p
