"""Background jobs for the Indicator Parity UI.

The comparison itself lives in ``tools/indicator_parity.py``.  This module
starts that script in a subprocess, keeps its log and structured result, and
remembers recent runs so the page can show history after a reload.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .indicators import INDICATORS
from .settings import DATA_DIR, RESULTS_DIR

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "indicator_parity.py"
PARITY_DIR = RESULTS_DIR / "parity"
HISTORY_PATH = PARITY_DIR / "ui_runs.json"
TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"}
MAX_HISTORY = 25
MAX_LOG = 12000


def _now() -> float:
    return time.time()


def _trim_log(text: str) -> str:
    if len(text) <= MAX_LOG:
        return text
    return text[-MAX_LOG:]


def _error_from_log(log: str, returncode: int | None) -> str:
    """Pick the useful error line from the script log and MT5 tail."""
    lines = [ln.strip() for ln in log.splitlines() if ln.strip()]
    # The dump EA prints a specific reason (for example no bars in the
    # window).  MT5 then adds generic tester lines after it, so search from
    # the end for the concrete message.
    for needle in ("SQX indicator dump:", "did not compile", "not found",
                   "invalid", "Traceback", "Error:", "error:"):
        for line in reversed(lines):
            if needle.lower() in line.lower():
                return line
    for line in reversed(lines):
        if line.startswith("MT5 tester finished") or line.startswith("warning:"):
            return line
    if returncode not in (0, None):
        return lines[-1] if lines else f"Comparison script exited with code {returncode}"
    return lines[-1] if lines else "Comparison script produced no result"


class IndicatorParityManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._history: list[dict[str, Any]] = []
        self._load_history()

    # ------------------------------------------------------------- history
    def _load_history(self) -> None:
        try:
            rows = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict) or not row.get("job_id"):
                continue
            if row.get("status") in ("queued", "running"):
                row["status"] = "failed"
                row["error"] = "Server restarted before this run finished."
            self._history.append(row)

    def _save_history_locked(self) -> None:
        try:
            PARITY_DIR.mkdir(parents=True, exist_ok=True)
            HISTORY_PATH.write_text(
                json.dumps(self._history[:MAX_HISTORY], indent=2, default=str),
                encoding="utf-8")
        except OSError:
            pass

    def _remember_locked(self, job: dict[str, Any]) -> None:
        stored = {**job, "log": (job.get("log") or "")[-4000:]}
        for i, row in enumerate(self._history):
            if row.get("job_id") == job["job_id"]:
                self._history[i] = stored
                break
        else:
            self._history.insert(0, stored)
        del self._history[MAX_HISTORY:]
        self._save_history_locked()

    # ------------------------------------------------------------- queries
    def list(self, limit: int = MAX_HISTORY) -> list[dict[str, Any]]:
        with self._lock:
            # Live jobs win over the saved snapshot.
            merged: list[dict[str, Any]] = []
            seen: set[str] = set()
            for job in self._jobs.values():
                merged.append(dict(job))
                seen.add(job["job_id"])
            for row in self._history:
                if row.get("job_id") not in seen:
                    merged.append(dict(row))
            merged.sort(key=lambda r: r.get("created_at") or 0, reverse=True)
            return [self._summary(j) for j in merged[:max(1, int(limit))]]

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                return dict(job)
            for row in self._history:
                if row.get("job_id") == job_id:
                    return dict(row)
            return None

    @staticmethod
    def _summary(job: dict[str, Any]) -> dict[str, Any]:
        out = dict(job)
        out.pop("result", None)
        out.pop("log", None)
        return out

    # --------------------------------------------------------------- start
    def start(self, req: dict[str, Any]) -> dict[str, Any]:
        indicator = str(req.get("indicator") or "").strip()
        if indicator not in INDICATORS:
            raise ValueError(f"Unknown indicator: {indicator!r}")
        timeframe = str(req.get("timeframe") or "").strip().upper()
        if timeframe not in TIMEFRAMES:
            raise ValueError("Timeframe must be one of: " + ", ".join(sorted(TIMEFRAMES)))
        from_date = str(req.get("from_date") or "").strip()
        to_date = str(req.get("to_date") or "").strip()
        try:
            d_from = datetime.strptime(from_date, "%Y-%m-%d").date()
            d_to = datetime.strptime(to_date, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError("Dates must be YYYY-MM-DD") from exc
        if d_from > d_to:
            raise ValueError("From date must not be after To date")
        symbol = str(req.get("symbol") or "").strip()
        csv_path = str(req.get("csv_path") or "").strip()
        if not symbol:
            raise ValueError("MT5 symbol is required")
        if csv_path and not Path(csv_path).expanduser().is_file():
            raise ValueError(f"Dump CSV not found: {csv_path}")

        job_id = uuid.uuid4().hex[:12]
        params = req.get("params") if isinstance(req.get("params"), dict) else {}
        out_csv = PARITY_DIR / f"indicator_{indicator}_{d_from}_{d_to}_{job_id}.csv"
        json_path = PARITY_DIR / f"indicator_{indicator}_{d_from}_{d_to}_{job_id}.json"
        job: dict[str, Any] = {
            "job_id": job_id,
            "status": "queued",
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "elapsed": None,
            "indicator": indicator,
            "symbol": symbol,
            "data_symbol": str(req.get("data_symbol") or "").strip(),
            "timeframe": timeframe,
            "from_date": from_date,
            "to_date": to_date,
            "params": params,
            "passed": None,
            "error": None,
            "log": "",
            "result": None,
            "comparison_csv": None,
        }
        cmd = [
            sys.executable, str(SCRIPT),
            "--indicator", indicator,
            "--symbol", symbol,
            "--timeframe", timeframe,
            "--from", from_date,
            "--to", to_date,
            "--params", json.dumps(params, ensure_ascii=False),
            "--out", str(out_csv),
            "--json-out", str(json_path),
            "--abs-tol", str(float(req.get("abs_tol") or 1e-4)),
            "--rel-tol", str(float(req.get("rel_tol") or 1e-6)),
            "--warmup-bars", str(int(req.get("warmup_bars") or 600)),
            "--model", str(int(req.get("model") if req.get("model") is not None else 1)),
            "--wait", str(int(req.get("wait") or 600)),
        ]
        if job["data_symbol"]:
            cmd += ["--data-symbol", job["data_symbol"]]
        terminal = str(req.get("terminal") or "").strip()
        if terminal:
            cmd += ["--terminal", terminal]
        if csv_path:
            cmd += ["--csv", str(Path(csv_path).expanduser())]

        with self._lock:
            self._jobs[job_id] = job
            self._remember_locked(job)
        thread = threading.Thread(target=self._run, args=(job_id, cmd, json_path),
                                  daemon=True, name=f"indicator-parity-{job_id}")
        thread.start()
        return dict(job)

    # ------------------------------------------------------------- worker
    def _append_log(self, job_id: str, line: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["log"] = _trim_log((job.get("log") or "") + line)

    def _run(self, job_id: str, cmd: list[str], json_path: Path) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["status"] = "running"
            job["started_at"] = _now()
            self._remember_locked(job)
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        error: str | None = None
        returncode: int | None = None
        try:
            try:
                json_path.unlink()
            except OSError:
                pass
            proc = subprocess.Popen(
                cmd, cwd=str(ROOT), env=env, text=True, encoding="utf-8",
                errors="replace", stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, bufsize=1)
            assert proc.stdout is not None
            for line in proc.stdout:
                self._append_log(job_id, line)
            returncode = proc.wait()
        except Exception as exc:  # noqa: BLE001 - surface any launch problem
            error = f"{type(exc).__name__}: {exc}"
            self._append_log(job_id, error + "\n")

        result: dict[str, Any] | None = None
        if json_path.is_file():
            try:
                loaded = json.loads(json_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    result = loaded
            except (OSError, ValueError) as exc:
                error = f"Could not read comparison result: {exc}"

        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["finished_at"] = _now()
            if job.get("started_at"):
                job["elapsed"] = round(job["finished_at"] - job["started_at"], 1)
            else:
                job["elapsed"] = round(job["finished_at"] - job["created_at"], 1)
            if result is not None:
                job["result"] = result
                job["passed"] = bool(result.get("passed"))
                job["comparison_csv"] = result.get("comparison_csv")
                if not job["passed"]:
                    job["error"] = None
                job["status"] = "done"
            else:
                job["status"] = "failed"
                if error is None:
                    error = _error_from_log(job.get("log") or "", returncode)
                job["error"] = error
            self._remember_locked(job)


indicator_parity_manager = IndicatorParityManager()
