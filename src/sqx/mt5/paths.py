"""Path and Wine helpers shared by the compile and tester modules."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

__all__ = [
    "_win_path",
    "_needs_win_paths",
    "_cfg_path",
    "_tool_path",
    "_wine_prefix",
    "_wine_env",
    "_short_win_path",
    "_run_tool",
    "_read_text",
    "_count",
]

# -------------------------------------------------------------- compile / run
def _win_path(p: Path) -> str:
    try:
        rp = p.resolve()
    except OSError:
        rp = p
    text = str(rp).replace("/", "\\")
    # Wine maps the Linux filesystem on Z:; a native Windows path is already
    # absolute and must not get a drive prefix (Z:\\C:\\...).
    if os.name == "nt" or (len(text) > 1 and text[1] == ":"):
        return text
    return "Z:" + text


def _needs_win_paths(terminal_path: str | None) -> bool:
    return bool(terminal_path and Path(terminal_path).suffix.lower() == ".exe")


def _cfg_path(p: Path, windows: bool) -> str:
    return _win_path(p) if windows else str(p)


def _tool_path(p: Path, exe_dir: Path) -> str:
    """MetaEditor only accepts paths inside its own drive mapping (C:\\ or
    relative); the Z: drive Wine adds for / is rejected and the compile then
    exits silently without producing anything."""
    try:
        rel = p.resolve().relative_to(exe_dir.resolve())
    except (OSError, ValueError):
        return str(p)
    return str(rel).replace("/", "\\")


def _wine_prefix(exe: Path) -> str | None:
    """WINEPREFIX that owns this executable (…/prefix/drive_c/…)."""
    for parent in exe.parents:
        if parent.name.lower() == "drive_c":
            return str(parent.parent)
    return None


def _wine_env(exe: Path) -> dict[str, str]:
    env = os.environ.copy()
    prefix = _wine_prefix(exe)
    if prefix:
        env["WINEPREFIX"] = prefix
    return env


def _short_win_path(exe: Path, path: Path) -> str | None:
    """8.3 path for a Wine executable: MetaEditor's command line silently
    ignores /compile targets that contain spaces."""
    wine = shutil.which("wine64") or shutil.which("wine")
    if not wine:
        return None
    env = _wine_env(exe)
    try:
        # Shorten only the directory: an 8.3 *file* alias such as SQWA~ESD.MQ5
        # is not accepted by MetaEditor. Keeping the real file name works.
        wide = subprocess.run([wine, "winepath", "-w", str(path.parent)],
                              capture_output=True, text=True, timeout=30, env=env)
        if wide.returncode != 0 or not wide.stdout.strip():
            return None
        short = subprocess.run([wine, "winepath", "-s", wide.stdout.strip()],
                               capture_output=True, text=True, timeout=30, env=env)
    except (OSError, subprocess.TimeoutExpired):
        return None
    directory = short.stdout.strip()
    if not directory or " " in directory:
        return None
    return directory.rstrip("\\") + "\\" + path.name


def _run_tool(exe: Path, args: list[str], timeout: int = 240) -> dict[str, Any]:
    env = _wine_env(exe)
    if os.name == "nt" or exe.suffix.lower() != ".exe":
        cmd = [str(exe), *args]
    else:
        wine = shutil.which("wine64") or shutil.which("wine")
        if not wine:
            return {"ran": False, "returncode": None,
                    "error": "This is a Windows executable and Wine is not "
                             "installed, so it cannot be started from here."}
        cmd = [wine, str(exe), *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, cwd=str(exe.parent), env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ran": False, "returncode": None,
                "error": f"{type(exc).__name__}: {exc}"}
    return {
        "ran": True,
        "returncode": proc.returncode,
        "stdout": (proc.stdout or "")[-4000:],
        "stderr": (proc.stderr or "")[-4000:],
        "error": None,
    }


def _read_text(path: Path) -> str:
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    # utf-16 is only trusted with a BOM; a BOM-less stream would decode to
    # garbage instead of falling through to the utf-8/cp1252 attempts.
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _count(text: str, word: str) -> int | None:
    hits = re.findall(r"(\d+)\s+" + word, text, flags=re.IGNORECASE)
    return int(hits[-1]) if hits else None
