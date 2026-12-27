"""Locating the terminal, its MQL5 data folder and the pasted SQX indicators."""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path
from typing import Any

from ..indicators import INDICATORS

TERMINAL_NAMES = ("terminal64.exe", "terminal.exe")
METAEDITOR_NAMES = ("metaeditor64.exe", "metaeditor.exe")

__all__ = [
    "TERMINAL_NAMES",
    "METAEDITOR_NAMES",
    "_resolve",
    "_find_exe",
    "_mql5_candidates",
    "_pick_mql5",
    "_scan_symbols",
    "_scan_indicators",
    "check_terminal",
]

TERMINAL_NAMES = ("terminal64.exe", "terminal.exe")
METAEDITOR_NAMES = ("metaeditor64.exe", "metaeditor.exe")


# --------------------------------------------------------------------- helpers
def _resolve(raw: str) -> Path:
    text = (raw or "").strip().strip('"').strip("'")
    if not text:
        raise ValueError(
            "Enter the MetaTrader 5 folder that contains terminal64.exe")
    p = Path(os.path.expandvars(os.path.expanduser(text)))
    try:
        p = p.resolve()
    except OSError:
        pass
    if p.is_file():
        p = p.parent
    return p


def _find_exe(folder: Path, names: tuple[str, ...]) -> Path | None:
    try:
        for entry in folder.iterdir():
            if entry.is_file() and entry.name.lower() in names:
                return entry
    except OSError:
        return None
    return None


def _mql5_candidates(root: Path) -> list[Path]:
    """Places MT5 may keep its MQL5 data folder (portable, Windows, Wine)."""
    out: list[Path] = []
    local = root / "MQL5"
    if local.is_dir():
        out.append(local)

    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / "MetaQuotes" / "Terminal"
        if base.is_dir():
            # A machine can run several terminals.  When a data folder records
            # its installation in origin.txt, prefer the one that points at
            # this terminal so the EA is installed where the tester looks.
            matched: list[Path] = []
            wanted = str(root).replace("/", "\\").rstrip("\\").lower()
            for data in sorted(base.iterdir()):
                if not (data / "MQL5").is_dir():
                    continue
                try:
                    raw = (data / "origin.txt").read_bytes()
                except OSError:
                    continue
                try:
                    origin = raw.decode("utf-16").strip()
                except UnicodeError:
                    origin = raw.decode("utf-8", errors="ignore").strip()
                origin = origin.replace("/", "\\").rstrip("\\").lower()
                if origin and origin == wanted:
                    matched.append(data / "MQL5")
            out.extend(matched or sorted(base.glob("*/MQL5")))

    prefixes: list[Path] = []
    for parent in root.parents:
        if parent.name == "drive_c":
            prefixes.append(parent.parent)
            break
    wine = Path.home() / ".wine" / "drive_c"
    if wine.is_dir():
        prefixes.append(wine.parent)

    for prefix in prefixes:
        users = prefix / "drive_c" / "users"
        if not users.is_dir():
            continue
        for user in users.iterdir():
            base = user / "AppData" / "Roaming" / "MetaQuotes" / "Terminal"
            if base.is_dir():
                out.extend(sorted(base.glob("*/MQL5")))

    uniq: list[Path] = []
    seen: set[str] = set()
    for p in out:
        key = str(p)
        if key not in seen:
            seen.add(key)
            uniq.append(p)
    return uniq


def _pick_mql5(candidates: list[Path]) -> Path | None:
    if not candidates:
        return None

    def score(p: Path) -> tuple[int, int]:
        ind = p / "Indicators"
        files = len(list(ind.rglob("*.mq5"))) if ind.is_dir() else 0
        return (1 if ind.is_dir() else 0, files)

    return max(candidates, key=score)


def _scan_symbols(mql5: Path | None) -> list[str]:
    """Symbols the terminal knows about, from the downloaded history folders."""
    if mql5 is None:
        return []
    data = mql5.parent
    out: set[str] = set()
    for bases in (data / "bases", data / "Tester" / "bases"):
        if not bases.is_dir():
            continue
        for server in bases.iterdir():
            hist = server / "history"
            if not hist.is_dir():
                continue
            for entry in hist.iterdir():
                if entry.is_dir() and entry.name and not entry.name.startswith("."):
                    out.add(entry.name)
    return sorted(out)


