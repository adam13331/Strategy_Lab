"""One strategy's whole life on one record.

Generation -> stress -> MT5 parity -> revalidation -> permanent archive.
The dossier is read from the existing tables and the archive stores a frozen
copy of it plus the spec and result files, then adds the strategy to the Hall
of Fame bank so later retest or MT5 runs can pick it again.
"""

from __future__ import annotations

import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .settings import DATA_DIR, bank_dir, result_dir
from .store import store

ARCHIVE_ROOT = DATA_DIR / "archives"


def _find_strategy(strategy_id: str, bank_id: str | None = None
                   ) -> tuple[dict[str, Any] | None, str | None]:
    """Return the strategy row and the bank it came from, if any."""
    if bank_id:
        rec = store.get_bank_strategy(bank_id, strategy_id)
        if rec:
            return rec, bank_id
    rec = store.get_strategy(strategy_id)
    if rec:
        return rec, None
    for bank in store.list_banks():
        bid = bank.get("bank_id")
        if not bid:
            continue
        row = store.get_bank_strategy(bid, strategy_id)
        if row:
            return row, bid
    return None, None


def _find_archive_files(strategy_id: str, run_id: str | None,
                        bank_id: str | None) -> Path | None:
    """Locate the equity/trades/spec files of a strategy."""
    candidates: list[Path] = []
    if bank_id:
        candidates.append(bank_dir(bank_id))
    if run_id:
        candidates.append(result_dir(run_id))
    for folder in candidates:
        if (folder / f"{strategy_id}_spec.json").exists() or \
                (folder / f"{strategy_id}_equity.parquet").exists():
            return folder
    return candidates[0] if candidates else None


def build_dossier(strategy_id: str, bank_id: str | None = None
                  ) -> dict[str, Any]:
    """Full read-only history of one strategy across every stage."""
    rec, found_bank = _find_strategy(strategy_id, bank_id)
    if not rec:
        raise ValueError(f"Strategy not found: {strategy_id}")
    spec = rec.get("spec") or {}
    run_id = rec.get("run_id") or rec.get("source_run_id")
    stress = store.list_stress_results_for_strategy(strategy_id)
    mt5 = store.list_mt5_results_for_strategy(strategy_id)
    revalidations = store.list_revalidations_for_strategy(strategy_id)
    archives = store.list_archives(strategy_id=strategy_id, limit=50)
    revalidation_marks = store.list_revalidation_marks(
        active_only=True, strategy_id=strategy_id)
    generation = {
        "strategy_id": strategy_id,
        "run_id": run_id,
        "bank_id": found_bank or bank_id,
        "symbol": rec.get("symbol") or spec.get("symbol"),
        "timeframe": rec.get("timeframe") or spec.get("timeframe"),
        "direction": rec.get("direction") or spec.get("direction"),
        "score": rec.get("score", 0.0),
        "metrics_is": rec.get("metrics_is") or {},
        "metrics_oos": rec.get("metrics_oos") or {},
        "metrics_all": rec.get("metrics_all") or {},
        "robustness": rec.get("robustness") or {},
        "provenance": rec.get("provenance") or {},
        "spec": spec,
        "created_at": rec.get("created_at"),
    }
    return {
        "strategy_id": strategy_id,
        "generation": generation,
        "stress": stress,
        "mt5": mt5,
        "revalidations": revalidations,
        "archives": archives,
        "needs_revalidation": bool(revalidation_marks),
        "revalidation_marks": revalidation_marks,
        "timeline": {
            "generated": bool(generation.get("metrics_is")
                              or generation.get("metrics_oos")),
            "stress_runs": len(stress),
            "mt5_runs": len(mt5),
            "revalidations": len(revalidations),
            "archived": bool(archives),
            "needs_revalidation": bool(revalidation_marks),
        },
    }


def archive_strategy(strategy_id: str, name: str | None = None,
                     bank_id: str | None = None) -> dict[str, Any]:
    """Freeze the full dossier permanently and add it to the Hall of Fame."""
    dossier = build_dossier(strategy_id, bank_id)
    gen = dossier["generation"]
    rec, found_bank = _find_strategy(strategy_id, bank_id)
    spec = gen.get("spec") or {}
    from .provenance import missing as missing_provenance
    lack = missing_provenance(gen.get("provenance"))
    if lack:
        raise ValueError("Provenance missing: " + ", ".join(lack))
    archive_id = "arc_" + uuid.uuid4().hex[:10]
    permanent_bank = store.ensure_hall_of_fame()
    if store.get_bank_strategy(permanent_bank, strategy_id):
        raise ValueError(
            f"Strategy {strategy_id} is already in the Hall of Fame")
    store.add_bank_strategy(permanent_bank, {
        "strategy_id": strategy_id,
        "source_run_id": gen.get("run_id") or "",
        "spec": spec,
        "symbol": gen.get("symbol"),
        "timeframe": gen.get("timeframe"),
        "direction": gen.get("direction"),
        "metrics_is": gen.get("metrics_is", {}),
        "metrics_oos": gen.get("metrics_oos", {}),
        "metrics_all": gen.get("metrics_all", {}),
        "robustness": gen.get("robustness", {}),
        "provenance": gen.get("provenance", {}),
        "score": gen.get("score", 0.0),
        "group": "hall_of_fame",
    })
    # Copy result files into the permanent bank and into the archive folder.
    archive_dir = ARCHIVE_ROOT / archive_id
    archive_dir.mkdir(parents=True, exist_ok=True)
    source = _find_archive_files(strategy_id, gen.get("run_id"), found_bank)
    target_bank = bank_dir(permanent_bank)
    for suffix in ("equity.parquet", "trades.parquet"):
        copied = False
        if source is not None:
            sp = source / f"{strategy_id}_{suffix}"
            if sp.exists():
                shutil.copy2(sp, target_bank / f"{strategy_id}_{suffix}")
                shutil.copy2(sp, archive_dir / f"{strategy_id}_{suffix}")
                copied = True
        if not copied:
            continue
    (target_bank / f"{strategy_id}_spec.json").write_text(
        json.dumps(spec, indent=2))
    (archive_dir / f"{strategy_id}_spec.json").write_text(
        json.dumps(spec, indent=2))

    snapshot = {
        "archive_id": archive_id,
        "name": name or f"Archive of {strategy_id}",
        "archived_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bank_id": permanent_bank,
        **dossier,
    }
    # Keep the JSON plain so old and new snapshots always load.
    snapshot = json.loads(json.dumps(snapshot, default=str))
    store.insert_archive({
        "archive_id": archive_id,
        "strategy_id": strategy_id,
        "name": snapshot["name"],
        "bank_id": permanent_bank,
        "snapshot": snapshot,
    })
    (archive_dir / "snapshot.json").write_text(json.dumps(snapshot, indent=2))
    return {
        "archive_id": archive_id,
        "strategy_id": strategy_id,
        "bank_id": permanent_bank,
        "name": snapshot["name"],
        "archived_at": snapshot["archived_at"],
        "timeline": dossier["timeline"],
    }


def list_archives(strategy_id: str | None = None, limit: int = 100
                  ) -> list[dict[str, Any]]:
    return store.list_archives(strategy_id=strategy_id, limit=limit)


def get_archive(archive_id: str) -> dict[str, Any] | None:
    return store.get_archive(archive_id)
