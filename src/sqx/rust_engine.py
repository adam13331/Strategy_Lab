"""Client for the Rust generation engine (``rust/sqx-gen --serve``).

One long-lived process per worker thread: it holds the context snapshot and a
shared indicator store, so an attempt costs a JSON round trip plus the parts of
the strategy this process has not computed yet.  If the binary is missing, the
engine dies, or a spec cannot be evaluated, :func:`evaluate` returns ``None``
and the caller falls back to the Python engine.
"""

from __future__ import annotations

import json
import logging
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

import numpy as np

from . import rustctx

_LOG = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[2]
_CANDIDATES = (
    _ROOT / "rust" / "sqx-gen" / "target" / "release" / "sqx-gen",
    _ROOT / "rust" / "sqx-gen" / "target" / "debug" / "sqx-gen",
)

# Set SQX_RUST_ENGINE=0 to force the Python engine (used by the tests).
_MAX_PROCESSES = 8
_local = threading.local()
_registry: list["_Engine"] = []
_registry_lock = threading.Lock()


_SUPPORTED: set[str] | None = None


def supported_ids() -> set[str]:
    """Indicator ids the Rust ``compute`` implements.

    Read from the crate source so the two engines cannot drift: a spec that
    uses anything else is evaluated by Python instead of failing in Rust.
    """
    global _SUPPORTED
    if _SUPPORTED is not None:
        return _SUPPORTED
    ids: set[str] = set()
    exe = binary()
    if exe is not None:
        try:
            out = subprocess.run([str(exe), "--supported"], capture_output=True,
                                 text=True, timeout=20, check=True).stdout
            ids = set(json.loads(out).get("ids") or [])
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("cannot list Rust indicators: %s", exc)
    else:
        # No binary: read the port's own declaration so the check still works.
        src = _ROOT / "rust" / "sqx-gen" / "src" / "sqx.rs"
        if src.is_file():
            for line in src.read_text(errors="ignore").splitlines():
                part = line.strip()
                if part.startswith('"') and part.endswith('",'):
                    ids.add(part[1:-2])
    _SUPPORTED = ids
    return ids


def supports(spec: dict[str, Any]) -> bool:
    """True when every indicator the spec uses is ported to Rust."""
    ids = supported_ids()
    if not ids:
        return False
    entry = spec.get("entry") or {}
    exits = spec.get("exit") or {}
    conds = list(entry.get("long") or []) + list(entry.get("short") or [])
    for key in ("conditions", "conditions_long", "conditions_short"):
        conds += list(exits.get(key) or [])
    return all(c.get("indicator") in ids for c in conds)


def binary() -> Path | None:
    import os

    if os.environ.get("SQX_RUST_ENGINE", "1") == "0":
        return None
    for path in _CANDIDATES:
        if path.is_file():
            return path
    return None


class _Engine:
    """One ``sqx-gen --serve`` process and the snapshot it was built from."""

    def __init__(self, ctx: Any, exe: Path) -> None:
        self.ctx = ctx
        self.key = _context_key(ctx)
        self.dir = Path(tempfile.mkdtemp(prefix="sqx-rustctx-"))
        ctx_path = self.dir / "context.bin"
        cat_path = self.dir / "catalogue.txt"
        rustctx.write_context(ctx, ctx_path)
        rustctx.write_catalogue(cat_path)
        self.proc = subprocess.Popen(
            [str(exe), "--ctx", str(ctx_path), "--catalogue", str(cat_path),
             "--serve", "--fast"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.lock = threading.Lock()
        self.attempts = 0

    def evaluate(self, spec: dict[str, Any], is_only: bool = False) -> dict[str, Any]:
        payload = json.dumps({"spec": spec, "is_only": bool(is_only)})
        with self.lock:
            if self.proc.poll() is not None:
                raise RuntimeError("rust engine exited")
            assert self.proc.stdin is not None and self.proc.stdout is not None
            self.proc.stdin.write(payload + "\n")
            self.proc.stdin.flush()
            while True:
                line = self.proc.stdout.readline()
                if not line:
                    raise RuntimeError("rust engine closed the pipe")
                if line.lstrip().startswith("{"):
                    break
            self.attempts += 1
        msg = json.loads(line)
        if not msg.get("ok"):
            raise RuntimeError(str(msg.get("error")))
        return rustctx.result_from_json(msg["result"], self.ctx)

    def close(self) -> None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        except OSError:
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def _context_key(ctx: Any) -> tuple:
    return (ctx.symbol, ctx.timeframe, int(ctx.split_idx), len(ctx.m1_ts))


def _engine_for(ctx: Any, exe: Path) -> _Engine | None:
    """This thread's engine, rebuilt when the context changes."""
    engine = getattr(_local, "engine", None)
    key = _context_key(ctx)
    if engine is not None and engine.key == key and engine.proc.poll() is None:
        return engine
    if engine is not None:
        engine.close()
        _local.engine = None
    with _registry_lock:
        if len(_registry) >= _MAX_PROCESSES:
            return None
    try:
        engine = _Engine(ctx, exe)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("rust engine unavailable: %s", exc)
        return None
    _local.engine = engine
    with _registry_lock:
        _registry.append(engine)
    return engine


def evaluate(ctx: Any, spec: dict[str, Any], is_only: bool = False) -> dict[str, Any] | None:
    """Evaluate ``spec`` on this context, or return ``None`` to use Python."""
    exe = binary()
    if exe is None:
        return None
    engine = _engine_for(ctx, exe)
    if engine is None:
        return None
    try:
        return engine.evaluate(spec, is_only=is_only)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("rust engine failed, using Python: %s", exc)
        engine.close()
        _local.engine = None
        with _registry_lock:
            if engine in _registry:
                _registry.remove(engine)
        return None


def close_all() -> None:
    """Stop every serve process (called when a run finishes)."""
    with _registry_lock:
        engines, _registry[:] = list(_registry), []
    for engine in engines:
        engine.close()
    _local.engine = None


def stats() -> dict[str, int]:
    with _registry_lock:
        return {"processes": len(_registry),
                "attempts": sum(e.attempts for e in _registry)}


def parity(ctx: Any, specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare the Rust and Python engines on ``specs`` (used by the tests)."""
    from .engine import IndicatorCache, run_backtest

    rows: list[dict[str, Any]] = []
    for spec in specs:
        py = run_backtest(spec, ctx, IndicatorCache(), {"pack_trades": False})
        rs = evaluate(ctx, spec)
        if rs is None:
            rows.append({"rust": False})
            continue
        diffs = {}
        for key in ("metrics_is", "metrics_oos", "metrics_all"):
            a, b = py[key], rs[key]
            worst = 0.0
            for name, value in a.items():
                other = b.get(name)
                if isinstance(value, (int, float)) and isinstance(other, (int, float)):
                    worst = max(worst, abs(float(value) - float(other)))
            diffs[key] = worst
        py_tr = py["trade_arrays"]
        rs_tr = rs["trade_arrays"]
        same_trades = (len(py_tr[5]) == len(rs_tr[5]) and
                       np.array_equal(py_tr[0], rs_tr[0]) and
                       np.array_equal(py_tr[1], rs_tr[1]))
        eq = float(np.max(np.abs(py["daily_eq"] - rs["daily_eq"]))) if len(rs["daily_eq"]) else -1.0
        rows.append({"rust": True, "metrics": diffs, "trades": same_trades,
                     "trades_py": int(len(py_tr[5])), "trades_rs": int(len(rs_tr[5])),
                     "daily_eq_max_diff": eq})
    return rows
