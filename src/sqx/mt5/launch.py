"""Driving terminal64.exe for a tester run, under Windows or Wine.

The rules this module encodes were learned the hard way in the MT5 Tester
project, and each one has a matching failure mode when it is skipped:

* MT5 keeps **one instance per data folder**. A second ``/config:`` launch just
  activates the open window and exits, so the tester never starts and no report
  is written. :func:`running_terminals` refuses to launch into that state.
* The Windows command line splits ``/config:C:\\Program Files\\...`` at the first
  space, so the argument is written into a ``.bat`` where it can be quoted.
* ``ShutdownTerminal=1`` usually closes the terminal when the test ends, but not
  always, so the wait watches the report and the trade journal rather than the
  process alone.
* Killing the process group immediately throws away a report MT5 is still
  writing; a stop therefore asks politely first and only escalates after a
  grace period.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

__all__ = [
    "running_terminals",
    "launch_tester",
    "write_launcher",
    "to_windows_path",
]


def to_windows_path(path: Path, prefix: str | None = None) -> str:
    """Windows path for a host file, mapping into drive_c when possible."""
    absolute = Path(path).resolve()
    if prefix:
        drive_c = Path(prefix).resolve() / "drive_c"
        try:
            rel = absolute.relative_to(drive_c)
            return "C:\\" + str(rel).replace("/", "\\")
        except ValueError:
            pass
    return "Z:" + str(absolute).replace("/", "\\")


def _quote_arg(arg: str) -> str:
    if arg.startswith("/") and ":" in arg:
        flag, _, value = arg.partition(":")
        return f'{flag}:"{value}"' if any(ch.isspace() for ch in value) else arg
    return f'"{arg}"' if any(ch.isspace() for ch in arg) else arg


def write_launcher(exe_win: str, args: list[str], directory: Path,
                   name: str = "terminal") -> Path:
    """Write the ``.bat`` that starts the terminal with quoted arguments."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{name}.bat"
    body = ("@echo off\r\n" + f'"{exe_win}"'
            + "".join(f" {_quote_arg(a)}" for a in args) + "\r\n")
    target.write_text(body, encoding="utf-8", newline="")
    return target


def running_terminals(wine_prefix: str | None = None) -> list[int]:
    """PIDs of MT5 terminals running in this Wine prefix (all, without one)."""
    if os.name == "nt":
        return []
    prefix = str(Path(wine_prefix).resolve()) if wine_prefix else None
    pids: list[int] = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            cmdline = Path(f"/proc/{entry}/cmdline").read_bytes().replace(b"\0", b" ")
        except OSError:
            continue
        if b"terminal64.exe" not in cmdline.lower():
            continue
        if prefix:
            try:
                environ = Path(f"/proc/{entry}/environ").read_bytes().split(b"\0")
            except OSError:
                environ = []
            match = next((e for e in environ if e.startswith(b"WINEPREFIX=")), None)
            if match:
                other = str(Path(match.split(b"=", 1)[1].decode(
                    "utf-8", "replace")).resolve())
                if other != prefix:
                    continue
        pids.append(int(entry))
    return pids


def _signal(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), sig)
    except (ProcessLookupError, PermissionError, AttributeError):
        try:
            proc.terminate()
        except ProcessLookupError:
            pass


def _wait_exit(proc: subprocess.Popen, seconds: float) -> bool:
    deadline = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return True
        time.sleep(0.2)
    return proc.poll() is not None


def launch_tester(*, ini_path: Path, terminal_path: str,
                  wine_prefix: str | None = None,
                  launcher_dir: Path | None = None,
                  wait_for: Callable[[], bool] | None = None,
                  timeout: float = 1800.0,
                  stop_event: Any | None = None,
                  grace: float = 45.0,
                  poll: float = 1.0) -> dict[str, Any]:
    """Start the terminal on ``ini_path`` and wait for the run to finish.

    ``wait_for`` is polled once a second; when it returns true the terminal is
    asked to close (MT5 has already written the report and journal) and the
    call returns ``finished=True``. A terminal that exits by itself before the
    probe fires is reported with its exit code so the caller can read the
    journals and explain why.
    """
    exe = Path(terminal_path)
    busy = running_terminals(wine_prefix)
    if busy:
        return {
            "ok": False, "finished": False, "stopped": False, "timed_out": False,
            "pid": None,
            "error": "MetaTrader 5 is already running (PID "
                     + ", ".join(str(p) for p in busy)
                     + "). It ignores a second /config launch, so close the "
                       "terminal window and start the run again.",
        }

    env = dict(os.environ)
    if wine_prefix:
        env["WINEPREFIX"] = wine_prefix
    env.setdefault("WINEDEBUG", "-all")

    if os.name == "nt":
        cmd = [str(exe), f"/config:{ini_path}"]
        cwd = str(exe.parent)
    elif exe.suffix.lower() != ".exe":
        cmd = [str(exe), f"/config:{ini_path}"]
        cwd = str(exe.parent)
    else:
        wine = shutil.which("wine64") or shutil.which("wine")
        if not wine:
            return {
                "ok": False, "finished": False, "stopped": False,
                "timed_out": False, "pid": None,
                "error": "This is a Windows terminal and Wine is not installed, "
                         "so it cannot be started from here.",
            }
        directory = launcher_dir or (exe.parent / "SQX_launch")
        bat = write_launcher(
            to_windows_path(exe, wine_prefix),
            [f"/config:{to_windows_path(ini_path, wine_prefix)}"],
            directory, "tester",
        )
        cmd = [wine, "cmd", "/c", to_windows_path(bat, wine_prefix)]
        cwd = str(exe.parent)

    started = time.monotonic()
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL,
                                start_new_session=True)
    except OSError as exc:
        return {"ok": False, "finished": False, "stopped": False,
                "timed_out": False, "pid": None,
                "error": f"{type(exc).__name__}: {exc}"}

    finished = False
    stopped = False
    timed_out = False
    while True:
        if stop_event is not None and stop_event.is_set():
            stopped = True
            _signal(proc, signal.SIGTERM)
            break
        if wait_for is not None:
            try:
                if wait_for():
                    finished = True
                    _signal(proc, signal.SIGTERM)
                    break
            except Exception:  # noqa: BLE001 - a probe must never break the run
                pass
        if proc.poll() is not None:
            break
        if time.monotonic() - started > timeout:
            timed_out = True
            _signal(proc, signal.SIGTERM)
            break
        time.sleep(max(0.2, poll))

    # The terminal sometimes exits on its own the instant the report is
    # written, before the probe has had a chance to see it. Give the probe a
    # short grace period so a successful run is not reported as a failure.
    if not finished and not stopped and not timed_out and wait_for is not None:
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            try:
                if wait_for():
                    finished = True
                    break
            except Exception:  # noqa: BLE001
                break
            time.sleep(0.5)

    code = proc.poll()
    if code is None:
        _wait_exit(proc, grace if (stopped or finished) else 15.0)
        code = proc.poll()
    if code is None:
        _signal(proc, signal.SIGKILL)
        _wait_exit(proc, 5.0)
        code = proc.poll()

    return {
        "ok": code is not None,
        "finished": finished,
        "stopped": stopped,
        "timed_out": timed_out,
        "pid": proc.pid,
        "exit_code": code,
        "elapsed": round(time.monotonic() - started, 1),
        "error": None if (finished or stopped or not timed_out) else
                 "The tester did not finish inside the time limit",
    }
