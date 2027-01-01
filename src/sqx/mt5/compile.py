"""Writing strategy sources into the terminal and compiling them."""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..mql5_ea import build_ea, build_portfolio_ea
from ..runtime import load_runtime
from ..store import store
from .paths import (_count, _read_text, _run_tool, _short_win_path, _tool_path,
                    _win_path)
from .terminal import check_terminal

__all__ = [
    "compile_ea",
    "_file_stem",
    "journal_name",
    "find_journal",
    "_terminal_data_roots",
    "export_strategies",
    "export_portfolio",
]

def compile_ea(metaeditor_path: str | None, source: Path,
               mql5: Path) -> dict[str, Any]:
    if not metaeditor_path:
        return {"compiled": False, "errors": None, "warnings": None, "log": "",
                "error": "MetaEditor was not found next to the terminal"}
    exe = Path(metaeditor_path)
    log_path = source.with_suffix(".log")
    try:
        log_path.unlink()
    except OSError:
        pass
    try:
        source.with_suffix(".ex5").unlink()
    except OSError:
        pass
    windows = os.name == "nt" or exe.suffix.lower() == ".exe"
    if windows:
        target = _tool_path(source, exe.parent)
        try:
            source.resolve().relative_to(exe.parent.resolve())
            _relative = True
        except (OSError, ValueError):
            _relative = False
        # MetaEditor under Wine cannot resolve a bare host (Linux) path for a
        # source that lives outside its own folder, and it silently ignores
        # targets with spaces. Prefer a short Windows path in both cases.
        if (not _relative) or " " in target:
            short = _short_win_path(exe, source)
            if short:
                target = short
            elif not _relative:
                target = _win_path(source)
        args = [f"/compile:{target}", "/log"]
    else:
        args = [f"/compile:{source}", f"/log:{log_path}"]
    run = _run_tool(exe, args)
    if windows:
        for _ in range(40):
            if source.with_suffix(".ex5").exists() or log_path.exists():
                break
            time.sleep(0.25)
    text = _read_text(log_path) or ((run.get("stdout") or "")
                                    + (run.get("stderr") or ""))
    errors = _count(text, "error")
    warnings = _count(text, "warning")
    # MetaEditor can exit 0 without compiling anything (for example when it
    # hands off to a running instance or cannot start its GUI), so require the
    # produced .ex5 as well as a clean log.
    target = source.with_suffix(".ex5")
    produced = target.exists() and target.stat().st_mtime >= source.stat().st_mtime - 10
    # Wine sometimes returns a non-zero exit code for a successful compile, so
    # success is judged by the fresh .ex5 plus the error count in the log.
    compiled = bool(run.get("ran")) and errors in (0, None) and produced
    error = run.get("error")
    if not compiled and error is None and not produced:
        error = "MetaEditor ran but produced no .ex5 (compile did not take effect)"
    return {
        "compiled": compiled,
        "errors": errors,
        "warnings": warnings,
        "log": text.strip()[-4000:],
        "error": error,
    }


def _file_stem(strategy_id: str) -> str:
    out = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in strategy_id)
    return out or "sqx_strategy"


def portfolio_stem(strategy_ids: list[str]) -> str:
    """Short random portfolio name: ``portfolio_<lowercase letters and digits>``.

    The previous name listed the first strategy ids and a hash, which made very
    long EA and report file names.  ``strategy_ids`` is kept in the signature
    for existing callers.
    """
    import secrets
    import string
    alphabet = string.ascii_lowercase + string.digits
    suffix = "".join(secrets.choice(alphabet) for _ in range(16))
    return f"portfolio_{suffix}"


def journal_name(strategy_id: str) -> str:
    """Name of the EA trade journal written by OnTester (semicolon CSV)."""
    return f"sqx_{_file_stem(strategy_id)}_trades.csv"


def _terminal_data_roots(mql5: Path) -> list[Path]:
    """``MetaQuotes/Terminal`` folders this installation may be writing to.

    Under Wine the program files live in ``drive_c/Program Files`` while the
    terminal's data folders live in ``drive_c/users/<user>/AppData/Roaming``.
    The EA's FILE_COMMON journal lands in the *shared* ``Terminal/Common``
    folder there, not next to the executable.
    """
    roots: list[Path] = [mql5.parent.parent]
    for parent in mql5.parents:
        if parent.name.lower() != "drive_c":
            continue
        users = parent / "users"
        if users.is_dir():
            for user in users.iterdir():
                base = user / "AppData" / "Roaming" / "MetaQuotes" / "Terminal"
                if base.is_dir():
                    roots.append(base)
        break
    return roots


