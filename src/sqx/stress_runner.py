"""Background orchestration for the sequential five-stage stress pipeline."""

from __future__ import annotations

import json
import numpy as np
import shutil
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from .engine import Context, load_context
from .settings import bank_dir, m1_path, result_dir, tf_path
from .store import store
from .stress import (
    STAGES, STAGE_LABELS, StressConfig, _baseline, merge_stage_metrics,
    run_parameter_stage, run_price_cost_stage, run_shuffle_stage,
    run_monte_carlo_stage, run_cross_market_stage, run_skip_trades_stage,
    run_block_randomize_stage, run_degrade_execution_stage,
    run_start_bar_stage, run_spread_slippage_stage,
)


class StressState:
    def __init__(self, stress_id: str, config: StressConfig) -> None:
        self.stress_id = stress_id
        self.config = config
        self.status = "queued"
        self.strategies_total = 0
        self.strategies_done = 0
        self.survivors = 0
        self.tests_requested = 0
        self.tests_run = 0
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.error: str | None = None
        self.bank_id: str | None = None
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.current: dict[str, Any] | None = None
        self.recent: list[dict[str, Any]] = []

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            elapsed = (self.finished_at or time.time()) - self.started_at
            return {
                "stress_id": self.stress_id,
                "source_run_id": self.config.source_run_id,
                "status": self.status,
                "strategies_total": self.strategies_total,
                "strategies_done": self.strategies_done,
                "survivors": self.survivors,
                "tests_requested": self.tests_requested,
                "tests_run": self.tests_run,
                "stages_requested": len(self.config.enabled_stages()),
                "elapsed": round(elapsed, 1),
                "throughput": round(self.tests_run / elapsed, 2)
                if elapsed > 0 else 0,
                "current": self.current,
                "recent": list(self.recent[-20:]),
                "bank_id": self.bank_id,
                "error": self.error,
                "started_at": datetime.fromtimestamp(
                    self.started_at).astimezone().isoformat(),
            }

    def stats(self) -> dict[str, Any]:
        s = self.snapshot()
        s.pop("recent", None)
        return s


def run_stage_for(key: str, prepared: dict[str, Any], stage_cfg: Any,
                  cfg: StressConfig, pool=None, progress=None,
                  stop_event=None) -> dict[str, Any]:
    """Run one stage for one prepared strategy.

    ``prepared`` is a row of the runner's prepared list: spec, context,
    alternates and the baseline (``base``).  Every stage in ``STAGES`` must be
    handled here; the pipeline dispatches them all.
    """
    if key == "parameter_sensitivity":
        return run_parameter_stage(
            prepared["spec"], prepared["ctx"], prepared["base"]["metrics_all"],
            stage_cfg, cfg, pool, progress, stop_event)
    if key == "price_cost_sensitivity":
        return run_price_cost_stage(
            prepared["spec"], prepared["ctx"], prepared["base"]["metrics_all"],
            stage_cfg, cfg, pool, progress, stop_event)
    if key == "trade_shuffling":
        return run_shuffle_stage(
            prepared["base"], stage_cfg, cfg, progress, stop_event)
    if key == "monte_carlo":
        return run_monte_carlo_stage(
            prepared["spec"], prepared["ctx"], prepared["base"]["metrics_all"],
            stage_cfg, cfg, pool, progress, stop_event)
    if key == "cross_market_validation":
        return run_cross_market_stage(
            prepared["spec"], prepared["alternates"], stage_cfg, cfg, pool,
            progress, stop_event)
    # Optional retest/manipulation stages: they work on the baseline trade list
    # or re-run the engine, never on another stage's output.
    if key == "trade_skipping":
        return run_skip_trades_stage(
            prepared["base"], stage_cfg, cfg, progress, stop_event)
    if key == "block_randomization":
        return run_block_randomize_stage(
            prepared["base"], stage_cfg, cfg, progress, stop_event)
    if key == "execution_degradation":
        return run_degrade_execution_stage(
            prepared["base"], stage_cfg, cfg, progress, stop_event)
    if key == "starting_bar":
        return run_start_bar_stage(
            prepared["spec"], prepared["ctx"],
            prepared["base"]["metrics_all"], stage_cfg, cfg, pool,
            progress, stop_event)
    if key == "spread_slippage":
        return run_spread_slippage_stage(
            prepared["spec"], prepared["ctx"], stage_cfg, cfg, pool,
            progress, stop_event)
    raise ValueError(f"Unknown stress stage: {key}")


