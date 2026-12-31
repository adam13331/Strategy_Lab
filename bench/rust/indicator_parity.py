"""Diff every ported `Sq*` indicator in Rust against the Python original.

For each id the Rust engine reports from `--supported`, a few parameter sets are
drawn from the catalogue, computed by `sqx.indicators.compute`, and compared
with `sqx-gen --eval-indicator` on the same bars.

Gate: identical NaN pattern, and |diff| <= 1e-5 or relative <= 1e-6.

Usage:
    SQX_DATA_DIR=... uv run python bench/rust/indicator_parity.py [--symbol X] [--tf M30]
"""

from __future__ import annotations

import argparse
import atexit
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402

from sqx import indicators, rustctx  # noqa: E402
from sqx.engine import load_context  # noqa: E402
from sqx.settings import m1_path, tf_path  # noqa: E402

BIN = ROOT / "rust" / "sqx-gen" / "target" / "release" / "sqx-gen"
SESSION = {"start_hour": 0, "end_hour": 23, "days": [0, 1, 2, 3, 4],
           "close_at_end": False}


def param_sets(ind) -> list[dict]:
    """A few draws per indicator: defaults, the low end, the high end."""
    base = {}
    for p in ind.params:
        if p.choices:
            base[p.name] = p.choices[0]
        else:
            base[p.name] = p.default
    out = [dict(base), dict(base), dict(base)]
    for k, p in enumerate(ind.params):
        if p.choices:
            continue
        if isinstance(p.default, (int, float)):
            out[1][p.name] = p.max if p.max - p.default > p.default - p.min else p.min
            out[2][p.name] = p.min if p.max - p.default > p.default - p.min else p.max
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="XAUUSD")
    ap.add_argument("--tf", default="M30")
    args = ap.parse_args()

    ctx = load_context(args.symbol, args.tf, 40, SESSION)
    tmp = Path(tempfile.mkdtemp(prefix="sqx-indparity-"))
    # The snapshot is hundreds of MB: never leave it behind, even on a failure.
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    rustctx.write_context(ctx, tmp / "context.bin")
    rustctx.write_catalogue(tmp / "catalogue.txt")

    supported = json.loads(subprocess.run(
        [str(BIN), "--supported"], capture_output=True, text=True, check=True,
    ).stdout)["ids"]

    proc = subprocess.Popen(
        [str(BIN), "--ctx", str(tmp / "context.bin"),
         "--catalogue", str(tmp / "catalogue.txt"), "--eval-indicator"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)

    cases: list[tuple[str, dict, list[float]]] = []
    for ind_id in supported:
        if ind_id not in indicators.INDICATORS:
            continue
        ind = indicators.INDICATORS[ind_id]
        for params in param_sets(ind):
            # String-typed defaults (session clocks) reach Rust as the 0.0 the
            # catalogue writes for them, so only the default case is comparable.
            vals = [float(p.choices.index(params[p.name])) if p.choices else
                    float(params[p.name]) if isinstance(params[p.name], (int, float))
                    else 0.0
                    for p in ind.params]
            cases.append((ind_id, params, vals))

    for ind_id, params, vals in cases:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps({"id": ind_id, "args": vals}) + "\n")
    proc.stdin.close()

    failures: list[dict] = []
    worst: dict[str, float] = {}
    for (ind_id, params, _vals) in cases:
        assert proc.stdout is not None
        line = proc.stdout.readline()
        while line and not line.lstrip().startswith("{"):
            line = proc.stdout.readline()  # skip the context banner
        if not line:
            failures.append({"indicator": ind_id, "params": params,
                             "error": "no response (engine exited)"})
            continue
        msg = json.loads(line)
        if not msg.get("ok"):
            failures.append({"indicator": ind_id, "params": params,
                             "error": msg.get("error")})
            continue
        py = indicators.compute(ind_id, ctx.tf_df, params, ts=ctx.tf_ts)
        keys = msg["keys"]
        for slot, key in enumerate(keys):
            got = np.asarray(msg["arrays"][slot], dtype=np.float64)
            exp = np.asarray(py[key], dtype=np.float64)
            if got.shape != exp.shape:
                failures.append({"indicator": ind_id, "params": params,
                                 "output": key, "error": f"len {got.size} vs {exp.size}"})
                continue
            both_nan = np.isnan(got) & np.isnan(exp)
            one_nan = np.isnan(got) ^ np.isnan(exp)
            if one_nan.any():
                idx = int(np.flatnonzero(one_nan)[0])
                failures.append({"indicator": ind_id, "params": params, "output": key,
                                 "error": f"nan mismatch at {idx}: {got[idx]} vs {exp[idx]}",
                                 "count": int(one_nan.sum())})
                continue
            ok = ~np.isnan(exp)
            if not ok.any():
                continue
            diff = np.abs(got[ok] - exp[ok])
            rel = diff / np.maximum(np.abs(exp[ok]), 1e-12)
            scale = float(np.max(np.abs(exp[ok])))
            worst[key if False else ind_id] = max(worst.get(ind_id, 0.0), float(diff.max()))
            bad = (diff > 1e-5) & (rel > 1e-6)
            if bad.any():
                at = int(np.flatnonzero(ok)[int(np.flatnonzero(bad)[0])])
                failures.append({"indicator": ind_id, "params": params, "output": key,
                                 "index": at, "got": float(got[at]), "exp": float(exp[at]),
                                 "bad": int(bad.sum()), "scale": scale})

    proc.wait(timeout=10)
    print(json.dumps({
        "supported": len(supported),
        "cases": len(cases),
        "pass": not failures,
        "failures": failures[:12],
        "worst_abs": {k: round(v, 6) for k, v in sorted(worst.items())},
    }, indent=1))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
