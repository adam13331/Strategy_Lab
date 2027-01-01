from __future__ import annotations

from collections import deque
import json
import logging
import secrets
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

from .engine import (Context, IndicatorCache, execution_timeframe, load_context,
                     pack_trades, run_backtest)

from . import validation
from .diversity import DiversificationTracker, is_daily_returns
from .scoring import score_strategy, segment_extras
from .bars import BARS
from .settings import result_dir
from .snapshots import config_hash, data_fingerprint
from .store import store
from .strategy import (GenerateConfig, all_exit_conditions, sample_strategy,
                       spec_hash)
from .validation import (evaluate as validate_result,
                         generation_statistical_gate, quick_checks)

LIVE_STATUSES = ("queued", "running", "stopping")

REASON_LABEL = {
    "min_trades": "too few trades",
    "min_sharpe": "Sharpe below gate",
    "stagnation": "stagnation too long",
    "return_dd": "return/DD below gate",
    "max_dd": "drawdown above gate",
    "profit_factor": "profit factor below gate",
    "win_rate": "win rate below gate",
    "structural_duplicate": "structural duplicate",
    "error": "backtest error",
    "no_trades": "no trades",
}


_LOG = logging.getLogger(__name__)


def reason_keys(reason: str) -> list[str]:
    """Normalise a rejection reason to stable keys for the breakdown counts.

    A candidate is counted once at the first gate it fails.  Cross-check and
    robustness reasons can name several failed checks; each check gets its own
    key so the exact threshold that was missed is visible.
    """
    text = str(reason or "").strip()
    if not text:
        return []
    if text.startswith("error:"):
        return ["error"]
    if text.startswith(("quick:", "robust:")):
        head, _, tail = text.partition(":")
        names = [n.strip() for n in tail.split(",") if n.strip()]
        return [f"{head}:{n}" for n in names] or [head]
    if text.startswith("diversity:"):
        parts = text.split(":")
        return [":".join(parts[:2])]
    return [text]


def _run_event(run_id: str, level: str, stage: str, message: str) -> None:
    """Best-effort run event log; logging must never stop a run."""
    try:
        store.add_run_event(run_id, level, stage, message)
    except Exception:  # noqa: BLE001
        _LOG.warning("could not save run event for %s: %s", run_id, message)


def _rule_count(spec: dict[str, Any] | None) -> int:
    """Conditions the strategy has to satisfy: entry rules plus exit rules."""
    if not spec:
        return 0
    entry = spec.get("entry") or {}
    count = len(entry.get("long") or []) + len(entry.get("short") or [])
    count += len(all_exit_conditions(spec.get("exit") or {}))
    return count


def _score(is_m: dict, oos_m: dict, spec: dict[str, Any] | None = None,
           complexity_penalty: float = 0.0,
           robustness: dict[str, Any] | None = None) -> float:
    """Promotion score from both segments, normalised and robustness-weighted.

    The penalty only ranks what is already accepted (see Acceptance); it never
    rejects a candidate, so selection keeps exactly the gates' decisions.
    """
    return score_strategy(is_m, oos_m, spec, complexity_penalty, robustness)


def _enrich_segment_metrics(result: dict[str, Any], ctx: Any,
                            spec: dict[str, Any]) -> None:
    """Add Calmar, Sortino, monthly consistency and concentration to IS/OOS."""
    eq = result.get("daily_eq")
    day_ts = result.get("day_ts")
    if eq is None:
        return
    eq = np.asarray(eq, dtype=np.float64)
    split = int(result.get("split_day") or 0)
    balance = float((spec.get("risk") or {}).get("balance", 10_000.0) or 10_000.0)
    arrays = result.get("trade_arrays")
    pnls = np.asarray(arrays[5], dtype=np.float64) if arrays else np.array([])
    if arrays and len(pnls) and ctx is not None:
        entries = np.asarray(arrays[0], dtype=np.int64)
        entry_days = np.asarray(ctx.m1_day_id)[entries]
        is_mask = entry_days < split
        oos_mask = ~is_mask
    else:
        is_mask = np.ones(len(pnls), dtype=bool)
        oos_mask = ~is_mask
    is_metrics = result.get("metrics_is")
    oos_metrics = result.get("metrics_oos")
    if isinstance(is_metrics, dict):
        is_metrics.update(segment_extras(
            eq[:split], day_ts[:split] if day_ts is not None else None,
            pnls[is_mask], balance))
    if isinstance(oos_metrics, dict):
        oos_base = float(eq[split - 1]) if 0 < split <= len(eq) else balance
        oos_metrics.update(segment_extras(
            eq[split:], day_ts[split:] if day_ts is not None else None,
            pnls[oos_mask], oos_base))