def planned_tests(cfg: StressConfig, alternates: int) -> int:
    total = 0
    if cfg.parameter.enabled:
        total += cfg.parameter.rounds
    if cfg.price_cost.enabled:
        total += cfg.price_cost.rounds * 2
    if cfg.shuffle.enabled:
        total += cfg.shuffle.rounds
    if cfg.monte_carlo.enabled:
        total += cfg.monte_carlo.rounds
    if cfg.cross_market.enabled:
        total += alternates
    # The optional retest/manipulation stages count too, or the progress rail
    # reports a target the run then overruns.
    if cfg.skip_trades.enabled:
        total += cfg.skip_trades.rounds
    if cfg.block_randomize.enabled:
        total += cfg.block_randomize.rounds
    if cfg.degrade_execution.enabled:
        total += cfg.degrade_execution.rounds
    if cfg.start_bar.enabled:
        total += cfg.start_bar.rounds
    if cfg.spread_slippage.enabled:
        total += cfg.spread_slippage.rounds
    return total


def _find_strategy(strategy_id: str) -> dict[str, Any] | None:
    """A strategy by id, whether it is still in its run or already banked."""
    rec = store.get_strategy(strategy_id)
    if rec:
        return rec
    for bank in store.list_banks():
        row = store.get_bank_strategy(bank["bank_id"], strategy_id)
        if row:
            return row
    return None


def _resolve_rows(config: StressConfig) -> list[dict[str, Any]]:
    """The strategies this stress run tests.

    An explicit ``strategy_ids`` selection wins and may name any strategy, from
    any run or bank: that is how a single strategy found by hand goes through
    the same five stages after the bulk generation has finished. Without a
    selection the run's whole accepted set is tested, as before.
    """
    if config.strategy_ids:
        rows: list[dict[str, Any]] = []
        for strategy_id in config.strategy_ids:
            rec = _find_strategy(strategy_id)
            if not rec:
                raise ValueError(f"Strategy not found: {strategy_id}")
            rows.append({
                "strategy_id": strategy_id,
                "symbol": rec.get("symbol", ""),
                "timeframe": rec.get("timeframe", ""),
                "run_id": rec.get("run_id", "") or "",
            })
        return rows
    if not config.source_run_id:
        raise ValueError("Select strategies to test, or a source run")
    if not store.get_run(config.source_run_id):
        raise ValueError("Source run not found")
    return store.list_strategies(config.source_run_id, limit=5000)


