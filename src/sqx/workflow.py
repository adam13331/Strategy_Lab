"""Background orchestration for the end-to-end SQX workflow.

Generation -> stress test -> (optional) MT5 build/test, repeated until the
configured number of cycles completes, the user stops it, or a step fails to
produce enough survivors (in which case generation is retried).
"""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from datetime import datetime
from typing import Any

from .runner import manager as run_manager
from .stress import default_stress_config
from .stress_runner import stress_manager
from .store import store


class WorkflowState:
    def __init__(self, workflow_id: str) -> None:
        self.workflow_id = workflow_id
        self.status = "queued"
        self.cycle = 0
        self.max_cycles = 0
        self.step = "idle"
        self.current_run_id: str | None = None
        self.current_stress_id: str | None = None
        self.current_bank_id: str | None = None
        self.accepted = 0
        self.survivors = 0
        self.min_generation_accepted = 1
        self.min_stress_survivors = 1
        self.log: list[str] = []
        self.error: str | None = None
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.stop = threading.Event()
        self.lock = threading.Lock()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            elapsed = (self.finished_at or time.time()) - self.started_at
            return {
                "workflow_id": self.workflow_id,
                "status": self.status,
                "cycle": self.cycle,
                "max_cycles": self.max_cycles,
                "step": self.step,
                "current_run_id": self.current_run_id,
                "current_stress_id": self.current_stress_id,
                "current_bank_id": self.current_bank_id,
                "accepted": self.accepted,
                "survivors": self.survivors,
                "min_generation_accepted": self.min_generation_accepted,
                "min_stress_survivors": self.min_stress_survivors,
                "log": list(self.log[-40:]),
                "error": self.error,
                "elapsed": round(elapsed, 1),
                "started_at": datetime.fromtimestamp(
                    self.started_at).astimezone().isoformat(),
            }

    def _log(self, msg: str) -> None:
        with self.lock:
            self.log.append(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")


class WorkflowManager:
    def __init__(self) -> None:
        self.active: dict[str, WorkflowState] = {}
        self.lock = threading.Lock()

    def get(self, workflow_id: str) -> WorkflowState | None:
        return self.active.get(workflow_id)

    def live(self) -> WorkflowState | None:
        with self.lock:
            for st in self.active.values():
                if st.status in ("queued", "running", "stopping"):
                    return st
            return None

    def start(self, gen_config: Any, params: dict[str, Any]) -> dict[str, Any]:
        live = self.live()
        if live is not None:
            raise ValueError("A workflow is already running; stop it first.")
        wid = uuid.uuid4().hex[:12]
        st = WorkflowState(wid)
        st.max_cycles = int(params.get("max_cycles", 1) or 0)
        st.min_generation_accepted = int(params.get("min_generation_accepted", 1))
        st.min_stress_survivors = int(params.get("min_stress_survivors", 1))
        with self.lock:
            self.active[wid] = st
        threading.Thread(target=self._run, args=(st, gen_config, params),
                         daemon=True, name=f"workflow-{wid}").start()
        return {"workflow_id": wid}

    def stop(self, workflow_id: str) -> bool:
        st = self.active.get(workflow_id)
        if not st:
            return False
        st.stop.set()
        with st.lock:
            st.status = "stopping"
        return True

    def _run(self, st: WorkflowState, gen_config: Any, params: dict[str, Any]) -> None:
        st.status = "running"
        st._log("Workflow started")
        clear_banks = bool(params.get("clear_banks", True))
        auto_rerun = bool(params.get("auto_rerun", True))
        max_cycles = st.max_cycles
        cycle = 0
        try:
            while not st.stop.is_set():
                if max_cycles > 0 and cycle >= max_cycles:
                    break
                cycle += 1
                st.cycle = cycle
                st._log(f"=== Cycle {cycle} ===")

                # --- Generation ---
                st.step = "generation"
                st._log("Starting generation run")
                try:
                    info = run_manager.start(gen_config, params.get("name"),
                                             clear_banks=clear_banks)
                except Exception as exc:  # noqa: BLE001
                    st._log(f"Generation start failed: {exc}")
                    st.error = str(exc)
                    break
                run_id = info["run_id"]
                st.current_run_id = run_id
                while not st.stop.is_set():
                    rs = run_manager.get(run_id)
                    if rs is None:
                        break
                    snap = rs.snapshot()
                    if snap["status"] not in ("queued", "running", "stopping"):
                        break
                    time.sleep(2)
                rs = run_manager.get(run_id)
                accepted = rs.accepted if rs else 0
                st.accepted = accepted
                st._log(f"Generation finished: {accepted} accepted")
                if accepted < st.min_generation_accepted:
                    st._log("Not enough accepted strategies")
                    if auto_rerun and not st.stop.is_set():
                        st._log("Retrying generation")
                        continue
                    break

                # --- Stress test ---
                st.step = "stress"
                st._log("Starting stress pipeline")
                from .stress import StressConfig, default_stress_config
                stress_cfg = default_stress_config(run_id)
                stress_cfg.parameter.rounds = int(params.get("parameter_rounds", 30))
                stress_cfg.shuffle.rounds = int(params.get("shuffle_rounds", 2000))
                stress_cfg.monte_carlo.rounds = int(params.get("mc_rounds", 500))
                stress_cfg.bank_name = params.get("bank_name")
                try:
                    sinfo = stress_manager.start(
                        stress_cfg, params.get("name"), clear_banks=clear_banks)
                except Exception as exc:  # noqa: BLE001
                    st._log(f"Stress start failed: {exc}")
                    st.error = str(exc)
                    break
                stress_id = sinfo["stress_id"]
                st.current_stress_id = stress_id
                while not st.stop.is_set():
                    ss = stress_manager.get(stress_id)
                    if ss is None:
                        break
                    snap = ss.snapshot()
                    if snap["status"] not in ("queued", "running", "stopping"):
                        break
                    time.sleep(2)
                ss = stress_manager.get(stress_id)
                survivors = ss.survivors if ss else 0
                bank_id = ss.bank_id if ss else None
                st.survivors = survivors
                st.current_bank_id = bank_id
                st._log(f"Stress finished: {survivors} survivors")
                if survivors < st.min_stress_survivors:
                    st._log("Not enough stress survivors")
                    if auto_rerun and not st.stop.is_set():
                        st._log("Retrying generation")
                        continue
                    break

                # --- MT5 (optional) ---
                folder = (params.get("mt5_folder") or "").strip()
                if folder and bank_id:
                    st.step = "mt5"
                    st._log("Running MT5 build")
                    try:
                        from .mt5 import export_strategies, run_in_tester
                        rows = store.list_bank_strategies(bank_id, limit=1000)
                        sids = [r["strategy_id"] for r in rows]
                        if sids:
                            export_strategies(folder, bank_id, sids)
                            st._log(f"Built {len(sids)} EAs")
                            if params.get("mt5_run_tester"):
                                sym = params.get("mt5_symbol") or ""
                                run_in_tester(
                                    folder, bank_id, sids[0], sym,
                                    params.get("mt5_from", ""), params.get("mt5_to", ""),
                                    int(params.get("mt5_deposit", 10000)),
                                    int(params.get("mt5_leverage", 100)),
                                    int(params.get("mt5_model", 1)), True)
                                st._log("MT5 tester launched")
                    except Exception as exc:  # noqa: BLE001
                        st._log(f"MT5 step failed: {exc}")

                if max_cycles > 0 and cycle >= max_cycles:
                    st._log("Reached max cycles")
                    break
                if not auto_rerun:
                    st._log("Auto-rerun disabled; stopping")
                    break

            st._log("Workflow finished")
            st.status = "stopped" if st.stop.is_set() else "completed"
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            st.error = f"{type(exc).__name__}: {exc}"
            st.status = "failed"
            st._log(f"Workflow failed: {st.error}")
        finally:
            st.finished_at = time.time()
            with st.lock:
                st.step = "done"


workflow_manager = WorkflowManager()