def _scan_indicators(mql5: Path | None) -> dict[str, Any]:
    expected = sorted(INDICATORS)
    # File names are matched case-insensitively (Windows), while catalogue ids
    # keep their MQL5 casing (SqADX, iHigh, ...).
    lookup = {ind.lower(): ind for ind in expected}
    base = (mql5 / "Indicators") if mql5 else None
    found: dict[str, Path] = {}
    if base is not None and base.is_dir():
        for path in base.rglob("*.mq5"):
            stem = path.stem.lower()
            if stem in lookup and stem not in found:
                found[stem] = path
    rel = []
    if base is not None:
        for path in found.values():
            parent = path.parent.relative_to(base)
            rel.append("" if str(parent) == "." else str(parent).replace("\\", "/"))
    folder = ""
    if rel:
        folder = Counter(rel).most_common(1)[0][0]
    return {
        "ok": bool(found),
        "path": str(base) if base else None,
        "folder": folder,
        "expected": len(expected),
        "found": len(found),
        "missing": [i for i in expected if i.lower() not in found],
    }


# ---------------------------------------------------------------- remembered path
_LAST_TERMINAL_PATH: str = ""


def _remembered_terminal_path() -> str:
    """The last terminal folder the user checked, if any."""
    global _LAST_TERMINAL_PATH
    if _LAST_TERMINAL_PATH:
        return _LAST_TERMINAL_PATH
    try:
        from ..runtime import load_runtime
        val = getattr(load_runtime(), "terminal_path", "") or ""
    except Exception:  # noqa: BLE001
        val = ""
    if val:
        _LAST_TERMINAL_PATH = val
    return _LAST_TERMINAL_PATH


def _remember_terminal_path(raw_path: str) -> None:
    """Persist a non-empty terminal folder for later calls with an empty path."""
    global _LAST_TERMINAL_PATH
    text = str(raw_path or "").strip()
    if not text:
        return
    _LAST_TERMINAL_PATH = text
    try:
        from ..runtime import load_runtime, save_runtime
        rt = load_runtime()
        if getattr(rt, "terminal_path", "") != text:
            rt.terminal_path = text
            save_runtime(rt)
    except Exception:  # noqa: BLE001
        pass


def check_terminal(raw_path: str) -> dict[str, Any]:
    """Inspect a terminal folder and everything needed to compile and test EAs."""
    text = str(raw_path or "").strip()
    if not text:
        text = _remembered_terminal_path()
    if not text:
        # The folder remembered on the parity page, then the platform default.
        from .prefs import terminal_path as _prefs_terminal_path
        text = _prefs_terminal_path()
    if raw_path and text:
        _remember_terminal_path(str(raw_path).strip())
    elif text:
        _remember_terminal_path(text)
    folder = _resolve(text)
    exists = folder.is_dir()
    notes: list[str] = []

    terminal = _find_exe(folder, TERMINAL_NAMES) if exists else None
    metaeditor = _find_exe(folder, METAEDITOR_NAMES) if exists else None
    candidates = _mql5_candidates(folder) if exists else []
    mql5 = _pick_mql5(candidates)

    if not exists:
        notes.append(f"Folder not found: {folder}")
    elif terminal is None:
        notes.append("terminal64.exe / terminal.exe is not in this folder")
    if exists and metaeditor is None:
        notes.append("MetaEditor is not next to the terminal; EAs cannot be compiled from here")
    if exists and mql5 is None:
        notes.append(
            "MQL5 data folder not found. Start the terminal once (or use portable "
            "mode with an MQL5 folder next to the exe) so it can be created.")

    indicators = _scan_indicators(mql5)
    experts = (mql5 / "Experts") if mql5 else None
    symbols = _scan_symbols(mql5)
    if indicators["ok"] and indicators["found"] < indicators["expected"]:
        notes.append(
            f"{len(indicators['missing'])} SQX indicators are missing from "
            f"{indicators['path']}; re-export and paste them again.")
    if exists and not symbols:
        notes.append(
            "No downloaded symbol history found, so no broker symbols could be "
            "detected. Type the tester symbol manually.")

    return {
        "path": str(folder),
        "exists": exists,
        "ok": bool(exists and terminal and mql5),
        "terminal": {"ok": bool(terminal), "path": str(terminal) if terminal else None},
        "metaeditor": {"ok": bool(metaeditor), "path": str(metaeditor) if metaeditor else None},
        "mql5": {
            "ok": bool(mql5),
            "path": str(mql5) if mql5 else None,
            "candidates": [str(c) for c in candidates],
        },
        "experts": {
            "ok": bool(experts),
            "path": str(experts) if experts else None,
            "target": str(experts / "SQX") if experts else None,
        },
        "indicators": indicators,
        "symbols": symbols,
        "notes": notes,
    }