def _warn_slow_indicators(cfg: GenerateConfig, contexts: dict[str, Any],
                          warn_ms: float = 50.0) -> list[tuple[str, float]]:
    """A2: measure the enabled indicators once and log any that are slow.

    A run that takes an hour because one ported `.mq5` still loops in Python
    should say so in its first second, not leave the user guessing.
    """
    from . import indicators as _indicators

    if not contexts or not cfg.symbols:
        return []
    ctx = contexts.get(cfg.symbols[0])
    if ctx is None:
        return []
    ids = [i for i, setting in cfg.indicators.items()
           if setting.enabled and i in _indicators.INDICATORS]
    if not ids:
        return []
    costs = _indicators.probe_costs(ctx.tf_df, ids)
    slow = sorted(((i, ms) for i, ms in costs.items() if ms > warn_ms),
                  key=lambda row: -row[1])
    if slow:
        _LOG.warning(
            "slow indicators (>%.0f ms per call on the run frame): %s",
            warn_ms, ", ".join(f"{i} {ms:.0f} ms" for i, ms in slow))
    return slow


def _check_rust_only(config: GenerateConfig) -> None:
    """Refuse a run that would quietly fall back to the Python engine."""
    from .runtime import load_runtime
    if not load_runtime().rust_only:
        return
    from . import rust_engine
    if rust_engine.binary() is None:
        raise ValueError(
            "Rust-only mode is on, but the Rust engine binary is missing. "
            "Build rust/sqx-gen (cargo build --release), or turn Rust-only "
            "off in Settings.")
    python_only = rust_engine.unsupported_indicators(config.indicators)
    if python_only:
        raise ValueError(
            "Rust-only mode is on, but these enabled indicators are not "
            "implemented by the Rust engine: " + ", ".join(python_only)
            + ". Disable them, or turn Rust-only off in Settings.")


class RunState:
    def __init__(self, run_id: str, config: GenerateConfig, attempts: int = 0,
                 accepted: int = 0, funnel: dict[str, Any] | None = None,
                 elapsed: float = 0.0,
                 reasons: dict[str, Any] | None = None) -> None:
        self.run_id = run_id
        self.config = config
        self.status = "queued"
        self.attempts = attempts
        self.accepted = accepted
        self.target = config.target_accepted
        # A resumed run continues the clock instead of restarting it.
        self.started_at = time.time() - max(0.0, float(elapsed or 0.0))
        self.finished_at: float | None = None
        self.error: str | None = None
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.funnel = {
            "generated": 0, "structural_duplicate": 0, "error": 0,
            "is_fail": 0, "oos_fail": 0, "ratio_fail": 0,
            "quick_fail": 0, "robust_fail": 0, "diversity": 0,
            "accepted": 0,
        }
        for key, value in (funnel or {}).items():
            if key in self.funnel:
                self.funnel[key] = int(value or 0)
        self.reasons: dict[str, int] = {
            str(k): int(v or 0) for k, v in (reasons or {}).items()
        }
        self.recent: list[dict[str, Any]] = []
        self.current: dict[str, Any] | None = None
        self._last_persist = 0.0

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            elapsed = (self.finished_at or time.time()) - self.started_at
            return {
                "run_id": self.run_id,
                "status": self.status,
                "attempts": self.attempts,
                "accepted": self.accepted,
                "target": self.target,
                "elapsed": round(elapsed, 1),
                "throughput": round(self.attempts / elapsed, 2) if elapsed > 0 else 0,
                "funnel": dict(self.funnel),
                "reasons": dict(self.reasons),
                "recent": list(self.recent[-12:]),
                "current": self.current,
                "error": self.error,
                "started_at": datetime.fromtimestamp(self.started_at, tz=timezone.utc).isoformat(),
            }

    def stats(self) -> dict[str, Any]:
        s = self.snapshot()
        s.pop("recent", None)
        return s


