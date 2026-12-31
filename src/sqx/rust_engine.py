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
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

import numpy as np

from . import rustctx

_LOG = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[2]
_EXE = "sqx-gen.exe" if os.name == "nt" else "sqx-gen"
_CANDIDATES = (
    _ROOT / "rust" / "sqx-gen" / "target" / "release" / _EXE,
    _ROOT / "rust" / "sqx-gen" / "target" / "debug" / _EXE,
)

# Set SQX_RUST_ENGINE=0 to force the Python engine (used by the tests).
# One engine per worker thread: the cap follows the runtime worker count, so a
# thread never loses its engine -- and silently falls back to Python -- because
# of a fixed process limit.
_local = threading.local()
_registry: list["_Engine"] = []
_registry_lock = threading.Lock()
_pending = 0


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
    from . import blocks as _blocks
    for c in conds:
        if c.get("lhs") is not None:
            lhs = c.get("lhs") or {}
            if _blocks.is_time(lhs.get("block")):
                continue
            if lhs.get("block") not in ids:
                return False
            rhs = c.get("rhs") or {}
            if str(rhs.get("kind") or "") in ("ref", "indicator", "block"):
                if rhs.get("block") not in ids:
                    return False
            continue
        if c.get("time_block") or str(c.get("kind")) == "time":
            continue
        if c.get("indicator") not in ids:
            return False
    return True


def binary() -> Path | None:
    if os.environ.get("SQX_RUST_ENGINE", "1") == "0":
        return None
    for path in _CANDIDATES:
        if path.is_file():
            return path
    return None


def max_processes() -> int:
    """Engine slots: one per worker thread, from the runtime settings."""
    try:
        from .runtime import load_runtime
        return max(1, load_runtime().effective_workers())
    except Exception:  # noqa: BLE001
        return 8


def unsupported_indicators(settings: Any) -> list[str]:
    """Enabled indicator ids that only the Python engine implements."""
    ids = supported_ids()
    if not ids:
        return []
    out: list[str] = []
    for key, value in (settings or {}).items():
        enabled = getattr(value, "enabled", None)
        if enabled is None and isinstance(value, dict):
            enabled = value.get("enabled")
        if enabled and key not in ids:
            out.append(key)
    return sorted(out)


def _unregister(engine: "_Engine") -> None:
    with _registry_lock:
        try:
            _registry.remove(engine)
        except ValueError:
            pass


def _snapshot_paths(ctx: Any) -> tuple[Path, Path]:
    """Shared, cached snapshot for a context.

    One snapshot per series is written once and read by every engine process,
    instead of each engine copying ~300 MB of bars into its own temp dir (that
    copy dominated the first attempt after every context switch).  The tag
    carries the M1 file's size and mtime so a re-import invalidates it.
    """
    from .bars import BARS
    from .settings import CACHE_DIR

    version = BARS.stamp(ctx.symbol)
    directory = CACHE_DIR / "rustctx"
    directory.mkdir(parents=True, exist_ok=True)
    key = (f"{ctx.symbol}_{ctx.timeframe}_{int(ctx.split_idx)}_"
           f"{len(ctx.m1_ts)}_{version}")
    ctx_path = directory / f"{key}.bin"
    cat_path = directory / "catalogue.txt"
    if not cat_path.exists():
        tmp = cat_path.with_name(f"{cat_path.name}.{os.getpid()}.tmp")
        rustctx.write_catalogue(tmp)
        os.replace(tmp, cat_path)
    if not ctx_path.exists():
        # One snapshot per series: drop the previous bar version's file.
        prefix = f"{ctx.symbol}_{ctx.timeframe}_{int(ctx.split_idx)}_"
        for old in directory.glob(f"{prefix}*.bin"):
            if old != ctx_path:
                try:
                    old.unlink()
                except OSError:
                    pass
        tmp = ctx_path.with_name(
            f"{ctx_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        rustctx.write_context(ctx, tmp)
        os.replace(tmp, ctx_path)
    return ctx_path, cat_path


class _Engine:
    """One ``sqx-gen --serve`` process and the snapshot it was built from."""

    def __init__(self, ctx: Any, exe: Path) -> None:
        self.ctx = ctx
        self.key = _context_key(ctx)
        ctx_path, cat_path = _snapshot_paths(ctx)
        # Binary pipe: the result header is one JSON line, the trades follow
        # as a raw block of 56-byte records (no JSON parse for 20k trades).
        self.proc = subprocess.Popen(
            [str(exe), "--ctx", str(ctx_path), "--catalogue", str(cat_path),
             "--serve", "--fast"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL)
        self.lock = threading.Lock()
        self.attempts = 0

    def evaluate(self, spec: dict[str, Any], is_only: bool = False) -> dict[str, Any]:
        payload = (json.dumps({"spec": spec, "is_only": bool(is_only),
                               "binary": True}) + "\n").encode()
        with self.lock:
            if self.proc.poll() is not None:
                raise RuntimeError("rust engine exited")
            assert self.proc.stdin is not None and self.proc.stdout is not None
            stdout = self.proc.stdout
            self.proc.stdin.write(payload)
            self.proc.stdin.flush()
            while True:
                line = stdout.readline()
                if not line:
                    raise RuntimeError("rust engine closed the pipe")
                if line.lstrip().startswith(b"{"):
                    break
            msg = json.loads(line)
            if not msg.get("ok"):
                raise RuntimeError(str(msg.get("error")))
            res = msg["result"]
            n = int(res.get("trades_n") or 0)
            raw = b""
            if n > 0:
                need = n * 56
                chunks = []
                while need > 0:
                    chunk = stdout.read(need)
                    if not chunk:
                        raise RuntimeError("rust engine closed the pipe")
                    chunks.append(chunk)
                    need -= len(chunk)
                raw = b"".join(chunks)
            self.attempts += 1
        return rustctx.result_from_binary(res, raw, self.ctx)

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
        # The snapshot is shared and cached, so closing an engine leaves it in
        # place: the next engine for the same series starts reading it at once.


def _context_key(ctx: Any) -> tuple:
    return (ctx.symbol, ctx.timeframe, int(ctx.split_idx), len(ctx.m1_ts))


def _engine_for(ctx: Any, exe: Path) -> _Engine | None:
    """This thread's engine, rebuilt when the context changes.

    A closed engine is removed from the registry before its replacement is
    built, so switching symbols (or recovering from a crash) never uses up the
    process slots and quietly sends later attempts to the Python engine.
    """
    global _pending
    engine = getattr(_local, "engine", None)
    key = _context_key(ctx)
    if engine is not None and engine.key == key and engine.proc.poll() is None:
        return engine
    if engine is not None:
        engine.close()
        _unregister(engine)
        _local.engine = None
    with _registry_lock:
        if len(_registry) + _pending >= max_processes():
            return None
        _pending += 1
    try:
        engine = _Engine(ctx, exe)
    except Exception as exc:  # noqa: BLE001
        _LOG.warning("rust engine unavailable: %s", exc)
        return None
    finally:
        with _registry_lock:
            _pending -= 1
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
        _LOG.warning("rust engine failed: %s", exc)
        engine.close()
        _local.engine = None
        _unregister(engine)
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
