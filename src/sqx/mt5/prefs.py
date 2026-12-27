"""Settings remembered across runs for the MT5 parity backtester.

The terminal folder is machine-specific and shared by every strategy, so it is
remembered between runs.  When nothing is stored (or the stored folder is not
on this machine any more, for example after moving from Wine to Windows) the
default install folder is used.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ..settings import DATA_DIR

__all__ = [
    "load_prefs", "save_prefs", "terminal_path", "remember_terminal_path",
    "default_terminal_path",
]

_PREFS_PATH = DATA_DIR / "mt5_prefs.json"

# Where MetaTrader 5 normally lives on Windows.  Empty elsewhere: the user
# enters the folder on the page once and it is remembered.
DEFAULT_TERMINAL_PATH = r"C:\Program Files\MetaTrader 5" if os.name == "nt" else ""


def default_terminal_path() -> str:
    return DEFAULT_TERMINAL_PATH


def load_prefs() -> dict[str, Any]:
    try:
        data = json.loads(_PREFS_PATH.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_prefs(**values: Any) -> dict[str, Any]:
    data = {**load_prefs(), **{k: v for k, v in values.items() if v is not None}}
    try:
        _PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        _PREFS_PATH.write_text(json.dumps(data, indent=2))
    except OSError:
        pass
    return data


def terminal_path() -> str:
    stored = str(load_prefs().get("path") or "").strip()
    if stored and Path(stored).is_dir():
        return stored
    if DEFAULT_TERMINAL_PATH:
        return DEFAULT_TERMINAL_PATH
    return stored


def remember_terminal_path(path: str) -> str:
    text = (path or "").strip()
    if text:
        save_prefs(path=text)
    return text
