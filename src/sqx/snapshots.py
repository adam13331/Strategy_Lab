"""Stable hashes that pin a run to one config and one data snapshot."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .store import store


def config_hash(config: dict[str, Any]) -> str:
    raw = json.dumps(config, sort_keys=True, separators=(",", ":"),
                     default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def data_fingerprint(config: dict[str, Any]) -> str:
    """Hash the symbol files, bar caches and costs a run is built from."""
    symbols = list(config.get("symbols") or [])
    timeframe = str(config.get("timeframe") or "")
    parts: dict[str, Any] = {"symbols": [], "bars": [], "instruments": []}
    for sym in sorted(symbols):
        rec = store.symbol(sym) or {}
        parts["symbols"].append({
            "symbol": sym,
            "sha256": rec.get("sha256"),
            "rows": rec.get("rows"),
            "end_ts": str(rec.get("end_ts")),
        })
        inst = store.instrument(sym) or {}
        parts["instruments"].append({
            "symbol": sym,
            "contract_size": inst.get("contract_size"),
            "pip_size": inst.get("pip_size"),
            "tick_size": inst.get("tick_size"),
            "spread_pips": inst.get("spread_pips"),
            "slippage_pips": inst.get("slippage_pips"),
            "commission_per_lot": inst.get("commission_per_lot"),
            "swap_long_per_lot": inst.get("swap_long_per_lot"),
            "swap_short_per_lot": inst.get("swap_short_per_lot"),
        })
        for cache in store.bar_caches(sym):
            if cache.get("timeframe") in (timeframe, "M1", ""):
                parts["bars"].append({
                    "symbol": sym,
                    "timeframe": cache.get("timeframe"),
                    "rows": cache.get("rows"),
                    "end_ts": str(cache.get("end_ts")),
                    "built_at": str(cache.get("built_at")),
                })
    raw = json.dumps(parts, sort_keys=True, separators=(",", ":"),
                     default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
