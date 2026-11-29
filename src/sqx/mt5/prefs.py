"""Settings remembered across runs for the MT5 parity backtester.

Only the terminal folder is remembered today: it is machine-specific, the
same for every strategy, and retyping it on each run was the main annoyance
of the parity page.
"""

from __future__ import annotations

import json
from typing import Any

from ..settings import DATA_DIR

__all__ = ["load_prefs", "save_prefs", "terminal_path", "remember_terminal_path"]

_PREFS_PATH = DATA_DIR / "mt5_prefs.json"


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
    return str(load_prefs().get("path") or "")


def remember_terminal_path(path: str) -> str:
    text = (path or "").strip()
    if text:
        save_prefs(path=text)
    return text