class StressManager:
    def __init__(self) -> None:
        self.active: dict[str, StressState] = {}
        self.lock = threading.Lock()

    def get(self, stress_id: str) -> StressState | None:
        return self.active.get(stress_id)

    def start(self, config: StressConfig, name: str | None = None,
              clear_banks: bool = False) -> dict[str, Any]:
        rows = _resolve_rows(config)
        if not rows:
            raise ValueError("Nothing to test: the source run has no accepted strategies")
        if not config.enabled_stages():
            raise ValueError("Enable at least one pipeline stage")
        if config.strategy_ids and not config.source_run_id:
            derived = rows[0].get("run_id") or ""
            if derived:
                config = config.model_copy(update={"source_run_id": derived})

        configured = config.cross_market.alternate_symbols
        alternate_count = (len(configured) if configured else
                           max(0, len(store.symbols()) - 1))
        # Replacing earlier banks is opt-in: it is destructive, and a
        # hand-picked selection must never delete another pipeline's output.
        deleted_banks = 0
        if clear_banks and not config.strategy_ids:
            deleted_banks = store.delete_banks(
                group="stress_testing", source_run_id=config.source_run_id)
        stress_id = uuid.uuid4().hex[:12]
        if name:
            stress_name = name
        elif config.strategy_ids:
            stress_name = (f"Manual stress {rows[0]['strategy_id']}" if len(rows) == 1
                           else f"Manual stress {len(rows)} strategies")
        else:
            stress_name = f"Stress pipeline {config.source_run_id}"
        store.create_stress(stress_id, stress_name, config.source_run_id,
                            config.model_dump())
        st = StressState(stress_id, config)
        st.name = stress_name
        st.strategies_total = len(rows)
        st.tests_requested = len(rows) * planned_tests(config, alternate_count)
        with self.lock:
            self.active[stress_id] = st
        threading.Thread(target=self._run, args=(st, rows), daemon=True,
                         name=f"stress-{stress_id}").start()
        try:
            from .notifications import stress_started
            stress_started(stress_id, stress_name, len(rows), st.tests_requested)
        except Exception:  # noqa: BLE001
            pass
        return {"stress_id": stress_id, "name": stress_name,
                "strategies": len(rows),
                "deleted_banks": deleted_banks,
                "tests_requested": st.tests_requested}

    def stop(self, stress_id: str) -> bool:
        st = self.active.get(stress_id)
        if not st:
            return False
        st.stop.set()
        with st.lock:
            st.status = "stopping"
            if st.current:
                st.current = {**st.current, "stopping": True}
        return True

    # ------------------------------------------------------------------ worker
    def _alternates(self, cfg: StressConfig, primary: str, timeframe: str,
                    oos_pct: int, session: dict[str, Any],
                    cache: dict[tuple[str, str], Context]
                    ) -> list[tuple[str, Context]]:
        wanted = cfg.cross_market.alternate_symbols
        if wanted:
            symbols = list(wanted)
        else:
            symbols = [s["symbol"] for s in store.symbols()
                       if s["symbol"] != primary]
        out: list[tuple[str, Context]] = []
        for symbol in symbols:
            if symbol == primary:
                continue
            path = m1_path(symbol) if timeframe == "M1" else tf_path(
                symbol, timeframe)
            if not path.exists():
                continue
            key = (symbol, timeframe)
            if key not in cache:
                cache[key] = load_context(symbol, timeframe, oos_pct, session)
            out.append((symbol, cache[key]))
        return out

    def _run(self, st: StressState, rows: list[dict[str, Any]]) -> None:
        cfg = st.config
        store.update_stress(st.stress_id, status="running",
                            started_at=datetime.now())
        with st.lock:
            st.status = "running"
        try:
            source = store.get_run(cfg.source_run_id) or {}
            src_cfg = source.get("config") or {}
            # A hand-picked strategy can come from a run that no longer exists;
            # its own timeframe is then the only source of truth.
            own_timeframes = {str(r.get("timeframe") or "").upper() for r in rows} - {""}
            timeframe = (src_cfg.get("timeframe")
                         or (own_timeframes.pop() if len(own_timeframes) == 1 else "H4"))
            oos_pct = int(src_cfg.get("oos_pct", 40))
            session = src_cfg.get("session") or {}
            contexts: dict[tuple[str, str], Context] = {}
            from .runtime import load_runtime
            workers = load_runtime().effective_workers()
            bank_id = None

            enabled = cfg.enabled_stages()

            # Contexts are large and shared, so they are loaded once per
            # (symbol, timeframe) before the pool starts; the baselines are one
            # backtest per strategy and run in parallel.
            tasks: list[tuple[dict[str, Any], str, dict[str, Any], Any, list]] = []
            for row in rows:
                sid = row["strategy_id"]
                spec_rec = _find_strategy(sid)
                if not spec_rec:
                    continue
                spec = spec_rec.get("spec") or {}
                symbol = row.get("symbol") or spec.get("symbol", "")
                key = (symbol, timeframe)
                if key not in contexts:
                    contexts[key] = load_context(
                        symbol, timeframe, oos_pct, session)
                alternates = self._alternates(
                    cfg, symbol, timeframe, oos_pct, session, contexts)
                tasks.append((row, sid, spec, contexts[key], alternates))

            def prepare_one(task):
                row, sid, spec, ctx, alternates = task
                if st.stop.is_set():
                    return None
                baseline = _baseline(spec, ctx)
                base = {
                    "metrics_all": baseline["metrics_all"],
                    "sharpe": float(baseline["metrics_all"]["sharpe"]),
                    "profit_factor": float(
                        baseline["metrics_all"]["profit_factor"]),
                    "_pnls": np.asarray(
                        [t["pnl"] for t in baseline["trades"]],
                        dtype=np.float64),
                    "_balance": float(
                        spec.get("risk", {}).get("balance", 10000.0)),
                }
                return {
                    "row": row, "sid": sid, "spec": spec,
                    "symbol": row.get("symbol") or spec.get("symbol", ""),
                    "ctx": ctx, "alternates": alternates, "base": base,
                }

            prepared: list[dict[str, Any]] = []
            if not st.stop.is_set():
                with st.lock:
                    st.current = {"phase": "preparing", "done": 0,
                                  "total": len(tasks)}
                with ThreadPoolExecutor(max_workers=workers) as prep_pool:
                    for i, item in enumerate(prep_pool.map(prepare_one, tasks), 1):
                        with st.lock:
                            st.current = {"phase": "preparing", "done": i,
                                          "total": len(tasks)}
                        if item is not None:
                            prepared.append(item)

            st.strategies_total = len(prepared)
            with st.lock:
                st.strategies_total = len(prepared)

            # Stage runner dispatch.  ``run_stage_for`` is module level so a
            # test can prove that every stage in ``STAGES`` has a runner;
            # leaving one out made enabling an optional stage crash the run
            # with a bare ``ValueError(key)``.
            def runner_for(key, p, pool, progress, stop_event):
                return run_stage_for(key, p, cfg.stage_config(key), cfg, pool,
                                     progress, stop_event)

            def blank_stage(key: str, status: str) -> dict[str, Any]:
                return {
                    "stage": key,
                    "label": STAGE_LABELS.get(key, key),
                    "status": status, "passed": False,
                    "tests_requested": 0, "tests_run": 0,
                    "checks": [], "checks_passed": 0,
                    "checks_total": 0, "pass_rate": 0.0,
                    "metrics": {}, "extra": {},
                }

            stages_by_sid: dict[str, dict[str, Any]] = {
                p["sid"]: {} for p in prepared}
            completed = 0
            survivor_set: set[str] = set()
            persist_lock = threading.Lock()

            def make_progress(strategy_id: str):
                def progress(stage_key: str, n: int) -> None:
                    with st.lock:
                        st.tests_run += int(n)
                        cur = (dict(st.current)
                               if st.current
                               and st.current.get("strategy_id") == strategy_id
                               else {"strategy_id": strategy_id})
                        if cur.get("stage") != stage_key:
                            cur["stage"] = stage_key
                            cur["stage_index"] = STAGES.index(stage_key) + 1
                            cur["stage_tests_run"] = 0
                            cur["stage_tests_requested"] = 0
                        cur["stage_tests_run"] = int(
                            cur.get("stage_tests_run", 0)) + int(n)
                        st.current = cur
                return progress

            def run_one(p: dict[str, Any]) -> None:
                nonlocal completed
                sid = p["sid"]
                row = p["row"]
                stages = stages_by_sid[sid]
                progress_cb = make_progress(sid)
                # Every selected strategy runs every enabled stage, even after
                # a failed stage, so the verdict table gives the full picture.
                for stage_index, stage_key in enumerate(STAGES):
                    if stage_key not in enabled:
                        stages[stage_key] = blank_stage(stage_key, "skipped")
                        continue
                    if st.stop.is_set():
                        for later in STAGES[stage_index:]:
                            stages[later] = blank_stage(
                                later, "skipped" if later not in enabled
                                else "stopped")
                        break
                    with st.lock:
                        st.current = {
                            "strategy_id": sid, "stage": stage_key,
                            "stage_index": STAGES.index(stage_key) + 1,
                            "stage_tests_run": 0,
                            "stage_tests_requested": 0,
                            "stages_done": completed,
                            "tests_requested": planned_tests(
                                cfg, len(p["alternates"])),
                        }
                    result_stage = runner_for(
                        stage_key, p, pool, progress_cb, st.stop)
                    stages[stage_key] = result_stage
                for key in STAGES:
                    if key not in stages:
                        stages[key] = blank_stage(
                            key, "skipped" if key not in enabled
                            else "not_run")
                passed = bool(enabled) and all(
                    stages[k].get("passed") for k in enabled)
                total_run = sum(int(s.get("tests_run", 0))
                                for s in stages.values())
                checks_total = sum(int(s.get("checks_total", 0))
                                   for s in stages.values())
                checks_passed = sum(int(s.get("checks_passed", 0))
                                    for s in stages.values())
                pass_rate = (round(checks_passed / checks_total, 4)
                             if checks_total else 0.0)
                with st.lock:
                    completed += 1
                    if passed:
                        survivor_set.add(sid)
                    st.strategies_done = completed
                    st.survivors = len(survivor_set)
                    st.recent.append({
                        "strategy_id": sid,
                        "survival": passed,
                        "pass_rate": pass_rate,
                        "tests_run": total_run,
                        "is_sharpe": (row.get("metrics_is") or {})
                        .get("sharpe"),
                        "oos_sharpe": (row.get("metrics_oos") or {})
                        .get("sharpe"),
                        "stages": {
                            k: {"status": v.get("status"),
                                "passed": v.get("passed")}
                            for k, v in stages.items()
                        },
                    })
                    if (st.current
                            and st.current.get("strategy_id") == sid):
                        st.current = None
                with persist_lock:
                    store.update_stress(
                        st.stress_id,
                        stats_json=json.dumps(st.stats()))

            strategy_workers = max(1, min(workers, max(1, len(prepared))))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                if prepared:
                    with ThreadPoolExecutor(
                            max_workers=strategy_workers) as strategy_pool:
                        futures = [strategy_pool.submit(run_one, p)
                                   for p in prepared]
                        for fut in futures:
                            fut.result()
            st.strategies_total = len(prepared)
            with st.lock:
                st.strategies_total = len(prepared)
                st.survivors = len(survivor_set)

            # Fill stages for strategies that never entered (if any) and
            # disabled stages for all.
            for p in prepared:
                sid = p["sid"]
                for key in STAGES:
                    if key not in stages_by_sid[sid]:
                        if key in enabled:
                            stages_by_sid[sid][key] = {
                                "stage": key,
                                "label": STAGE_LABELS.get(key, key),
                                "status": "not_run", "passed": False,
                                "tests_requested": 0, "tests_run": 0,
                                "checks": [], "checks_passed": 0,
                                "checks_total": 0, "pass_rate": 0.0,
                                "metrics": {}, "extra": {},
                            }
                        else:
                            stages_by_sid[sid][key] = {
                                "stage": key,
                                "label": STAGE_LABELS.get(key, key),
                                "status": "skipped", "passed": False,
                                "tests_requested": 0, "tests_run": 0,
                                "checks": [], "checks_passed": 0,
                                "checks_total": 0, "pass_rate": 0.0,
                                "metrics": {}, "extra": {},
                            }
                    # disabled stages already skipped? ensure disabled -> skipped
                    if key not in enabled:
                        stages_by_sid[sid][key]["status"] = "skipped"

            # Insert stress results.
            for p in prepared:
                sid = p["sid"]
                row = p["row"]
                stages = stages_by_sid[sid]
                survival = sid in survivor_set
                total_run = sum(int(s.get("tests_run", 0))
                                for s in stages.values())
                metrics = merge_stage_metrics(stages) if any(
                    s.get("metrics") for s in stages.values()) else {}
                pass_rate = 0.0
                checks_total = sum(int(s.get("checks_total", 0))
                                  for s in stages.values())
                checks_passed = sum(int(s.get("checks_passed", 0))
                                   for s in stages.values())
                if checks_total:
                    pass_rate = round(checks_passed / checks_total, 4)
                record = {
                    "stress_id": st.stress_id,
                    "strategy_id": sid,
                    "survival": survival,
                    "stages": stages,
                    "tests_requested": planned_tests(
                        cfg, len(p["alternates"])),
                    "tests_run": total_run,
                    "pass_rate": pass_rate,
                    "metrics": metrics,
                }
                store.insert_stress_result(record)

                if survival:
                    with st.lock:
                        if st.current is None:
                            pass
                    # bank handled below

            # Bank survivors.
            survivors = len(survivor_set)
            if survivor_set:
                if bank_id is None:
                    bank_id = self._create_bank(st, cfg)
                for p in prepared:
                    if p["sid"] not in survivor_set:
                        continue
                    stages = stages_by_sid[p["sid"]]
                    metrics = merge_stage_metrics(stages) if any(
                        s.get("metrics") for s in stages.values()) else {}
                    self._bank_strategy(
                        bank_id, p["row"], p["spec"], stages, metrics)
                with st.lock:
                    st.survivors = survivors
                st.strategies_done = len(prepared)
                with st.lock:
                    st.strategies_done = len(prepared)
                    st.survivors = survivors
                    st.current = None

            final = "completed" if not st.stop.is_set() else "stopped"
            if (not st.stop.is_set()
                    and st.strategies_done < st.strategies_total):
                final = "stopped"
            with st.lock:
                st.status = final
                st.finished_at = time.time()
                st.current = None
            store.update_stress(st.stress_id, status=final,
                                finished_at=datetime.now(),
                                stats_json=json.dumps(st.stats()),
                                bank_id=bank_id)
            try:
                from .notifications import stress_finished
                stress_finished(
                    st.stress_id, getattr(st, "name", st.stress_id), final,
                    st.strategies_done, st.strategies_total, st.survivors,
                    st.tests_run)
            except Exception:  # noqa: BLE001
                pass
            self._clear_cache_if_configured()
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            with st.lock:
                st.status = "failed"
                st.error = f"{type(exc).__name__}: {exc}"
                st.finished_at = time.time()
            store.update_stress(st.stress_id, status="failed",
                                finished_at=datetime.now(), error=st.error,
                                stats_json=json.dumps(st.stats()))
            try:
                from .notifications import stress_finished
                stress_finished(
                    st.stress_id, getattr(st, "name", st.stress_id), "failed",
                    st.strategies_done, st.strategies_total, st.survivors,
                    st.tests_run, st.error)
            except Exception:  # noqa: BLE001
                pass

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _clear_cache_if_configured() -> None:
        try:
            from .runtime import load_runtime
            from .engine import clear_indicator_cache
            if load_runtime().clear_cache_after_run:
                clear_indicator_cache()
        except Exception:  # noqa: BLE001
            pass

    def _create_bank(self, st: StressState, cfg: StressConfig) -> str:
        bank_id = "bank_" + uuid.uuid4().hex[:8]
        name = cfg.bank_name or (
            f"Stress survivors of {cfg.source_run_id}" if cfg.source_run_id
            else f"Stress survivors ({st.strategies_total} picked)")
        store.create_bank(bank_id, name, cfg.source_run_id, st.stress_id,
                          cfg.model_dump(), group="stress_testing")
        bank_dir(bank_id)
        with st.lock:
            st.bank_id = bank_id
        return bank_id

    def _bank_strategy(self, bank_id: str, row: dict[str, Any],
                       spec: dict[str, Any], stages: dict[str, Any],
                       metrics: dict[str, Any]) -> None:
        sid = row["strategy_id"]
        source = result_dir(row["run_id"])
        target = bank_dir(bank_id)
        for suffix in ("equity", "trades"):
            src = source / f"{sid}_{suffix}.parquet"
            if src.exists():
                shutil.copy2(src, target / f"{sid}_{suffix}.parquet")
        (target / f"{sid}_spec.json").write_text(json.dumps(spec, indent=2))
        store.add_bank_strategy(bank_id, {
            "strategy_id": sid,
            "source_run_id": row["run_id"],
            "spec": spec,
            "symbol": row.get("symbol") or spec.get("symbol"),
            "timeframe": row.get("timeframe") or spec.get("timeframe"),
            "direction": row.get("direction") or spec.get("direction"),
            "metrics_is": row.get("metrics_is", {}),
            "metrics_oos": row.get("metrics_oos", {}),
            "metrics_all": metrics,
            "score": row.get("score", 0.0),
        })


stress_manager = StressManager()
