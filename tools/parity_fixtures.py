#!/usr/bin/env python3
"""Pick a parity fixture corpus from the strategy banks.

The goal is coverage, not quantity: every indicator family and every execution
feature that the exported EA can get wrong should appear at least once.  The
result is a manifest that ``tools/mt5_parity.py`` can be run against, plus a
summary of what is still uncovered.

    uv run python tools/parity_fixtures.py --limit 24 --out data/results/parity/fixtures.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _features(spec: dict[str, Any]) -> set[str]:
    feats: set[str] = {f"tf:{spec.get('timeframe', '?')}",
                       f"dir:{spec.get('direction', '?')}"}
    entry = spec.get("entry") or {}
    for side in ("long", "short"):
        for cond in entry.get(side) or []:
            if cond.get("indicator"):
                feats.add(f"ind:{cond['indicator']}")
    ex = spec.get("exit") or {}
    for key in ("conditions", "conditions_long", "conditions_short"):
        for cond in ex.get(key) or []:
            if cond.get("indicator"):
                feats.add(f"ind:{cond['indicator']}")
    for key in ("stop_loss", "take_profit", "trailing"):
        pol = ex.get(key) or {}
        mode = pol.get("mode")
        if mode and mode != "none":
            feats.add(f"{key}:{pol.get('type', mode)}")
    if int(ex.get("max_bars_in_trade") or 0) > 0:
        feats.add("max_bars")
    if int(ex.get("cooldown_bars") or 0) > 0:
        feats.add("cooldown")
    if ex.get("close_at_session_end"):
        feats.add("session_close")
    if ex.get("opposite_signal") in ("close", "reverse"):
        feats.add(f"opposite:{ex['opposite_signal']}")

    orders = (spec.get("execution") or {}).get("orders") or []
    types = {o.get("type") for o in orders}
    if "limit" in types:
        feats.add("order:limit")
    if "stop" in types:
        feats.add("order:stop")
    if len(types) > 1:
        feats.add("order:oco")
    if int((spec.get("execution") or {}).get("expiry_bars") or 0) > 0:
        feats.add("order:expiry")
    risk = spec.get("risk") or {}
    if risk.get("sizing") == "risk_percent":
        feats.add("risk:percent")
    if float(risk.get("commission_per_lot") or 0) > 0:
        feats.add("cost:commission")
    if float(risk.get("spread_pips") or 0) > 0:
        feats.add("cost:spread")
    sess = spec.get("session") or {}
    if int(sess.get("start_hour") or 0) > 0 or int(sess.get("end_hour") or 23) < 23:
        feats.add("session:window")
    return feats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bank", action="append", default=[],
                    help="bank id to scan (repeatable; default: all banks)")
    ap.add_argument("--limit", type=int, default=24,
                    help="number of fixtures to select")
    ap.add_argument("--out", default="data/results/parity/fixtures.json")
    ap.add_argument("--json", action="store_true", help="print the manifest")
    args = ap.parse_args(argv)

    from sqx.store import store

    bank_ids = args.bank or [b["bank_id"] for b in store.list_banks()]
    pool: list[dict[str, Any]] = []
    from sqx.settings import bank_dir as _bank_dir

    for bank_id in bank_ids:
        for rec in store.list_bank_strategies(bank_id, limit=2000):
            sid = rec.get("strategy_id")
            spec_path = _bank_dir(bank_id) / f"{sid}_spec.json"
            if not spec_path.is_file():
                continue
            import json as _json
            spec = _json.loads(spec_path.read_text())
            pool.append({
                "bank": bank_id,
                "strategy": sid,
                "symbol": spec.get("symbol") or rec.get("symbol"),
                "timeframe": spec.get("timeframe") or rec.get("timeframe"),
                "features": sorted(_features(spec)),
            })

    if not pool:
        raise SystemExit("no strategies found in the selected banks")

    targets = {f for row in pool for f in row["features"]}
    uncovered = set(targets)
    chosen: list[dict[str, Any]] = []
    remaining = pool[:]
    chosen_feats: set[str] = set()
    while remaining and len(chosen) < args.limit:
        if uncovered:
            best = max(remaining,
                       key=lambda r: (len(set(r["features"]) & uncovered),
                                      len(set(r["features"]) - chosen_feats)))
        else:
            best = min(remaining,
                       key=lambda r: len(set(r["features"]) & chosen_feats))
        gain = set(best["features"]) & uncovered
        chosen.append(best)
        chosen_feats |= set(best["features"])
        uncovered -= gain
        remaining.remove(best)

    manifest = {
        "generated_from_banks": bank_ids,
        "count": len(chosen),
        "coverage": {
            "covered": sorted(targets - uncovered),
            "missing": sorted(uncovered),
            "total_targets": len(targets),
        },
        "fixtures": chosen,
    }
    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=2))

    if args.json:
        print(json.dumps(manifest, indent=2))
    else:
        print(f"fixtures: {len(chosen)} -> {out}")
        print(f"coverage: {len(targets) - len(uncovered)}/{len(targets)} targets")
        if uncovered:
            print("uncovered:", ", ".join(sorted(uncovered)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
