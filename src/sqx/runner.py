from __future__ import annotations

import json
import logging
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

try:
    import sqx_core as _sqx_core
    _HAS_RUST_CORR = True
except Exception:  # noqa: BLE001
    _sqx_core = None
    _HAS_RUST_CORR = False
from . import validation
from .settings import m1_path, result_dir, tf_path
from .store import store
from .strategy import (GenerateConfig, all_exit_conditions, sample_strategy,
                       spec_hash)
from .validation import evaluate as validate_result, quick_checks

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


def _rule_count(spec: dict[str, Any] | None) -> int:
    """Conditions the strategy has to satisfy: entry rules plus exit rules."""
    if not spec:
        return 0
    entry = spec.get("entry") or {}
    count = len(entry.get("long") or []) + len(entry.get("short") or [])
    count += len(all_exit_conditions(spec.get("exit") or {}))
    return count


def _score(is_m: dict, oos_m: dict, spec: dict[str, Any] | None = None,
           complexity_penalty: float = 0.0) -> float:
    """Promotion score: performance, less a penalty per extra rule.

    The penalty only ranks what is already accepted (see Acceptance); it never
    rejects a candidate, so selection keeps exactly the gates' decisions.
    """
    base = (0.5 * (float(is_m.get("sharpe", 0)) + float(oos_m.get("sharpe", 0)))
            + 0.02 * min(float(is_m.get("return_dd", 0)), float(oos_m.get("return_dd", 0))))
    extra_rules = max(0, _rule_count(spec) - 1) if spec is not None else 0
    return round(base - float(complexity_penalty) * extra_rules, 6)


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


