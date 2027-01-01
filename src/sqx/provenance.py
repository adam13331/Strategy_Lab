"""Reproducibility record for every stored strategy.

A provenance record pins the code, the configuration, the data snapshot, the
seed and the cost model that produced a strategy. Promotion to a permanent
archive and EA export refuse a strategy whose record is incomplete.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .snapshots import config_hash as _config_hash

ENGINE_VERSION = "2.1.0"
COST_MODEL_VERSION = "1"
REQUIRED = ("engine_version", "code_commit", "config_hash",
            "data_snapshot_id", "cost_model_version")


def code_commit() -> str:
    """Current git commit without a subprocess; ``SQX_GIT_COMMIT`` wins."""
    env = os.environ.get("SQX_GIT_COMMIT")
    if env:
        return env.strip()
    root = Path(__file__).resolve().parents[2]
    git = root / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.split(":", 1)[1].strip()
            loose = git / ref
            if loose.is_file():
                return loose.read_text(encoding="utf-8").strip()
            packed = git / "packed-refs"
            if packed.is_file():
                for line in packed.read_text(encoding="utf-8").splitlines():
                    parts = line.split()
                    if len(parts) == 2 and parts[1] == ref:
                        return parts[0]
            return "unknown"
        return head or "unknown"
    except OSError:
        return "unknown"


def provenance_for(
    spec: dict[str, Any],
    *,
    symbol: str | None = None,
    timeframe: str | None = None,
    seed: int | None = None,
    data_snapshot_id: str = "",
    gap_fill: bool = False,
    cost_model_version: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the provenance record for one strategy."""
    data = spec or {}
    sym = symbol or str(data.get("symbol") or "")
    tf = timeframe or str(data.get("timeframe") or "")
    snapshot = str(data_snapshot_id or "")
    if not snapshot:
        from .snapshots import data_fingerprint
        try:
            snapshot = data_fingerprint({
                "symbols": [sym] if sym else [], "timeframe": tf})
        except Exception:  # noqa: BLE001 - keep the record usable
            snapshot = ""
    return {
        "engine_version": ENGINE_VERSION,
        "code_commit": code_commit(),
        "config_hash": _config_hash(data),
        "data_snapshot_id": snapshot,
        "seed": seed,
        "cost_model_version": cost_model_version or COST_MODEL_VERSION,
        "fill_mode": "gap" if gap_fill else "mt5_1min",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **(extra or {}),
    }


def missing(prov: dict[str, Any] | None) -> list[str]:
    """Required fields that are absent or not usable."""
    if not isinstance(prov, dict):
        return list(REQUIRED)
    out: list[str] = []
    for key in REQUIRED:
        value = prov.get(key)
        if value is None or (isinstance(value, str)
                             and (not value.strip()
                                  or value.strip().lower() == "unknown")):
            out.append(key)
    return out


def is_complete(prov: dict[str, Any] | None) -> bool:
    return not missing(prov)
