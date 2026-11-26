"""Gate-0 audit: what fraction of sampled specs is structurally dead on arrival?"""
from __future__ import annotations

import collections
import json
import pathlib
import random
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import sqx.strategy as strat  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
cfg = strat.GenerateConfig.model_validate_json(
    (ROOT / "configs" / "default.json").read_text())

rng = random.Random(cfg.seed)
mirror = 0
contradiction = 0
hashes: set[str] = set()
dups = 0
ncond = collections.Counter()
ops = collections.Counter()
inds = collections.Counter()
policies = collections.Counter()

for _ in range(N):
    spec = strat.sample_strategy(rng, cfg, "USDJPY")
    h = strat.spec_hash(spec)
    if h in hashes:
        dups += 1
    hashes.add(h)
    entry = spec["entry"]
    if cfg.direction == "both" and entry["long"] == entry["short"]:
        mirror += 1
    ncond[len(entry["long"]), len(entry["short"]),
          len(strat.exit_conditions(spec["exit"], "long"))] += 1
    for side in ("long", "short"):
        for c in entry[side]:
            ops[c["operator"]] += 1
            inds[c["indicator"]] += 1
        seen: dict[tuple, list[tuple[str, float]]] = {}
        for c in entry[side]:
            if c["operand"].get("kind") != "level":
                continue
            key = (c["indicator"], tuple(sorted(c["params"].items())), c["output"])
            if c["operator"] in ("gt", "ge", "lt", "le"):
                seen.setdefault(key, []).append((c["operator"], float(c["operand"]["value"])))
        bad = False
        for key, cs in seen.items():
            lo = [v for op, v in cs if op in ("gt", "ge")]
            hi = [v for op, v in cs if op in ("lt", "le")]
            if lo and hi and min(lo) >= max(hi):
                bad = True
        contradiction += bad
    policies[(spec["exit"]["stop_loss"]["mode"], spec["exit"]["take_profit"]["mode"],
              spec["exit"]["trailing"]["mode"], spec["exit"]["opposite_signal"],
              spec["execution"]["orders"][0]["type"])] += 1

print(f"specs {N}  unique {len(hashes)}  duplicate hashes {dups}")
print(f"long entry list identical to short entry list: {mirror} ({100*mirror/N:.1f}%)")
print(f"self-contradictory level conditions per side: {contradiction} ({100*contradiction/N:.2f}%)")
print("condition-count (long, short, exit):", dict(ncond.most_common(6)))
print("operators:", dict(ops.most_common()))
print("distinct indicators used:", len(inds), "top:", inds.most_common(5))
print("policy mix (sl, tp, trail, opposite, order):")
for k, v in policies.most_common(6):
    print("  ", k, v)