class RunState:
    def __init__(self, run_id: str, config: GenerateConfig, attempts: int = 0,
                 accepted: int = 0, funnel: dict[str, Any] | None = None,
                 elapsed: float = 0.0) -> None:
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
            "quick_fail": 0, "accepted": 0,
        }
        for key, value in (funnel or {}).items():
            if key in self.funnel:
                self.funnel[key] = int(value or 0)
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
        if not config.symbols:
            raise ValueError("Select at least one symbol")
        exec_tf = execution_timeframe(config.timeframe, config.precision)
        for sym in config.symbols:
            s = store.symbol(sym)
            if not s:
                raise ValueError(f"Symbol not imported: {sym}")
            for tf in {config.timeframe.upper(), exec_tf}:
                p = m1_path(sym) if tf == "M1" else tf_path(sym, tf)
                if not p.exists():
                    raise ValueError(
                        f"{sym} {tf} bars not built. Run resample first.")
        if not any(v.enabled for v in config.indicators.values()):
            raise ValueError("Enable at least one indicator")
        if clear_banks:
            store.delete_banks(group="initial_generation")
        with self.lock:
            # Re-check under the lock so two simultaneous requests cannot both start.
            live = self._live_locked()
            if live is not None:
                raise ValueError(self._busy_message(live))
            run_id = uuid.uuid4().hex[:12]
            run_name = name or f"{config.timeframe} {', '.join(config.symbols)} {datetime.now().strftime('%H:%M:%S')}"
            store.create_run(run_id, run_name, config.model_dump(), config.seed)
            st = RunState(run_id, config)
            self.active[run_id] = st
        t = threading.Thread(target=self._run, args=(st,), daemon=True, name=f"run-{run_id}")
        t.start()
        return {"run_id": run_id, "name": run_name}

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
                          elapsed=float(stats.get("elapsed") or 0))
            self.active[run_id] = st
            store.update_run(run_id, status="queued", finished_at=None,
                             error=None, stats_json=json.dumps(st.stats()))
        t = threading.Thread(target=self._run, args=(st,), daemon=True,
                             name=f"run-{run_id}")
        t.start()
        return {"run_id": run_id, "name": rec.get("name"),
                "resumed": True, "accepted": accepted}

    # ------------------------------------------------------------------ worker
    def _run(self, st: RunState) -> None:
        cfg = st.config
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
            empty_batches = 0
            with st.lock:
                st.accepted = len(accepted_ids)
                st.funnel["accepted"] = len(accepted_ids)
            pending_attempts: list[tuple] = []
            import queue
            import threading
            from concurrent.futures import ThreadPoolExecutor, as_completed
            from .runtime import load_runtime
            from .engine import clear_indicator_cache
            from . import rust_engine

            rt = load_runtime()
            workers = rt.effective_workers()
            batch_size = workers * 4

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

            min_trades = int(cfg.acceptance.is_gates.min_trades)
            # The pre-gate may only reject what the full verdict would reject:
            # that holds exactly while the in-sample segment is the one doing
            # the gating (the default) -- with OOS gating on, the full run
            # decides and no candidate is dropped early.
            # Measured on XAUUSD M30: the in-sample half costs ~85% of a full
            # attempt and only ~34% of candidates fail an IS gate, so the
            # pre-gate is a net loss (0.69x) unless the gate set rejects far
            # more.  It stays available for configs where it pays.
            is_gated = (bool(cfg.split.oos_report_only)
                        and __import__("os").environ.get("SQX_IS_GATE") == "1")

            def evaluate(pair):
                sym, spec = pair
                ctx = contexts[sym]
                # The Rust engine evaluates a whole attempt (indicators,
                # signals, fills, metrics) in one out-of-process call and keeps
                # its indicator store across attempts.  It only knows the
                # indicators ported to Rust, so a spec that uses anything else
                # stays on the Python engine.
                if rust_engine.supports(spec):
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
                    else:
                        # One call returns both halves: the in-sample split is
                        # part of the same pass, so asking for it twice would
                        # double the cost of every attempt.
                        full = rust_engine.evaluate(ctx, spec)
                        if full is not None:
                            return full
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

            with ThreadPoolExecutor(max_workers=workers) as pool:
                while len(accepted_ids) < cfg.target_accepted and not st.stop.is_set():
                    batch: list[tuple[str, dict[str, Any], str, bool]] = []
                    for _ in range(batch_size):
                        sym = rng.choice(cfg.symbols)
                        spec = sample_strategy(rng, cfg, sym)
                        h = spec_hash(spec)
                        if h in history_hashes:
                            continue
                        dup = h in seen_hashes
                        if not dup:
                            seen_hashes.add(h)
                        batch.append((sym, spec, h, dup))
                    if not batch:
                        # Every sample repeated a candidate from the history;
                        # give up instead of spinning on the same seed stream.
                        empty_batches += 1
                        if empty_batches >= 200:
                            _LOG.warning(
                                "generation %s: no unseen candidates left, stopping",
                                st.run_id)
                            break
                        continue
                    empty_batches = 0
                    futures = {pool.submit(evaluate, (sym, spec)): i
                               for i, (sym, spec, h, dup) in enumerate(batch) if not dup}

                    def _completed():
                        """Yield batch entries as their backtests finish.

                        Waiting for a whole batch before recording anything made
                        the run look frozen when one slow indicator took minutes.
                        """
                        for f in as_completed(futures):
                            try:
                                res = f.result()
                            except Exception as exc:  # noqa: BLE001
                                res = exc
                            yield (*batch[futures[f]], res)
                        for entry in batch:
                            if entry[3]:
                                yield (*entry, None)

                    for sym, spec, h, dup, res in _completed():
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
                                              "oos_fail" if reason.startswith("oos:") else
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
                                    # Cheap builder-time cross-checks run only for
                                    # candidates that already passed the gates.
                                    qc = quick_checks(spec, contexts[sym], result,
                                                      cfg.split.quick_checks,
                                                      seed=int(h[:8], 16))
                                    if not qc["passed"]:
                                        failed = [c["name"] for c in qc["checks"]
                                                  if not c.get("passed")]
                                        reason = "quick:" + ",".join(failed)
                                        with st.lock:
                                            st.funnel["quick_fail"] += 1
                                    else:
                                        # Correlation de-duplication is intentionally
                                        # NOT applied during generation; it is
                                        # handled by the portfolio composer.
                                        sid = f"{sym}_{cfg.timeframe}_{st.run_id}_{len(accepted_ids)+1:04d}"
                                        accepted_ids.append(sid)
                                        new_accepted += 1
                                        persist_q.put((st, sid, spec, h, result,
                                                       corr_max, nearest))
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
                                            })

                        pending_attempts.append((
                            st.run_id, attempt, sym, cfg.timeframe, status, reason,
                            int(is_m.get("trades", 0)), int(oos_m.get("trades", 0)),
                            float(is_m.get("sharpe", 0)), float(oos_m.get("sharpe", 0)),
                            h, None,
                        ))
                        if len(pending_attempts) >= 25:
                            store.insert_attempts(pending_attempts)
                            pending_attempts = []
                        with st.lock:
                            st.current = {
                                "symbol": sym,
                                "is_sharpe": is_m.get("sharpe"),
                                "oos_sharpe": oos_m.get("sharpe"),
                                "reason": reason or None,
                            }
                    now = time.time()
                    st._last_persist = now
                    store.update_run(st.run_id, stats_json=json.dumps(st.stats()))
                    if st.stop.is_set():
                        break

            persist_q.put(None)
            persist_thread.join()
            if pending_attempts:
                store.insert_attempts(pending_attempts)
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
            rust_engine.close_all()
            if rt.clear_cache_after_run:
                clear_indicator_cache()
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            with st.lock:
                st.status = "failed"
                st.error = f"{type(exc).__name__}: {exc}"
                st.finished_at = time.time()
            store.update_run(st.run_id, status="failed", finished_at=datetime.now(),
                             error=st.error, stats_json=json.dumps(st.stats()))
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
    @staticmethod
    def _returns(daily_eq: np.ndarray, split_day: int, base: float) -> np.ndarray:
        eq = daily_eq[:split_day]
        if len(eq) == 0:
            return np.array([])
        aug = np.concatenate(([base], eq.astype(np.float64)))
        r = np.diff(aug) / np.where(aug[:-1] == 0, np.nan, aug[:-1])
        return r

    @staticmethod
    def _correlation(result: dict[str, Any], accepted: list[dict[str, Any]],
                     threshold: float, method: str, base: float) -> tuple[float | None, str | None]:
        rets = RunManager._returns(result["daily_eq"], result["split_day"], base)
        if not accepted:
            return None, None
        m = min(len(rets), min((len(a["rets"]) for a in accepted), default=len(rets)))
        if m < 30:
            return None, None
        x = np.ascontiguousarray(rets[:m], dtype=np.float64)
        mat = np.ascontiguousarray(
            np.array([a["rets"][:m] for a in accepted], dtype=np.float64))
        if _HAS_RUST_CORR:
            best, idx = _sqx_core.best_correlation(x, mat, method)
        else:
            best, idx = -2.0, -1
            for r, a in enumerate(accepted):
                y = mat[r]
                if np.std(y) == 0:
                    continue
                if method == "spearman":
                    c = float(pd.Series(x).corr(pd.Series(y), method="spearman"))
                else:
                    c = float(np.corrcoef(x, y)[0, 1])
                if np.isfinite(c) and c > best:
                    best, idx = c, r
        if idx < 0 or not np.isfinite(best):
            return None, None
        if best < -2.0 + 1e-12:
            return None, None
        return (best if best > -2.0 else None), accepted[idx]["id"]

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
            # Rank on the in-sample segment only: OOS is the holdout, so
            # scoring by it would leak it back into selection.
            "score": _score(result["metrics_is"], result["metrics_is"], spec,
                            st.config.acceptance.complexity_penalty),
            "correlation_max": corr_max,
            "nearest_id": nearest,
            "trades": len(result["trades"]),
        })


manager = RunManager()
