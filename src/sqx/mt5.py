"""MetaTrader 5 integration.

Finds a local terminal installation (including Wine setups on Linux), checks the
MQL5 data folder and the pasted SQX indicators, exports strategy-bank strategies
as EAs, compiles them with MetaEditor and prepares strategy-tester runs with the
chosen symbol and timeframe.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .indicators import INDICATORS
from .mql5_ea import TF_ENUM, build_ea, build_portfolio_ea
from .runtime import load_runtime
from .store import store

TERMINAL_NAMES = ("terminal64.exe", "terminal.exe")
METAEDITOR_NAMES = ("metaeditor64.exe", "metaeditor.exe")

# Finer values of the ENUM_TIMEFRAMES members, for .set files.
TF_ENUM_VALUE = {
    "M1": 1, "M5": 5, "M15": 15, "M30": 30,
    "H1": 16385, "H4": 16388, "D1": 16408, "W1": 32769, "MN1": 49153,
}

# Every launch gets an id so the UI can poll the 30-second "did the tester
# start?" check instead of holding the HTTP request open for it.
_LAUNCHES: dict[str, dict[str, Any]] = {}
_LAUNCH_LOCK = threading.Lock()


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
            out.extend(sorted(base.glob("*/MQL5")))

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


def check_terminal(raw_path: str) -> dict[str, Any]:
    """Inspect a terminal folder and everything needed to compile and test EAs."""
    folder = _resolve(raw_path)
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


# -------------------------------------------------------------- compile / run
def _win_path(p: Path) -> str:
    try:
        rp = p.resolve()
    except OSError:
        rp = p
    return "Z:" + str(rp).replace("/", "\\")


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
        if " " in target:
            target = _short_win_path(exe, source) or target
        args = [f"/compile:{target}", "/log"]
    else:
        args = [f"/compile:{source}", f"/log:{log_path}"]
    run = _run_tool(exe, args)
    if windows:
        for _ in range(20):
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
    produced = target.exists() and target.stat().st_mtime >= source.stat().st_mtime - 2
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


def journal_name(strategy_id: str) -> str:
    """Name of the EA trade journal written by OnTester (semicolon CSV)."""
    return f"sqx_{_file_stem(strategy_id)}_trades.csv"


def find_journal(mql5: Path, strategy_id: str) -> Path | None:
    """Locate the newest journal for a strategy across tester/common folders."""
    name = journal_name(strategy_id)
    data_dir = mql5.parent
    candidates: list[Path] = [
        data_dir / "Common" / "Files" / name,
        mql5 / "Files" / name,
    ]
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
            "expert": f"SQX\\{target.stem}",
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
    target = experts_dir / "SQX_portfolio.mq5"
    target.write_text(code)
    comp = compile_ea(metaeditor, target, mql5)
    return {
        "check": chk,
        "file": str(target),
        "expert": "SQX\\SQX_portfolio",
        "strategies": [sid for _, sid in recs],
        **comp,
    }


# ---------------------------------------------------------- tester report
class _RowParser(HTMLParser):
    """Collect the text of every table row cell from an MT5 HTML report."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list) -> None:  # noqa: ANN001
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _html_rows(text: str) -> list[list[str]]:
    parser = _RowParser()
    try:
        parser.feed(text)
    except Exception:  # noqa: BLE001
        pass
    return parser.rows


def _row_value(rows: list[list[str]], labels: list[str]) -> str | None:
    for row in rows:
        for i, cell in enumerate(row):
            norm = cell.strip().lower().rstrip(":").strip()
            if any(norm == lab or norm.startswith(lab) for lab in labels):
                return " ".join(row[i + 1:]) if i + 1 < len(row) else ""
    return None


def _to_float(raw: str) -> float:
    """Parse a report number, accepting space/comma thousands and comma decimals."""
    raw = raw.replace(" ", "").replace("\u00a0", "")
    if "," in raw and "." in raw:
        raw = raw.replace(",", "")
    elif "," in raw:
        raw = raw.replace(",", ".")
    return float(raw)


def _numbers(text: str | None) -> list[float]:
    if not text:
        return []
    out: list[float] = []
    for m in re.finditer(r"[-+]?\d[\d\s]*(?:[.,]\d+)?", text):
        try:
            out.append(_to_float(m.group(0)))
        except ValueError:
            continue
    return out


def _percent(text: str | None) -> float | None:
    if not text or "%" not in text:
        return None
    hits = re.findall(r"([-+]?\d[\d\s]*(?:[.,]\d+)?)\s*%", text)
    if not hits:
        return None
    try:
        return _to_float(hits[-1])
    except ValueError:
        return None


