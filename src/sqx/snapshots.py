"""Stable hashes that pin a run to one config and one data snapshot."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .settings import DATA_DIR
from .store import store

MANIFEST_DIR = DATA_DIR / "manifests"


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
            "manifest_id": rec.get("manifest_id"),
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


def write_data_manifest(
    symbol: str,
    source_file: str,
    sha256: str,
    rows: int,
    start: Any,
    end: Any,
    quality: dict[str, Any] | None = None,
    *,
    directory: Path | None = None,
) -> dict[str, Any]:
    """Write one immutable manifest for an imported dataset.

    The manifest id is derived from the source hash, row counts and dates, so
    an identical import produces the same id.
    """
    core = {
        "symbol": str(symbol).upper(),
        "source_file": str(source_file),
        "sha256": str(sha256),
        "rows": int(rows),
        "start": str(start),
        "end": str(end),
        "quality": quality or {},
    }
    raw = json.dumps(core, sort_keys=True, separators=(",", ":"), default=str)
    manifest_id = "ds_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    record = {
        "manifest_id": manifest_id,
        **core,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    folder = Path(directory) if directory is not None else MANIFEST_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{manifest_id}.json"
    if not path.exists():
        path.write_text(json.dumps(record, indent=2, default=str))
    return record


def get_data_manifest(
    manifest_id: str, *, directory: Path | None = None,
) -> dict[str, Any] | None:
    folder = Path(directory) if directory is not None else MANIFEST_DIR
    path = folder / f"{manifest_id}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None