class RunManager:
    def __init__(self) -> None:
        self.active: dict[str, RunState] = {}
        self.lock = threading.Lock()

    def get(self, run_id: str) -> RunState | None:
        return self.active.get(run_id)

    def _live_locked(self) -> RunState | None:
        for st in self.active.values():
            if st.status in LIVE_STATUSES:
                return st
        return None

    def live_run(self) -> RunState | None:
        """The one generation that is queued or running right now, if any."""
        with self.lock:
            return self._live_locked()

    @staticmethod
    def _busy_message(live: RunState) -> str:
        return (f"Generation {live.run_id} is still {live.status}. "
                "Only one generation can run at a time; stop it first.")

    def start(self, config: GenerateConfig, name: str | None = None,
              clear_banks: bool = True) -> dict[str, Any]:
        live = self.live_run()
        if live is not None:
            raise ValueError(self._busy_message(live))
        # Every new run gets a fresh random seed, independent of any seed value
        # in the incoming config.  The chosen seed is stored in the run record
        # so a resumed run can continue the same stream.
        config = config.model_copy(
            update={"seed": secrets.randbelow(2_147_483_647) + 1})
        if not config.symbols:
            raise ValueError("Select at least one symbol")
        exec_tf = execution_timeframe(config.timeframe, config.precision)
        for sym in config.symbols:
            s = store.symbol(sym)
            if not s:
                raise ValueError(f"Symbol not imported: {sym}")
            for tf in {config.timeframe.upper(), exec_tf}:
                if not BARS.exists(sym, tf):
                    raise ValueError(
                        f"{sym} {tf} bars not built. Run resample first.")
        if not any(v.enabled for v in config.indicators.values()):
            raise ValueError("Enable at least one indicator")
        _check_rust_only(config)
        if clear_banks:
            store.delete_banks(group="initial_generation")
        with self.lock:
            # Re-check under the lock so two simultaneous requests cannot both start.
            live = self._live_locked()
            if live is not None:
                raise ValueError(self._busy_message(live))
            run_id = uuid.uuid4().hex[:12]
            run_name = name or f"{config.timeframe} {', '.join(config.symbols)} {datetime.now().strftime('%H:%M:%S')}"
            cfg_dump = config.model_dump()
            store.create_run(
                run_id, run_name, cfg_dump, config.seed,
                config_hash(cfg_dump), data_fingerprint(cfg_dump))
            _run_event(run_id, "info", "start",
                       f"Started {config.timeframe} {', '.join(config.symbols)}")
            st = RunState(run_id, config)
            self.active[run_id] = st
        t = threading.Thread(target=self._run, args=(st,), daemon=True,
                             name=f"run-{run_id}")
        t.start()
        try:
            from .notifications import generation_started
            generation_started(run_id, run_name, config)
        except Exception:  # noqa: BLE001 - notifications are optional
            pass
        return {"run_id": run_id, "name": run_name, "seed": config.seed}

    def stop(self, run_id: str) -> bool:
        st = self.active.get(run_id)
        if not st:
            return False
        st.stop.set()
        with st.lock:
            st.status = "stopping"
        return True

    RESUMABLE = ("stopped", "failed", "interrupted")

    def resume(self, run_id: str) -> dict[str, Any]:
        """Continue a stopped or interrupted run from where it left off.

        The accepted strategies and the attempt history are already in the
        database, so the run keeps its id, its counts and its funnel; the loop
        reloads the seen spec hashes and picks up the same seed stream after
        them, so a resumed run never re-evaluates (or re-banks) old candidates.
        """
        live = self.live_run()
        if live is not None:
            raise ValueError(self._busy_message(live))
        rec = store.get_run(run_id)
        if not rec:
            raise ValueError("Run not found")
        status = rec.get("status")
        if status not in self.RESUMABLE:
            raise ValueError(
                f"Only a stopped, failed or interrupted run can be resumed "
                f"(this one is {status}).")
        try:
            config = GenerateConfig.model_validate(rec.get("config") or {})
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"Stored config cannot be replayed: {exc}") from exc
        stored_hash = rec.get("config_hash")
        if stored_hash and stored_hash != config_hash(rec.get("config") or {}):
            _run_event(run_id, "error", "resume", "Stored config hash mismatch")
            raise ValueError(
                "Stored config no longer matches its saved hash. Start a new run.")
        stored_fp = rec.get("data_fingerprint")
        if stored_fp:
            current_fp = data_fingerprint(rec.get("config") or {})
            if current_fp != stored_fp:
                _run_event(run_id, "error", "resume",
                           "Data changed since the run was created")
                raise ValueError(
                    "Data, bars or costs changed since this run was created. "
                    "Start a new run instead of resuming.")
        _check_rust_only(config)
        accepted = store.count_strategies(run_id)
        if accepted >= config.target_accepted:
            raise ValueError("This run already reached its target")
        stats = rec.get("stats") or {}
        with self.lock:
            live = self._live_locked()
            if live is not None:
                raise ValueError(self._busy_message(live))
            st = RunState(run_id, config,
                          attempts=int(stats.get("attempts") or 0),
                          accepted=accepted,
                          funnel=stats.get("funnel") or {},
                          elapsed=float(stats.get("elapsed") or 0),
                          reasons=stats.get("reasons") or {})
            self.active[run_id] = st
            store.update_run(run_id, status="queued", finished_at=None,
                             error=None, stats_json=json.dumps(st.stats()))
        t = threading.Thread(target=self._run, args=(st,), daemon=True,
                             name=f"run-{run_id}")
        t.start()
        try:
            from .notifications import generation_started
            generation_started(run_id, rec.get("name") or run_id, config,
                               resumed=True)
        except Exception:  # noqa: BLE001
            pass
        return {"run_id": run_id, "name": rec.get("name"),
                "resumed": True, "accepted": accepted}

    # ------------------------------------------------------------------ worker
    def _run(self, st: RunState) -> None:
        cfg = st.config
        rec = store.get_run(st.run_id) or {}
        if not rec.get("data_fingerprint"):
            store.update_run(
                st.run_id, data_fingerprint=data_fingerprint(cfg.model_dump()))
        store.update_run(st.run_id, status="running", started_at=datetime.now())
        with st.lock:
            st.status = "running"
        try:
            # The UI's fill quality ("Fills: 1 minute OHLC") selects the grid
            # every fill, stop, target and trailing step is simulated on.
            exec_tf = execution_timeframe(cfg.timeframe, cfg.precision)
            _LOG.info("generation %s fills on %s (signals on %s)",
                      st.run_id, exec_tf, cfg.timeframe)
            contexts: dict[str, Context] = {}
            for sym in cfg.symbols:
                contexts[sym] = load_context(
                    sym, cfg.timeframe, cfg.oos_pct, cfg.session.model_dump(),
                    execution_timeframe=exec_tf,
                    purge_days=cfg.split.purge_days)
            _warn_slow_indicators(cfg, contexts)
            rng = __import__("random").Random(cfg.seed)
            symbol_costs: dict[str, dict[str, Any]] = {}
            for sym in cfg.symbols:
                inst = store.instrument(sym)
                if inst:
                    symbol_costs[sym] = {
                        key: inst.get(key)
                        for key in ("spread_pips", "slippage_pips",
                                    "commission_per_lot")
                    }
            # Resume: the run keeps its id, so the strategies it already kept
            # and the hashes it already tested come back from the database. The
            # seed stream is re-walked, but every seen candidate is skipped
            # before a backtest is spent on it.
            accepted_ids: list[str] = [
                r["strategy_id"]
                for r in store.list_strategies(st.run_id, limit=1_000_000)]
            # Candidates already tested before this resume are dropped before
            # they reach the pool: no backtest, no attempt row, no counter.
            history_hashes: set[str] = set(store.attempt_hashes(st.run_id)) | set(
                store.strategy_hashes(st.run_id))
            seen_hashes: set[str] = set()
            attempt = st.attempts
            new_accepted = 0
            with st.lock:
                st.accepted = len(accepted_ids)
                st.funnel["accepted"] = len(accepted_ids)
            pending_attempts: list[tuple] = []
            rolling_window = max(5, min(500, int(getattr(
                cfg.acceptance.robustness, "rolling_window", 40) or 40)))
            rolling_history: deque[dict[int, float]] = deque(maxlen=rolling_window)
            import contextlib
            import queue
            import threading
            from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
            from .runtime import load_runtime
            from .engine import clear_indicator_cache
            from . import rust_engine

            rt = load_runtime()
            workers = rt.effective_workers()
            strict = bool(rt.rust_only)
            window = workers * 4
            _LOG.info("generation %s: %d workers, %d rust engine slots, rust-only=%s",
                      st.run_id, workers, rust_engine.max_processes(), strict)

            persist_q: "queue.Queue[Any]" = queue.Queue()

            def _persist_worker() -> None:
                while True:
                    task = persist_q.get()
                    if task is None:
                        persist_q.task_done()
                        break
                    try:
                        self._persist_strategy(*task)
                    except Exception as exc:  # noqa: BLE001
                        import traceback
                        traceback.print_exc()
                    persist_q.task_done()

            persist_thread = threading.Thread(target=_persist_worker, daemon=True)
            persist_thread.start()

            # Attempt rows are written here, never on the loop: a DuckDB insert
            # of 25 rows costs ~0.9 s, which was ~35 ms of every attempt.
            attempts_q: "queue.Queue[Any]" = queue.Queue()

            def _attempts_worker() -> None:
                buf: list[tuple] = []
                last_flush = time.time()
                while True:
                    try:
                        task = attempts_q.get(timeout=1.0)
                    except queue.Empty:
                        if buf:
                            store.insert_attempts(buf)
                            buf = []
                            last_flush = time.time()
                        continue
                    if task is None:
                        if buf:
                            store.insert_attempts(buf)
                        attempts_q.task_done()
                        break
                    try:
                        buf.extend(task)
                        now = time.time()
                        if len(buf) >= 500 or now - last_flush >= 2.0:
                            store.insert_attempts(buf)
                            buf = []
                            last_flush = now
                    except Exception:  # noqa: BLE001
                        traceback.print_exc()
                    attempts_q.task_done()

            attempts_thread = threading.Thread(target=_attempts_worker, daemon=True)
            attempts_thread.start()

            # The pre-gate rejects candidates that fail an in-sample gate; the
            # full verdict would reject them too, so it is always safe.  Both
            # segments are still checked on every survivor before acceptance.
            # Measured on XAUUSD M30: the in-sample half costs ~85% of a full
            # attempt and only ~34% of candidates fail an IS gate, so the
            # pre-gate is a net loss (0.69x) unless the gate set rejects far
            # more.  It stays available for configs where it pays.
            is_gated = __import__("os").environ.get("SQX_IS_GATE") == "1"

            def evaluate(pair):
                sym, spec = pair
                ctx = contexts[sym]
                rust = rust_engine.supports(spec)
                # In Rust-only mode a spec the Rust engine cannot run is an
                # error, never a silent Python re-run.
                if strict and not rust:
                    raise RuntimeError(
                        "rust-only: indicator not implemented by the Rust engine")
                # The Rust engine evaluates a whole attempt (indicators,
                # signals, fills, metrics) in one out-of-process call and keeps
                # its indicator store across attempts.  It only knows the
                # indicators ported to Rust, so a spec that uses anything else
                # stays on the Python engine.
                if rust:
                    if is_gated:
                        # Only the pre-gate needs the in-sample half on its own.
                        rs = rust_engine.evaluate(ctx, spec, is_only=True)
                        if rs is not None:
                            ok, why = validation.passes(
                                rs["metrics_is"], cfg.acceptance.is_gates.model_dump())
                            if not ok:
                                rs["is_gate"] = f"is:{why}"
                                return rs
                            full = rust_engine.evaluate(ctx, spec)
                            if full is not None:
                                return full
                        if strict:
                            raise RuntimeError(
                                "rust-only: the Rust engine returned no result")
                    else:
                        # One call returns both halves: the in-sample split is
                        # part of the same pass, so asking for it twice would
                        # double the cost of every attempt.
                        full = rust_engine.evaluate(ctx, spec)
                        if full is not None:
                            return full
                        if strict:
                            raise RuntimeError(
                                "rust-only: the Rust engine returned no result")
                # Early gate: a candidate that already fails an in-sample gate
                # can never be accepted, so the out-of-sample half is never
                # simulated.  Survivors are then re-run in full.
                if is_gated:
                    is_res = run_backtest(spec, ctx, IndicatorCache(),
                                          {"pack_trades": False, "is_only": True})
                    ok, why = validation.passes(
                        is_res["metrics_is"], cfg.acceptance.is_gates.model_dump())
                    if not ok:
                        is_res["is_gate"] = f"is:{why}"
                        return is_res
                else:
                    is_res = None
                # Most candidates are rejected on their metrics alone, so the
                # per-trade dicts are left to the survivors (see pack_trades).
                return run_backtest(spec, ctx, IndicatorCache(),
                                    {"pack_trades": False})

            # Diversity limits: deterministic family/fingerprint caps plus a
            # correlation gate on in-sample daily returns.
            div_cfg = cfg.acceptance.diversification
            tracker = (DiversificationTracker(div_cfg, cfg.target_accepted)
                       if getattr(div_cfg, "enabled", False) else None)

            # One executor per symbol where the worker count allows it: a worker
            # thread then never switches bar context, so its Rust engine is
            # built once and reused instead of being torn down and rebuilt (a
            # ~300 MB snapshot reload) on every symbol change.
            with contextlib.ExitStack() as pools_stack:
                if len(cfg.symbols) <= workers:
                    base, extra = divmod(workers, len(cfg.symbols))
                    pools = {
                        sym: pools_stack.enter_context(ThreadPoolExecutor(
                            max_workers=base + (1 if i < extra else 0)))
                        for i, sym in enumerate(cfg.symbols)
                    }
                else:
                    shared_pool = pools_stack.enter_context(
                        ThreadPoolExecutor(max_workers=workers))
                    pools = {sym: shared_pool for sym in cfg.symbols}
                # A fixed window of attempts stays in flight: the next candidate
                # is submitted as soon as one finishes, so a slow backtest never
                # holds the rest of a batch idle until its turn ends.
                futures: dict[Any, tuple[str, dict[str, Any], str]] = {}
                ready: list[tuple[str, dict[str, Any], str, bool, Any]] = []
                old_draws = 0
                old_limit = 200 * window
                stop_sampling = False
                while len(accepted_ids) < cfg.target_accepted and not st.stop.is_set():
                    while not stop_sampling and len(futures) + len(ready) < window:
                        sym = rng.choice(cfg.symbols)
                        spec = sample_strategy(rng, cfg, sym,
                                               symbol_costs.get(sym))
                        h = spec_hash(spec)
                        if h in history_hashes:
                            # Every draw repeating the history means the seed
                            # stream is exhausted; stop instead of spinning.
                            old_draws += 1
                            if old_draws >= old_limit:
                                _LOG.warning(
                                    "generation %s: no unseen candidates left, stopping",
                                    st.run_id)
                                stop_sampling = True
                                break
                            continue
                        old_draws = 0
                        dup = h in seen_hashes
                        if not dup:
                            seen_hashes.add(h)
                        if dup:
                            # Structural duplicates are recorded without a backtest.
                            ready.append((sym, spec, h, True, None))
                        else:
                            futures[pools[sym].submit(evaluate, (sym, spec))] = (sym, spec, h)
                    if ready:
                        sym, spec, h, dup, res = ready.pop(0)
                    elif futures:
                        finished, _ = wait(futures, return_when=FIRST_COMPLETED)
                        fut = next(iter(finished))
                        sym, spec, h = futures.pop(fut)
                        try:
                            res = fut.result()
                        except Exception as exc:  # noqa: BLE001
                            res = exc
                        dup = False
                    else:
                        break
                    if len(accepted_ids) >= cfg.target_accepted:
                        break
                    attempt += 1
                    is_m: dict[str, Any] = {}
                    oos_m: dict[str, Any] = {}
                    reason = ""
                    status = "rejected"
                    result = None
                    corr_max = None
                    nearest = None
                    with st.lock:
                        st.attempts = attempt
                        st.funnel["generated"] += 1

                    if dup:
                        reason = "structural_duplicate"
                        with st.lock:
                            st.funnel["structural_duplicate"] += 1
                    else:
                        if isinstance(res, Exception):
                            reason = f"error:{type(res).__name__}: {res}"
                            with st.lock:
                                st.funnel["error"] += 1
                            if st.funnel["error"] <= 20:
                                _run_event(st.run_id, "error", "candidate", reason)
                        else:
                            result = res
                            is_m = result["metrics_is"]
                            oos_m = result["metrics_oos"]
                            verdict = ({"accepted": False,
                                        "reason": result["is_gate"],
                                        "segment": "is", "ratios": {}}
                                       if result.get("is_gate") else
                                       validate_result(result, cfg.acceptance,
                                                       cfg.split))
                            if not verdict["accepted"]:
                                reason = verdict["reason"]
                                bucket = ("ratio_fail" if reason.startswith("ratio:") else
                                          "oos_fail" if reason.startswith(("oos:", "two_windows:")) else
                                          "is_fail")
                                with st.lock:
                                    st.funnel[bucket] += 1
                            elif is_m["trades"] == 0 or oos_m["trades"] == 0:
                                reason = "no_trades"
                                with st.lock:
                                    st.funnel["is_fail"] += 1
                            else:
                                # Only now are the trade dicts needed (the
                                # cross-checks and the persisted parquet).
                                result["trades"] = pack_trades(
                                    contexts[sym], result["trade_arrays"])
                                # Extra score inputs from the equity and trade
                                # arrays: Calmar, Sortino, month consistency.
                                _enrich_segment_metrics(
                                    result, contexts[sym], spec)
                                is_m = result["metrics_is"]
                                oos_m = result["metrics_oos"]
                                # Cheap builder-time cross-checks run only for
                                # candidates that already passed the gates.
                                qc = quick_checks(spec, contexts[sym], result,
                                                  cfg.split.quick_checks,
                                                  seed=int(h[:8], 16))
                                returns = is_daily_returns(
                                    result["daily_eq"], result["day_ts"],
                                    result["split_day"])
                                if returns:
                                    rolling_history.append(returns)
                                stat_gate = generation_statistical_gate(
                                    result, cfg.acceptance.robustness, attempt,
                                    list(rolling_history))
                                if not qc["passed"]:
                                    failed = [c["name"] for c in qc["checks"]
                                              if not c.get("passed")]
                                    reason = "quick:" + ",".join(failed)
                                    with st.lock:
                                        st.funnel["quick_fail"] += 1
                                elif not stat_gate["passed"]:
                                    reason = "robust:" + str(
                                        stat_gate.get("reason")
                                        or "deflated_sharpe")
                                    with st.lock:
                                        st.funnel["robust_fail"] += 1
                                else:
                                    # Robustness testing lives in the stress
                                    # pipeline, not in generation.  Only the
                                    # fast cross-checks and diversity run here.
                                    # Diversity comes last: a candidate that
                                    # passed the gates is only worth a slot if
                                    # it is not another copy of what the bank
                                    # already holds.  Family and fingerprint
                                    # checks are deterministic; correlation is
                                    # one vectorised pass over the accepted
                                    # in-sample returns.
                                    div = (tracker.check(
                                        spec, returns,
                                        int(is_m.get("trades") or 0))
                                        if tracker is not None else {})
                                    if div.get("reject"):
                                        reason = "diversity:" + str(div["reject"])
                                        with st.lock:
                                            st.funnel["diversity"] += 1
                                    else:
                                        corr_max = div.get("corr_max")
                                        nearest = div.get("nearest")
                                        sid = f"{sym}_{cfg.timeframe}_{st.run_id}_{len(accepted_ids)+1:04d}"
                                        accepted_ids.append(sid)
                                        new_accepted += 1
                                        persist_q.put((st, sid, spec, h, result,
                                                       corr_max, nearest))
                                        if tracker is not None:
                                            tracker.add(sid, spec, returns)
                                        status = "accepted"
                                        with st.lock:
                                            st.accepted = len(accepted_ids)
                                            st.funnel["accepted"] = len(accepted_ids)
                                            st.recent.append({
                                                "strategy_id": sid,
                                                "symbol": sym,
                                                "timeframe": cfg.timeframe,
                                                "fills": exec_tf,
                                                "is_sharpe": is_m.get("sharpe"),
                                                "oos_sharpe": oos_m.get("sharpe"),
                                                "return_dd": oos_m.get("return_dd"),
                                                "trades": oos_m.get("trades"),
                                                "gate_segment": verdict["segment"],
                                                "ratios": verdict["ratios"],
                                                "corr_max": corr_max,
                                                "score": _score(
                                                    is_m, oos_m, spec,
                                                    cfg.acceptance.complexity_penalty,
                                                    None),
                                            })
                                        try:
                                            from .notifications import strategy_accepted
                                            strategy_accepted(
                                                st.run_id, rec.get("name") or st.run_id,
                                                sid, sym, cfg.timeframe,
                                                len(accepted_ids), cfg.target_accepted,
                                                oos_m.get("sharpe"))
                                        except Exception:  # noqa: BLE001
                                            pass

                    if status != "accepted" and reason:
                        with st.lock:
                            for key in reason_keys(reason):
                                st.reasons[key] = st.reasons.get(key, 0) + 1

                    pending_attempts.append((
                        st.run_id, attempt, sym, cfg.timeframe, status, reason,
                        int(is_m.get("trades", 0)), int(oos_m.get("trades", 0)),
                        float(is_m.get("sharpe", 0)), float(oos_m.get("sharpe", 0)),
                        h, None,
                    ))
                    if len(pending_attempts) >= 100:
                        attempts_q.put(pending_attempts)
                        pending_attempts = []
                    with st.lock:
                        st.current = {
                            "symbol": sym,
                            "is_sharpe": is_m.get("sharpe"),
                            "oos_sharpe": oos_m.get("sharpe"),
                            "reason": reason or None,
                        }
                    now = time.time()
                    if now - st._last_persist >= 2.0:
                        st._last_persist = now
                        store.update_run(st.run_id,
                                         stats_json=json.dumps(st.stats()))

            persist_q.put(None)
            persist_thread.join()
            if pending_attempts:
                attempts_q.put(pending_attempts)
            attempts_q.put(None)
            attempts_thread.join()
            # Bank the accepted strategies as an "initial generation" databank.
            try:
                if new_accepted:
                    import shutil
                    from .settings import bank_dir, result_dir
                    # A resumed run rebuilds its bank so there is still exactly
                    # one databank covering everything the run accepted.
                    store.delete_banks(group="initial_generation",
                                       source_run_id=st.run_id)
                    bank_id = "bank_" + uuid.uuid4().hex[:8]
                    store.create_bank(bank_id, f"Initial generation of {st.run_id}",
                                     st.run_id, None, cfg.model_dump(),
                                     group="initial_generation")
                    bank_dir(bank_id)
                    for sid in accepted_ids:
                        rec = store.get_strategy(sid)
                        if not rec:
                            continue
                        src = result_dir(st.run_id)
                        tgt = bank_dir(bank_id)
                        for suffix in ("equity", "trades"):
                            sp = src / f"{sid}_{suffix}.parquet"
                            if sp.exists():
                                shutil.copy2(sp, tgt / f"{sid}_{suffix}.parquet")
                        spec = rec.get("spec")
                        if spec is not None:
                            (tgt / f"{sid}_spec.json").write_text(
                                json.dumps(spec, indent=2))
                        oos = rec.get("metrics_oos") or {}
                        store.add_bank_strategy(bank_id, {
                            "strategy_id": sid,
                            "source_run_id": st.run_id,
                            "spec": spec or {},
                            "symbol": rec.get("symbol"),
                            "timeframe": rec.get("timeframe"),
                            "direction": rec.get("direction"),
                            "metrics_is": rec.get("metrics_is", {}),
                            "metrics_oos": oos,
                            "metrics_all": {
                                "sharpe": {"median": oos.get("sharpe", 0),
                                           "p05": oos.get("sharpe", 0)},
                            },
                            "score": rec.get("score", 0.0),
                            "robustness": rec.get("robustness") or {},
                            "provenance": rec.get("provenance") or {},
                            "group": "initial_generation",
                        })
            except Exception:  # noqa: BLE001
                import traceback
                traceback.print_exc()
            final = ("completed" if len(accepted_ids) >= cfg.target_accepted
                     else "stopped")
            with st.lock:
                st.status = final
                st.finished_at = time.time()
            store.update_run(st.run_id, status=final, finished_at=datetime.now(),
                             stats_json=json.dumps(st.stats()))
            try:
                from .holdout import take_look as _holdout_look
                _holdout_look(
                    "generation", run_id=st.run_id,
                    detail={"attempts": st.attempts,
                            "accepted": len(accepted_ids),
                            "target": cfg.target_accepted,
                            "oos_use": "gate"})
            except Exception:  # noqa: BLE001 - the ledger must not stop a run
                pass
            _run_event(st.run_id, "info", "finish",
                       f"Finished {final}: {st.accepted} accepted after {st.attempts} attempts")
            try:
                from .notifications import generation_finished
                generation_finished(
                    st.run_id, rec.get("name") or st.run_id, final,
                    st.accepted, st.target, st.attempts,
                    (st.finished_at or time.time()) - st.started_at)
            except Exception:  # noqa: BLE001
                pass
            rust_engine.close_all()
            if rt.clear_cache_after_run:
                clear_indicator_cache()
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            with st.lock:
                st.status = "failed"
                st.error = f"{type(exc).__name__}: {exc}"
                st.finished_at = time.time()
            store.update_run(st.run_id, status="failed", finished_at=datetime.now(),
                             error=st.error, stats_json=json.dumps(st.stats()))
            _run_event(st.run_id, "error", "run", st.error or "Run failed")
            try:
                from .notifications import generation_finished
                generation_finished(
                    st.run_id, rec.get("name") or st.run_id, "failed",
                    st.accepted, st.target, st.attempts,
                    (st.finished_at or time.time()) - st.started_at,
                    st.error)
            except Exception:  # noqa: BLE001
                pass
            try:
                from .runtime import load_runtime
                from .engine import clear_indicator_cache
                from . import rust_engine
                rust_engine.close_all()
                if load_runtime().clear_cache_after_run:
                    clear_indicator_cache()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ helpers
    def _persist_strategy(self, st: RunState, sid: str, spec: dict[str, Any],
                          h: str, result: dict[str, Any], corr_max: float | None,
                          nearest: str | None) -> None:
        rdir = result_dir(st.run_id)
        split = result["split_day"]
        eq = pd.DataFrame({
            "ts": pd.to_datetime(result["day_ts"], unit="s"),
            "equity": result["daily_eq"],
            "segment": (["IS"] * split
                        + ["OOS"] * (len(result["daily_eq"]) - split)),
        })
        eq.to_parquet(rdir / f"{sid}_equity.parquet", index=False)
        pd.DataFrame(result["trades"]).to_parquet(rdir / f"{sid}_trades.parquet", index=False)
        (rdir / f"{sid}_spec.json").write_text(json.dumps(spec, indent=2))
        from .provenance import provenance_for
        run_rec = store.get_run(st.run_id) or {}
        prov = provenance_for(
            spec, symbol=spec["symbol"], timeframe=spec["timeframe"],
            seed=st.config.seed,
            data_snapshot_id=str(run_rec.get("data_fingerprint") or ""),
            gap_fill=(result.get("fill_mode") == "gap"),
            extra={"cost_model": result.get("cost_model") or {
                "version": "1"},
                "execution_model": result.get("execution_model") or {}})
        store.insert_strategy({
            "strategy_id": sid,
            "run_id": st.run_id,
            "spec": spec,
            "spec_hash": h,
            "symbol": spec["symbol"],
            "timeframe": spec["timeframe"],
            "direction": spec["direction"],
            "metrics_is": result["metrics_is"],
            "metrics_oos": result["metrics_oos"],
            "score": _score(result["metrics_is"], result["metrics_oos"], spec,
                            st.config.acceptance.complexity_penalty, None),
            "robustness": {"passed": True, "checks": [], "skipped": True},
            "provenance": prov,
            "correlation_max": corr_max,
            "nearest_id": nearest,
            "trades": len(result["trades"]),
        })


manager = RunManager()
