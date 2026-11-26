"""Preparing a strategy-tester run and following the terminal launch."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..mql5_ea import TF_ENUM, build_ea
from ..store import store
from .compile import _file_stem, compile_ea, journal_name
from .paths import _cfg_path, _needs_win_paths, _win_path
from .terminal import check_terminal

# Finer values of the ENUM_TIMEFRAMES members, for .set files.
TF_ENUM_VALUE = {
    "M1": 1, "M5": 5, "M15": 15, "M30": 30,
    "H1": 16385, "H4": 16388, "D1": 16408, "W1": 32769, "MN1": 49153,
}

__all__ = [
    "TF_ENUM_VALUE",
    "_LAUNCHES",
    "_LAUNCH_LOCK",
    "_mt5_date",
    "_launch_terminal",
    "_watch_launch",
    "launch_status",
    "_log_text",
    "_newest_log",
    "_ACCOUNT_HINT",
    "_journal_dirs",
    "_journal_offsets",
    "_journal_since",
    "_tester_start_failure",
    "run_in_tester",
]

# Finer values of the ENUM_TIMEFRAMES members, for .set files.
TF_ENUM_VALUE = {
    "M1": 1, "M5": 5, "M15": 15, "M30": 30,
    "H1": 16385, "H4": 16388, "D1": 16408, "W1": 32769, "MN1": 49153,
}

# Every launch gets an id so the UI can poll the 30-second "did the tester
# start?" check instead of holding the HTTP request open for it.
_LAUNCHES: dict[str, dict[str, Any]] = {}
_LAUNCH_LOCK = threading.Lock()


def _mt5_date(value: str, default: date) -> str:
    text = (value or "").strip()
    if not text:
        d = default
    else:
        try:
            d = datetime.strptime(text.replace(".", "-"), "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError(f"Invalid date: {value}") from exc
    return d.strftime("%Y.%m.%d")


def _launch_terminal(terminal_path: str | None, ini_path: Path,
                     windows: bool, strategy_id: str,
                     launch_id: str) -> dict[str, Any]:
    if not terminal_path:
        return {"launched": False, "pid": None,
                "note": "Terminal executable not found in the folder"}
    with _LAUNCH_LOCK:
        prior = next((r["proc"] for r in _LAUNCHES.values()
                      if r.get("proc") is not None
                      and r["proc"].poll() is None), None)
    if prior is not None:
        return {"launched": False, "pid": prior.pid,
                "note": "A terminal started from here is still running. Close it "
                        "before launching another tester run."}
    exe = Path(terminal_path)
    arg = "/config:" + _cfg_path(ini_path, windows)
    if os.name == "nt" or exe.suffix.lower() != ".exe":
        cmd = [str(exe), arg]
    else:
        wine = shutil.which("wine64") or shutil.which("wine")
        if not wine:
            return {"launched": False, "pid": None,
                    "note": "This is a Windows terminal and Wine is not installed, "
                            "so it cannot be started from here. Open the generated "
                            "config in MetaTrader manually."}
        cmd = [wine, str(exe), arg]
    try:
        proc = subprocess.Popen(cmd, cwd=str(exe.parent),
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    except OSError as exc:
        return {"launched": False, "pid": None,
                "note": f"{type(exc).__name__}: {exc}"}
    with _LAUNCH_LOCK:
        _LAUNCHES[launch_id] = {"launch_id": launch_id, "proc": proc,
                                "strategy_id": strategy_id, "pid": proc.pid,
                                "status": "starting", "error": None,
                                "exit_code": None, "note": None}
    return {"launched": True, "pid": proc.pid,
            "note": "Terminal started with the tester config. The report is "
                    "written next to the config file when the run finishes.",
            "_proc": proc}


def _watch_launch(launch_id: str, mql5: Path, proc: subprocess.Popen,
                  seen: dict[str, int]) -> None:
    """Wait for the tester to actually start, then record the outcome."""
    try:
        error = _tester_start_failure(mql5, proc, seen)
    except Exception as exc:  # noqa: BLE001 - a watcher must never crash
        error = f"{type(exc).__name__}: {exc}"
    with _LAUNCH_LOCK:
        rec = _LAUNCHES.get(launch_id)
        if rec is None:
            return
        if error is not None:
            rec["status"] = "failed"
            rec["error"] = error
        else:
            rec["status"] = "running"


def launch_status(launch_id: str) -> dict[str, Any]:
    """How a tester launch went: starting -> running | failed | exited."""
    with _LAUNCH_LOCK:
        rec = _LAUNCHES.get(launch_id)
        if rec is None:
            raise ValueError(f"Unknown tester launch: {launch_id}")
        proc = rec.get("proc")
        if proc is not None and rec.get("status") in ("running", "starting"):
            code = proc.poll()
            if code is not None:
                rec["status"] = "running" if code == 0 else "exited"
                rec["exit_code"] = code
        return {k: v for k, v in rec.items() if k != "proc"}


def _log_text(path: Path) -> str:
    """MT5 journals are UTF-16LE with a BOM; fall back to UTF-8."""
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    try:
        return raw.decode("utf-16")
    except UnicodeError:
        return raw.decode("utf-8", errors="ignore")


def _newest_log(folder: Path) -> Path | None:
    try:
        files = [p for p in folder.iterdir() if p.suffix.lower() == ".log"]
    except OSError:
        return None
    if not files:
        return None
    try:
        return max(files, key=lambda p: p.stat().st_mtime)
    except OSError:
        return None


_ACCOUNT_HINT = (
    "MetaTrader refused to start the tester: the terminal has no trading "
    "account logged in. Enter the account login, server and password below (the "
    "tester needs an account even for history that is already on disk), or open "
    "the terminal once and log in, then start the test again.")

def _journal_dirs(mql5: Path) -> list[Path]:
    """Terminal journal and tester journal, in that order."""
    data_dir = mql5.parent
    return [data_dir / "logs", data_dir / "Tester" / "logs"]


def _journal_offsets(mql5: Path) -> dict[Path, int]:
    """Byte position of every journal that exists before a launch."""
    out: dict[Path, int] = {}
    for folder in _journal_dirs(mql5):
        path = _newest_log(folder)
        if path is not None:
            try:
                out[path] = path.stat().st_size
            except OSError:
                pass
    return out


def _journal_since(mql5: Path, seen: dict[Path, int]) -> str:
    """Journal text written after `seen` was taken (UTF-16 safe)."""
    chunks: list[str] = []
    for folder in _journal_dirs(mql5):
        path = _newest_log(folder)
        if path is None:
            continue
        try:
            size = path.stat().st_size
            start = seen.get(path, 0)
            if start > size:
                start = 0
            elif start % 2:
                start += 1
            raw = path.read_bytes()[start:] if size > start else b""
        except OSError:
            continue
        seen[path] = size
        if not raw:
            continue
        try:
            chunks.append(raw.decode("utf-16"))
        except UnicodeError:
            chunks.append(raw.decode("utf-8", errors="ignore"))
    return "".join(chunks)


def _tester_start_failure(mql5: Path, proc: subprocess.Popen,
                          seen: dict[Path, int],
                          seconds: float = 30.0) -> str | None:
    """Explain why a `/config:` tester launch died before the test began.

    MT5 exits immediately when it refuses to run the tester, and
    `ShutdownTerminal=1` turns that into a terminal that opens and closes with
    no backtest. The reason is only in the journals, so the launch is not
    reported as started until either the test survives the watch window or the
    journal explains the refusal.
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        text = _journal_since(mql5, seen)
        reason = ""
        for line in text.splitlines():
            low = line.lower()
            if "account is not specified" in low:
                return _ACCOUNT_HINT
            if "tester didn't start" in low or "shutdown with -" in low:
                reason = line.split("\t")[-1].strip() or reason
        if reason:
            return f"MetaTrader closed before the test started: {reason}"
        if proc.poll() is not None:
            tail = _journal_since(mql5, seen)
            for line in tail.splitlines():
                if "account is not specified" in line.lower():
                    return _ACCOUNT_HINT
            return ("MetaTrader closed before the test started. Check the "
                    "terminal journal (Logs) and the tester journal "
                    "(Tester/Logs) for the reason.")
        time.sleep(0.5)
    return None