def parse_tester_report(path: Path) -> dict[str, Any]:
    """Extract the metrics SQX compares against from an MT5 tester report."""
    rows = _html_rows(_read_text(path))
    trades_txt = _row_value(rows, ["total trades", "total trade"])
    sharpe_txt = _row_value(rows, ["sharpe ratio", "sharpe"])
    profit_txt = _row_value(rows, ["total net profit", "net profit"])
    deposit_txt = _row_value(rows, ["initial deposit", "deposit"])
    equity_dd = _row_value(rows, ["equity drawdown maximal"])
    balance_dd = _row_value(rows, ["balance drawdown maximal"])
    pf_txt = _row_value(rows, ["profit factor"])

    trades = _numbers(trades_txt)
    deposit = (_numbers(deposit_txt) or [None])[0]
    profit = (_numbers(profit_txt) or [None])[0]
    dd_pct = _percent(equity_dd) if _percent(equity_dd) is not None else _percent(balance_dd)
    net_return = None
    if profit is not None and deposit:
        net_return = profit / deposit * 100
    return_dd = None
    if net_return is not None and dd_pct:
        return_dd = net_return / dd_pct
    return {
        "report": str(path),
        "trades": int(trades[0]) if trades else None,
        "sharpe": (_numbers(sharpe_txt) or [None])[0],
        "net_profit": profit,
        "initial_deposit": deposit,
        "net_return": round(net_return, 4) if net_return is not None else None,
        "max_dd": dd_pct,
        "return_dd": round(return_dd, 4) if return_dd is not None else None,
        "profit_factor": (_numbers(pf_txt) or [None])[0],
    }


def report_path(mql5: Path, strategy_id: str) -> Path:
    return mql5.parent / "SQX_reports" / f"{_file_stem(strategy_id)}.htm"


def _find_report(mql5: Path, strategy_id: str) -> Path | None:
    stem = _file_stem(strategy_id)
    for ext in (".htm", ".html"):
        p = mql5.parent / "SQX_reports" / f"{stem}{ext}"
        if p.is_file():
            return p
    return None


def _similarity(sqx: float | None, mt5: float | None) -> tuple[float | None, float | None]:
    """(mt5/sqx ratio, closeness in 0..1) for one metric."""
    if sqx in (None, 0) or mt5 is None:
        return None, None
    ratio = mt5 / sqx
    if ratio <= 0:
        return round(ratio, 4), 0.0
    return round(ratio, 4), round(min(ratio, 1.0 / ratio), 4)


def _epoch_utc(value: str, default: date | None = None,
               end_of_day: bool = False) -> int | None:
    text = (value or "").strip()
    if not text:
        if default is None:
            return None
        d = default
    else:
        try:
            d = datetime.strptime(text.replace(".", "-"), "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError(f"Invalid date: {value}") from exc
    dt = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    if end_of_day:
        dt = dt.replace(hour=23, minute=59, second=59)
    return int(dt.timestamp())


def compare_with_sqx(raw_path: str, bank_id: str, strategy_id: str,
                     threshold: float = 0.7, from_date: str = "",
                     to_date: str = "") -> dict[str, Any]:
    """Compare the last MT5 tester report with the strategy's SQX metrics.

    The SQX baseline is recomputed from the bank's daily equity over the same
    window as the tester run.  Comparing a full-history MT5 run against stored
    OOS-only metrics (the old behaviour) made correct EAs look wrong.
    """
    from .parity import equity_metrics, window_trade_count
    from .settings import bank_dir

    chk = check_terminal(raw_path)
    if not chk["mql5"]["ok"]:
        raise ValueError("The MQL5 data folder was not found; check the folder first")
    rec = store.get_bank_strategy(bank_id, strategy_id)
    if not rec:
        raise ValueError("Strategy not found in this bank")
    mql5 = Path(chk["mql5"]["path"])

    found = _find_report(mql5, strategy_id)
    mt5 = parse_tester_report(found) if found else None
    report = found or report_path(mql5, strategy_id)
    if mt5 is None:
        return {
            "ready": False,
            "report": str(report),
            "message": "No MT5 tester report yet. Run the strategy in the tester "
                       "and it will appear here when the test finishes.",
            "baseline": "oos",
            "rows": [],
            "similar_count": 0,
            "compared": 0,
            "threshold": threshold,
            "mt5": {},
        }

    eq_path = bank_dir(bank_id) / f"{strategy_id}_equity.parquet"
    tr_path = bank_dir(bank_id) / f"{strategy_id}_trades.parquet"
    if eq_path.is_file():
        start = _epoch_utc(from_date)
        end = _epoch_utc(to_date, end_of_day=True)
        n = (window_trade_count(tr_path, start, end)
             if tr_path.is_file() else None)
        sqx = equity_metrics(eq_path, start, end, trades=n)
        baseline = "window"
    else:
        oos = rec.get("metrics_oos") or {}
        baseline = "oos" if (oos.get("trades") or 0) > 0 else "is"
        sqx = oos if baseline == "oos" else (rec.get("metrics_is") or {})

    rows: list[dict[str, Any]] = []
    for key, label in (
        ("trades", "Trades"),
        ("sharpe", "Sharpe ratio"),
        ("net_return", "Net return %"),
        ("max_dd", "Max drawdown %"),
        ("return_dd", "Return / drawdown"),
    ):
        a = sqx.get(key)
        b = mt5.get(key)
        ratio, similarity = _similarity(
            float(a) if a is not None else None,
            float(b) if b is not None else None)
        rows.append({
            "key": key,
            "label": label,
            "sqx": a,
            "mt5": b,
            "ratio": ratio,
            "similarity": similarity,
            "within": bool(similarity is not None and similarity >= threshold),
        })
    compared = [r for r in rows if r["similarity"] is not None]
    return {
        "ready": True,
        "report": str(report),
        "message": None,
        "baseline": baseline,
        "rows": rows,
        "similar_count": sum(1 for r in compared if r["within"]),
        "compared": len(compared),
        "threshold": threshold,
        "mt5": mt5,
    }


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
