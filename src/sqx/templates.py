"""Saved generation templates.

A template is a whole :class:`GenerateConfig` under a name. They are kept in the
data directory next to ``runtime.json``, not in the browser, so they survive a
server restart and are visible from any browser pointing at the same data.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from .settings import DATA_DIR

TEMPLATES_PATH = DATA_DIR / "generation_templates.json"


def _read() -> list[dict[str, Any]]:
    try:
        raw = json.loads(TEMPLATES_PATH.read_text())
    except (OSError, ValueError):
        return []
    items = raw.get("templates") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    return [t for t in items if isinstance(t, dict) and t.get("name")]


def _write(items: list[dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = TEMPLATES_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"templates": items}, indent=2))
    tmp.replace(TEMPLATES_PATH)  # atomic: a crash never leaves half a file


def _sort_key(t: dict[str, Any]) -> str:
    return str(t.get("name", "")).lower()


def list_templates() -> list[dict[str, Any]]:
    return sorted(_read(), key=_sort_key)


def save_template(name: str, config: dict[str, Any]) -> dict[str, Any]:
    """Insert or replace the template ``name``. The config is already validated."""
    name = (name or "").strip()
    if not name:
        raise ValueError("A template needs a name")
    if len(name) > 80:
        raise ValueError("Template names are limited to 80 characters")
    record = {
        "name": name,
        "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "config": config,
    }
    items = [t for t in _read() if t.get("name") != name]
    items.append(record)
    _write(sorted(items, key=_sort_key))
    return record


def delete_template(name: str) -> bool:
    name = (name or "").strip()
    items = _read()
    kept = [t for t in items if t.get("name") != name]
    if len(kept) == len(items):
        return False
    _write(kept)
    return True


def clear_templates() -> int:
    """Delete every saved generation template."""
    count = len(_read())
    _write([])
    return count
