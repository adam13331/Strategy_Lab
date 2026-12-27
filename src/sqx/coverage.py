"""Simple strategy-space coverage summary for the Overview page.

For the most recent generation runs, read the stored accepted specs and show
which indicators and rule shapes they used.  This is a small sample of the
search space, not a complete map.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from . import conditions
from .indicators import INDICATORS
from .store import store
from .strategy import all_exit_conditions


def _indicator_label(ind_id: str) -> str:
    ind = INDICATORS.get(ind_id)
    return ind.label if ind is not None else ind_id


def _condition_blocks(conds: list[dict[str, Any]]) -> set[str]:
    out: set[str] = set()
    for cond in conds:
        try:
            for ref in conditions.condition_refs(cond):
                if ref.block:
                    out.add(str(ref.block))
        except Exception:  # noqa: BLE001 - old or partial specs should not break Overview
            block = cond.get("indicator") if isinstance(cond, dict) else None
            if block:
                out.add(str(block))
    return out


def _spec_indicators(spec: dict[str, Any]) -> set[str]:
    entry = spec.get("entry") or {}
    ex = spec.get("exit") or {}
    conds: list[dict[str, Any]] = []
    for side in ("long", "short"):
        conds.extend(entry.get(side) or [])
    conds.extend(ex.get("conditions") or [])
    for side in ("long", "short"):
        conds.extend(ex.get(f"conditions_{side}") or [])
    return _condition_blocks(conds)


def _policy_label(policy: dict[str, Any] | None) -> str:
    p = policy or {}
    if p.get("mode") in (None, "none"):
        return "off"
    typ = str(p.get("type") or "")
    if typ == "atr":
        return "ATR"
    if typ == "fixed":
        return "fixed"
    return typ or "on"


def _rule_shape(spec: dict[str, Any]) -> str:
    entry = spec.get("entry") or {}
    ex = spec.get("exit") or {}
    long_n = len(entry.get("long") or [])
    short_n = len(entry.get("short") or [])
    try:
        exit_n = len(all_exit_conditions(ex))
    except Exception:  # noqa: BLE001
        exit_n = (len(ex.get("conditions") or [])
                  + len(ex.get("conditions_long") or [])
                  + len(ex.get("conditions_short") or []))
    trailing = "on" if (ex.get("trailing") or {}).get("mode") not in (None, "none") else "off"
    direction = str(spec.get("direction") or "both")
    return (f"{direction}: L{long_n}/S{short_n}, Exit {exit_n}, "
            f"SL {_policy_label(ex.get('stop_loss'))}, "
            f"TP {_policy_label(ex.get('take_profit'))}, "
            f"Trail {trailing}")


def coverage(limit: int = 8) -> dict[str, Any]:
    limit = min(20, max(1, int(limit)))
    runs = store.list_runs(limit=limit)
    ids = [str(r["run_id"]) for r in runs]
    specs_by_run: dict[str, list[dict[str, Any]]] = {rid: [] for rid in ids}
    for row in store.strategy_specs_for_runs(ids):
        rid = str(row.get("run_id") or "")
        if rid in specs_by_run:
            specs_by_run[rid].append(row.get("spec") or {})

    indicator_totals: Counter[str] = Counter()
    shape_totals: Counter[str] = Counter()
    out_runs: list[dict[str, Any]] = []
    total_accepted = 0
    for run in runs:
        rid = str(run["run_id"])
        specs = specs_by_run.get(rid, [])
        accepted = len(specs)
        total_accepted += accepted
        ind_counts: Counter[str] = Counter()
        shape_counts: Counter[str] = Counter()
        for spec in specs:
            for ind_id in _spec_indicators(spec):
                ind_counts[ind_id] += 1
            shape_counts[_rule_shape(spec)] += 1
        indicator_totals.update(ind_counts)
        shape_totals.update(shape_counts)
        stats = run.get("stats") or {}
        tested = stats.get("attempts")
        if tested is None:
            tested = stats.get("generated", 0)
        out_runs.append({
            "run_id": rid,
            "name": run.get("name"),
            "status": run.get("status"),
            "created_at": run.get("created_at"),
            "accepted": accepted,
            "tested": int(tested or 0),
            "indicators": [
                {"id": ind_id, "label": _indicator_label(ind_id), "count": n}
                for ind_id, n in sorted(ind_counts.items(),
                                        key=lambda kv: (-kv[1], kv[0]))
            ],
            "rule_shapes": [
                {"shape": shape, "count": n}
                for shape, n in sorted(shape_counts.items(),
                                       key=lambda kv: (-kv[1], kv[0]))
            ],
            "shape_count": len(shape_counts),
        })

    return {
        "limit": limit,
        "run_count": len(out_runs),
        "total_accepted": total_accepted,
        "indicator_totals": [
            {"id": ind_id, "label": _indicator_label(ind_id), "count": n}
            for ind_id, n in sorted(indicator_totals.items(),
                                    key=lambda kv: (-kv[1], kv[0]))
        ],
        "shape_totals": [
            {"shape": shape, "count": n}
            for shape, n in sorted(shape_totals.items(),
                                   key=lambda kv: (-kv[1], kv[0]))
        ],
        "runs": out_runs,
    }
