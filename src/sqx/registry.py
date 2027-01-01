"""Experiment registry export and import for review.

The export is a plain JSON file with the accepted strategies (spec, metrics,
score, robustness and provenance) and their run headers.  Import writes the
strategies back into the store without touching existing rows.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .settings import DATA_DIR
from .store import store

EXPORT_SCHEMA = 1


def export_registry(
    path: str | Path | None = None,
    *,
    run_id: str | None = None,
    store_obj: Any = None,
) -> dict[str, Any]:
    st = store_obj or store
    rows = st.list_strategies(run_id=run_id, limit=100000)
    strategies: list[dict[str, Any]] = []
    run_ids: set[str] = set()
    for row in rows:
        sid = row.get("strategy_id")
        full = st.get_strategy(sid) or row
        rid = full.get("run_id")
        if rid:
            run_ids.add(str(rid))
        strategies.append({
            "strategy_id": sid,
            "run_id": rid,
            "spec": full.get("spec") or {},
            "spec_hash": full.get("spec_hash"),
            "symbol": full.get("symbol"),
            "timeframe": full.get("timeframe"),
            "direction": full.get("direction"),
            "metrics_is": full.get("metrics_is") or {},
            "metrics_oos": full.get("metrics_oos") or {},
            "robustness": full.get("robustness") or {},
            "provenance": full.get("provenance") or {},
            "score": full.get("score", 0.0),
            "correlation_max": full.get("correlation_max"),
            "nearest_id": full.get("nearest_id"),
            "trades": full.get("trades"),
            "created_at": full.get("created_at"),
        })
    runs: list[dict[str, Any]] = []
    for rid in sorted(run_ids):
        rec = st.get_run(rid)
        if rec:
            runs.append({
                "run_id": rid,
                "name": rec.get("name"),
                "seed": rec.get("seed"),
                "status": rec.get("status"),
                "config_hash": rec.get("config_hash"),
                "data_fingerprint": rec.get("data_fingerprint"),
                "created_at": rec.get("created_at"),
            })
    payload = {
        "schema": EXPORT_SCHEMA,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "run_id": run_id,
        "runs": runs,
        "strategies": strategies,
    }
    out = Path(path) if path else DATA_DIR / "registry_export.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, default=str))
    return {"path": str(out), "count": len(strategies),
            "runs": len(runs), "schema": EXPORT_SCHEMA}


def import_registry(
    path: str | Path,
    *,
    store_obj: Any = None,
) -> dict[str, Any]:
    st = store_obj or store
    payload = json.loads(Path(path).read_text())
    if not isinstance(payload, dict) or payload.get("schema") != EXPORT_SCHEMA:
        raise ValueError("Unsupported registry export schema")
    strategies = payload.get("strategies") or []
    imported = 0
    for item in strategies:
        if not isinstance(item, dict):
            continue
        sid = item.get("strategy_id")
        spec = item.get("spec") or {}
        if not sid or not isinstance(spec, dict) or not spec:
            continue
        st.insert_strategy({
            "strategy_id": sid,
            "run_id": item.get("run_id") or "imported",
            "spec": spec,
            "spec_hash": item.get("spec_hash") or "",
            "symbol": item.get("symbol") or spec.get("symbol") or "",
            "timeframe": item.get("timeframe") or spec.get("timeframe") or "",
            "direction": item.get("direction") or spec.get("direction") or "both",
            "metrics_is": item.get("metrics_is") or {},
            "metrics_oos": item.get("metrics_oos") or {},
            "robustness": item.get("robustness") or {},
            "provenance": item.get("provenance") or {},
            "score": item.get("score", 0.0),
            "correlation_max": item.get("correlation_max"),
            "nearest_id": item.get("nearest_id"),
            "trades": int(item.get("trades") or 0),
        })
        imported += 1
    return {"count": imported, "strategies": len(strategies),
            "runs": len(payload.get("runs") or [])}