def find_journal(mql5: Path, strategy_id: str) -> Path | None:
    """Locate the newest journal for a strategy across tester/common folders."""
    name = journal_name(strategy_id)
    data_dir = mql5.parent
    candidates: list[Path] = [
        data_dir / "Common" / "Files" / name,
        mql5 / "Files" / name,
    ]
    for root in _terminal_data_roots(mql5):
        candidates.append(root / "Common" / "Files" / name)
        try:
            candidates.extend(root.glob(f"*/MQL5/Files/{name}"))
        except OSError:
            pass
    for pattern in (f"Tester/*/MQL5/Files/{name}",
                    f"Tester/*/Files/{name}",
                    f"Tester/**/{name}"):
        try:
            candidates.extend(data_dir.glob(pattern))
        except OSError:
            pass
    found = [p for p in candidates if p.is_file()]
    if not found:
        return None
    return max(found, key=lambda p: p.stat().st_mtime)


def export_strategies(raw_path: str, bank_id: str,
                      strategy_ids: list[str]) -> dict[str, Any]:
    """Write each selected bank strategy as an EA and compile it."""
    if not strategy_ids:
        raise ValueError("Select at least one strategy from the bank")
    chk = check_terminal(raw_path)
    if not chk["mql5"]["ok"] or not chk["experts"]["path"]:
        raise ValueError(
            "The MQL5 data folder was not found, so the EA cannot be installed. "
            "Start MetaTrader once and check the folder again.")

    mql5 = Path(chk["mql5"]["path"])
    experts_dir = Path(chk["experts"]["path"]) / "SQX"
    experts_dir.mkdir(parents=True, exist_ok=True)
    indicator_dir = chk["indicators"].get("folder") or ""
    metaeditor = chk["metaeditor"]["path"]

    # Write every source first (cheap), then compile in parallel: a MetaEditor
    # start-up dominates each file and it is the same cost for 1 or 10 files.
    written: list[tuple[str, Path | None, str | None]] = []
    for sid in strategy_ids:
        rec = store.get_bank_strategy(bank_id, sid)
        if not rec:
            written.append((sid, None, "Strategy not found in this bank"))
            continue
        code = build_ea(rec.get("spec") or {}, sid, indicator_dir=indicator_dir)
        target = experts_dir / f"{_file_stem(sid)}.mq5"
        target.write_text(code)
        written.append((sid, target, None))

    todo = [(sid, target) for sid, target, err in written if target is not None]
    compiled: dict[str, dict[str, Any]] = {}
    if todo and metaeditor:
        workers = max(1, min(4, load_runtime().effective_workers()))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {sid: pool.submit(compile_ea, metaeditor, target, mql5)
                       for sid, target in todo}
            for sid, fut in futures.items():
                try:
                    compiled[sid] = fut.result()
                except Exception as exc:  # noqa: BLE001
                    compiled[sid] = {"compiled": False, "errors": None,
                                     "warnings": None, "log": "",
                                     "error": f"{type(exc).__name__}: {exc}"}
    elif todo:
        for sid, _target in todo:
            compiled[sid] = {"compiled": False, "errors": None,
                             "warnings": None, "log": "",
                             "error": "MetaEditor was not found, so nothing was compiled"}

    results: list[dict[str, Any]] = []
    for sid, target, err in written:
        if target is None:
            results.append({
                "strategy_id": sid, "file": None, "expert": None,
                "compiled": False, "errors": None, "warnings": None,
                "log": "", "error": err,
            })
            continue
        results.append({
            "strategy_id": sid,
            "file": str(target),
        "expert": f"SQX\\{stem}",
            **compiled[sid],
        })

    return {"check": chk, "results": results}


def export_portfolio(raw_path: str, bank_id: str,
                     strategy_ids: list[str]) -> dict[str, Any]:
    if not strategy_ids:
        raise ValueError("Select at least one strategy from the bank")
    chk = check_terminal(raw_path)
    if not chk["mql5"]["ok"] or not chk["experts"]["path"]:
        raise ValueError(
            "The MQL5 data folder was not found, so the EA cannot be installed. "
            "Start MetaTrader once and check the folder again.")

    mql5 = Path(chk["mql5"]["path"])
    experts_dir = Path(chk["experts"]["path"]) / "SQX"
    experts_dir.mkdir(parents=True, exist_ok=True)
    indicator_dir = chk["indicators"].get("folder") or ""
    metaeditor = chk["metaeditor"]["path"]

    recs = []
    for sid in strategy_ids:
        rec = store.get_bank_strategy(bank_id, sid)
        if not rec:
            raise ValueError(f"Strategy {sid} not found in bank {bank_id}")
        recs.append((rec, sid))

    code = build_portfolio_ea(
        [r.get("spec") or {} for r, _ in recs],
        [sid for _, sid in recs],
        indicator_dir=indicator_dir,
    )
    stem = portfolio_stem(strategy_ids)
    target = experts_dir / f"{stem}.mq5"
    target.write_text(code)
    comp = compile_ea(metaeditor, target, mql5)
    return {
        "check": chk,
        "file": str(target),
        "expert": f"SQX\\{stem}",
        "strategies": [sid for _, sid in recs],
        **comp,
    }