def run_in_tester(raw_path: str, bank_id: str, strategy_id: str, symbol: str,
                  from_date: str = "", to_date: str = "",
                  deposit: float = 10000, leverage: str = "1:30",
                  model: int = 1, launch: bool = True,
                  login: str = "", password: str = "",
                  server: str = "") -> dict[str, Any]:
    """Prepare (and optionally start) a strategy-tester run for one strategy.

    The timeframe always comes from the strategy itself; only the symbol is a
    user choice (normally picked from the terminal's known symbols). Login
    details are optional: they are written to the config's `[Common]` section so
    a terminal that has no account logged in can still run the tester.
    """
    symbol = (symbol or "").strip()
    if not symbol:
        raise ValueError("Choose the symbol to test on")
    model = int(model)
    if model not in (0, 1, 2, 3, 4):
        raise ValueError(
            "Backtest quality must be 0 (every tick), 1 (1 minute OHLC), "
            "2 (open prices), 3 (math) or 4 (real ticks)")

    chk = check_terminal(raw_path)
    if not chk["mql5"]["ok"]:
        raise ValueError("The MQL5 data folder was not found; check the folder first")
    rec = store.get_bank_strategy(bank_id, strategy_id)
    if not rec:
        raise ValueError("Strategy not found in this bank")
    spec = rec.get("spec") or {}
    timeframe = (rec.get("timeframe") or spec.get("timeframe") or "").strip().upper()
    if timeframe not in TF_ENUM:
        raise ValueError(
            f"Strategy {strategy_id} has no usable timeframe, so it cannot be tested")

    mql5 = Path(chk["mql5"]["path"])
    stem = _file_stem(strategy_id)
    experts_dir = mql5 / "Experts" / "SQX"
    source = experts_dir / f"{stem}.mq5"
    if not source.exists():
        experts_dir.mkdir(parents=True, exist_ok=True)
        source.write_text(build_ea(spec, strategy_id,
                                   indicator_dir=chk["indicators"].get("folder") or ""))

    recompiled = None
    ex5 = source.with_suffix(".ex5")
    stale = not ex5.exists()
    if ex5.exists() and source.stat().st_mtime > ex5.stat().st_mtime:
        stale = True
    if stale and chk["metaeditor"]["path"]:
        recompiled = compile_ea(chk["metaeditor"]["path"], source, mql5)
    if not ex5.exists():
        detail = ""
        if recompiled:
            detail = recompiled.get("error") or (recompiled.get("log") or "")[-400:]
        raise ValueError(
            f"{stem}.ex5 is missing" + (f": {detail}" if detail else
            ". Export and compile the expert first, or check MetaEditor."))

    windows = _needs_win_paths(chk["terminal"]["path"])
    data_dir = mql5.parent
    tester_dir = mql5 / "Profiles" / "Tester"
    tester_dir.mkdir(parents=True, exist_ok=True)
    runs_dir = data_dir / "SQX_runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    reports_dir = data_dir / "SQX_reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    # MT5 resolves a relative ExpertParameters name under MQL5/Profiles/Tester
    # and a relative Report name under the terminal data folder.
    set_path = tester_dir / f"{stem}.set"
    set_path.write_text(
        f"InpSymbol={symbol}\n"
        f"InpTimeframe={TF_ENUM_VALUE[timeframe]}\n"
        f"InpTradesFile={journal_name(strategy_id)}\n"
        "InpJournal=true\n"
    )

    start = _mt5_date(from_date, date(2015, 1, 1))
    end = _mt5_date(to_date, date.today())
    report = reports_dir / f"{stem}.htm"
    for ext in (".htm", ".html", ".xml"):
        try:
            (reports_dir / f"{stem}{ext}").unlink()
        except OSError:
            pass
    report_name = (f"SQX_reports\\{stem}" if windows else f"SQX_reports/{stem}")
    ini_path = runs_dir / f"{stem}_tester.ini"
    lines: list[str] = []
    if login or password or server:
        # Without an account the tester refuses to start at all, so log in from
        # the config instead of asking the user to do it by hand.
        lines += ["[Common]"]
        if login:
            lines.append(f"Login={login.strip()}")
        if password:
            lines.append(f"Password={password.strip()}")
        if server:
            lines.append(f"Server={server.strip()}")
    lines += [
        "[Tester]",
        f"Expert=SQX\\{stem}",
        f"ExpertParameters={stem}.set",
        f"Symbol={symbol}",
        # Always test on M1. The EA reads signals from InpTimeframe but walks
        # M1 bars for entries/exits so it can mirror engine._simulate.
        "Period=M1",
        f"Model={int(model)}",
        "ExecutionMode=0",
        "Optimization=0",
        f"FromDate={start}",
        f"ToDate={end}",
        "ForwardMode=0",
        f"Deposit={float(deposit):.0f}",
        "Currency=USD",
        f"Leverage={leverage}",
        "Visual=0",
        f"Report={report_name}",
        "ReplaceReport=1",
        "ShutdownTerminal=1",
    ]
    ini_path.write_text("\n".join(lines) + "\n")

    launched: dict[str, Any] = {"launched": False, "pid": None, "note": None}
    error = None
    launch_id = ""
    if launch:
        seen = _journal_offsets(mql5)
        launch_id = uuid.uuid4().hex[:12]
        launched = _launch_terminal(chk["terminal"]["path"], ini_path, windows,
                                    strategy_id, launch_id)
        proc = launched.pop("_proc", None)
        if launched.get("launched") and proc is not None:
            # The tester needs a few seconds to write its first journal lines;
            # that check runs in the background so the request returns now.
            threading.Thread(target=_watch_launch,
                             args=(launch_id, mql5, proc, seen),
                             daemon=True, name=f"mt5-launch-{launch_id}").start()
        elif launch_id:
            with _LAUNCH_LOCK:
                rec = _LAUNCHES.get(launch_id)
                if rec is not None:
                    rec["status"] = "failed"
                    rec["note"] = launched.get("note")

    return {
        "strategy_id": strategy_id,
        "expert": f"SQX\\{stem}",
        "symbol": symbol,
        "symbol_known": symbol in chk.get("symbols", []),
        "timeframe": timeframe,
        "model": model,
        "from": start,
        "to": end,
        "config": str(ini_path),
        "set": str(set_path),
        "report": str(report),
        "report_ready": report.exists(),
        "compiled": bool(ex5.exists()),
        "recompiled": recompiled,
        "error": error,
        "account": login.strip(),
        "launch_id": launch_id,
        "launch_status": "starting" if launch_id else "none",
        **launched,
    }
