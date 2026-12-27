#!/usr/bin/env python3
r"""Bar-by-bar parity check for one MT5 custom indicator.

It compiles and runs ``tools/SQX_DumpIndicator.mq5`` in the MT5 Strategy
Tester for a chosen symbol, timeframe, indicator, parameters and date window,
reads the dumped buffers, computes the same indicator with the Python engine
and compares every output buffer bar by bar.

Typical use (terminal closed):

    uv run python tools/indicator_parity.py \
        --indicator SqSRPercentRank \
        --symbol NAS100.TICK --timeframe M30 \
        --from 2024-01-01 --to 2024-01-31 \
        --params "mode=2,length=120,atr_period=12"

Use ``--csv PATH`` to compare an existing dump CSV without starting MT5, and
``--prepare-only`` to only install and compile the dump EA and write the tester
config files.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import re
import sys
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

TEMPLATE = ROOT / "tools" / "SQX_DumpIndicator.mq5"
DUMP_NAME = "sqx_indicator_dump.csv"
SYMBOL_INFO_NAME = "sqx_symbol_info.txt"

TF_ENUM_VALUE = {
    "M1": 1, "M5": 5, "M15": 15, "M30": 30,
    "H1": 16385, "H4": 16388, "D1": 16408, "W1": 32769, "MN1": 49153,
}
TF_SECONDS = {
    "M1": 60, "M5": 300, "M15": 900, "M30": 1800,
    "H1": 3600, "H4": 14400, "D1": 86400, "W1": 604800, "MN1": 2592000,
}


# --------------------------------------------------------------------- helpers
def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _paths_module() -> Any:
    return _load_module("_sqx_mt5_paths", ROOT / "src" / "sqx" / "mt5" / "paths.py")


def _launch_module() -> Any:
    return _load_module("_sqx_mt5_launch", ROOT / "src" / "sqx" / "mt5" / "launch.py")


def _parse_date(text: str, label: str) -> date:
    value = str(text or "").strip().replace("/", "-").replace(".", "-")
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"invalid {label} date: {text!r}") from exc


def _date_bounds(from_date: date, to_date: date) -> tuple[int, int]:
    start = datetime.combine(from_date, dtime.min, tzinfo=timezone.utc)
    end = datetime.combine(to_date, dtime(23, 59, 59), tzinfo=timezone.utc)
    return int(start.timestamp()), int(end.timestamp())


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(int(epoch), timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S")


def _json_number(value: Any) -> Any:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(f):
        return None
    if math.isinf(f):
        return "inf" if f > 0 else "-inf"
    return f


# ------------------------------------------------------------------- parameters
def resolve_params(ind: Any, raw: str) -> dict[str, Any]:
    """Merge ``name=value`` pairs (or a JSON object) over catalogue defaults."""
    merged = {p.name: p.default for p in ind.params}
    given: dict[str, Any] = {}
    text = (raw or "").strip()
    if text:
        if text.startswith("{"):
            try:
                loaded = json.loads(text)
            except ValueError as exc:
                raise ValueError(f"invalid JSON params: {exc}") from exc
            if not isinstance(loaded, dict):
                raise ValueError("JSON params must be an object")
            given = loaded
        else:
            for part in re.split(r"[;,]", text):
                part = part.strip()
                if not part:
                    continue
                if "=" not in part:
                    raise ValueError(
                        f"parameter must be name=value, got {part!r}")
                key, value = part.split("=", 1)
                given[key.strip()] = value.strip()
    known = {p.name: p for p in ind.params}
    for key, value in given.items():
        if key not in known:
            names = ", ".join(p.name for p in ind.params) or "(none)"
            raise ValueError(
                f"{ind.id} has no parameter {key!r}; valid parameters: {names}")
        p = known[key]
        if p.text or p.choices:
            merged[key] = str(value).strip().strip('"').strip("'")
        elif p.integer:
            if isinstance(value, bool):
                merged[key] = int(value)
            elif isinstance(value, str) and value.strip().lower() in (
                    "true", "false"):
                merged[key] = 1 if value.strip().lower() == "true" else 0
            else:
                try:
                    merged[key] = int(round(float(value)))
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"parameter {key!r} must be an integer") from exc
        else:
            try:
                merged[key] = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"parameter {key!r} must be a number") from exc
    return merged


_DRAW_BUFFERS = {
    "DRAW_FILLING": 2, "DRAW_HISTOGRAM2": 2, "DRAW_ZIGZAG": 2,
    "DRAW_BARS": 4, "DRAW_CANDLES": 4,
}


def _read_text_any(path: Path) -> str:
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1250", errors="replace")


def plot_buffer_shifts(ind_id: str, params: dict[str, Any],
                       source: Path | None = None) -> dict[int, int]:
    """Buffer number -> PLOT_SHIFT from the indicator source (for the dump EA)."""
    candidates = [source] if source is not None else []
    candidates.append(ROOT / "data" / "sq_source" / f"{ind_id}.mq5")
    text = ""
    for cand in candidates:
        if cand is not None and cand.is_file():
            text = _read_text_any(cand)
            break
    if not text:
        return {}
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    plot_types: dict[int, str] = {}
    for m in re.finditer(r"#property\s+indicator_type(\d+)\s+(\w+)", text):
        # indicator_typeN is 1-based; PlotIndexSetInteger uses 0-based plots.
        plot_types[int(m.group(1)) - 1] = m.group(2).upper()
    if not plot_types:
        return {}
    plot_start: dict[int, int] = {}
    next_buffer = 0
    for plot in sorted(plot_types):
        plot_start[plot] = next_buffer
        next_buffer += _DRAW_BUFFERS.get(plot_types[plot], 1)
    inputs: dict[str, str] = {}
    for m in re.finditer(r"input\s+\w+\s+(\w+)\s*=", text):
        inputs[m.group(1).lower()] = m.group(1)
    values = {str(k).lower(): v for k, v in params.items()}

    def eval_expr(expr: str) -> int | None:
        expr = expr.strip()
        if re.fullmatch(r"-?\d+", expr):
            return int(expr)
        name = expr.lower()
        if name in values:
            try:
                return int(round(float(values[name])))
            except (TypeError, ValueError):
                return None
        if name.startswith("inp") and name[3:] in values:
            try:
                return int(round(float(values[name[3:]])))
            except (TypeError, ValueError):
                return None
        return None

    shifts: dict[int, int] = {}
    pat = re.compile(
        r"PlotIndexSetInteger\s*\(\s*(\d+)\s*,\s*PLOT_SHIFT\s*,\s*([^)]+?)\s*\)")
    for m in pat.finditer(text):
        plot = int(m.group(1))
        shift = eval_expr(m.group(2))
        if not shift or plot not in plot_start:
            continue
        start = plot_start[plot]
        count = _DRAW_BUFFERS.get(plot_types[plot], 1)
        for b in range(start, start + count):
            shifts[b] = shift
    return shifts


def build_dump_ea(template: str, indicator_id: str, params: dict[str, Any],
                  shifts: dict[int, int] | None = None) -> str:
    """Put the exact iCustom call for one indicator/params into the dump EA."""
    from sqx import conditions
    from sqx.indicators import INDICATORS
    from sqx.mql5_ea import _params_list

    ind = INDICATORS[indicator_id]
    out_key = ind.outputs[0].key if ind.outputs else "value"
    mql_args = _params_list(conditions.Ref(indicator_id, out_key, dict(params)))
    call = f'   g_handle = iCustom(_Symbol, _Period, "{indicator_id}"'
    if mql_args:
        call += f", {mql_args}"
    call += ");"
    pattern = re.compile(
        r"^[ \t]*g_handle[ \t]*=[ \t]*iCustom\(_Symbol, _Period,[^\n]*;[ \t]*$",
        re.M,
    )
    new, count = pattern.subn(lambda _m: call, template, count=1)
    if count != 1:
        raise ValueError("SQX_DumpIndicator.mq5: iCustom call line not found")
    shift_text = ",".join(f"{b}:{s}" for b, s in sorted((shifts or {}).items()))
    if shifts:
        new, n = re.subn(
            r"input\s+string\s+InpBufferShifts\s*=\s*\"\"\s*;",
            f'input string InpBufferShifts = "{shift_text}";',
            new, count=1)
        if n != 1:
            raise ValueError(
                "SQX_DumpIndicator.mq5: InpBufferShifts input not found")
    return new


# -------------------------------------------------------------------- MT5 files
def _terminal_path(raw: str) -> Path:
    text = (raw or "").strip().strip('"').strip("'")
    if not text:
        prefs = ROOT / "data" / "mt5_prefs.json"
        try:
            text = str(json.loads(prefs.read_text()).get("path") or "").strip()
        except (OSError, ValueError):
            text = ""
    if not text and os.name == "nt":
        text = r"C:\Program Files\MetaTrader 5"
    if not text:
        raise ValueError("MetaTrader 5 folder not set; pass --terminal")
    p = Path(os.path.expandvars(os.path.expanduser(text)))
    try:
        p = p.resolve()
    except OSError:
        pass
    if p.is_file():
        p = p.parent
    if not p.is_dir():
        raise ValueError(f"MetaTrader 5 folder not found: {p}")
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
    out: list[Path] = []
    local = root / "MQL5"
    if local.is_dir():
        out.append(local)
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / "MetaQuotes" / "Terminal"
        if base.is_dir():
            matched: list[Path] = []
            others: list[Path] = []
            wanted = str(root).replace("/", "\\").rstrip("\\").lower()
            for data in sorted(base.iterdir()):
                if not (data / "MQL5").is_dir():
                    continue
                try:
                    raw = (data / "origin.txt").read_bytes()
                    try:
                        origin = raw.decode("utf-16").strip()
                    except UnicodeError:
                        origin = raw.decode("utf-8", errors="ignore").strip()
                except OSError:
                    origin = ""
                origin = origin.replace("/", "\\").rstrip("\\").lower()
                if origin and origin == wanted:
                    matched.append(data / "MQL5")
                else:
                    others.append(data / "MQL5")
            out.extend(matched or others)
            out.extend(others)
    # Wine data folders (same layout as the desktop app).
    wine = Path.home() / ".wine" / "drive_c"
    if wine.is_dir():
        for base in (wine / "users").glob(
                "*/AppData/Roaming/MetaQuotes/Terminal"):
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


def _compile_source(metaeditor: str, source: Path) -> dict[str, Any]:
    paths = _paths_module()
    exe = Path(metaeditor)
    log_path = source.with_suffix(".log")
    ex5 = source.with_suffix(".ex5")
    for p in (log_path, ex5):
        try:
            p.unlink()
        except OSError:
            pass
    windows = os.name == "nt" or exe.suffix.lower() == ".exe"
    if windows:
        target = str(source.resolve())
        if " " in target:
            short = paths._short_win_path(exe, source)
            if short:
                target = short
        args = [f"/compile:{target}", "/log"]
    else:
        args = [f"/compile:{source}", f"/log:{log_path}"]
    run = paths._run_tool(exe, args)
    if windows:
        for _ in range(40):
            if ex5.exists() or log_path.exists():
                break
            time.sleep(0.25)
    text = paths._read_text(log_path) or (
        (run.get("stdout") or "") + (run.get("stderr") or ""))
    errors = paths._count(text, "error")
    warnings = paths._count(text, "warning")
    produced = ex5.exists() and ex5.stat().st_mtime >= source.stat().st_mtime - 10
    compiled = bool(run.get("ran")) and errors in (0, None) and produced
    error = run.get("error")
    if not compiled and error is None and not produced:
        error = "MetaEditor ran but produced no .ex5 (compile did not take effect)"
    return {
        "compiled": compiled, "errors": errors, "warnings": warnings,
        "log": text.strip()[-4000:], "error": error, "source": str(source),
        "ex5": str(ex5),
    }


def _dump_dirs(mql5: Path) -> list[Path]:
    data = mql5.parent
    roots = {mql5}
    # .../MetaQuotes/Terminal/<id>/MQL5 -> .../MetaQuotes/Terminal/Common/Files
    roots.add(data.parent)
    dirs = [
        data.parent / "Common" / "Files",
        data / "Common" / "Files",
        mql5 / "Files",
    ]
    for root in roots:
        dirs.append(root / "Common" / "Files")
    dirs.extend(data.glob("Tester/*/MQL5/Files"))
    dirs.extend(data.glob("Tester/*/Files"))
    uniq: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        key = str(d)
        if key not in seen:
            seen.add(key)
            uniq.append(d)
    return uniq


def _find_dump(mql5: Path, name: str = DUMP_NAME) -> Path | None:
    found = [d / name for d in _dump_dirs(mql5) if (d / name).is_file()]
    if not found:
        return None
    return max(found, key=lambda p: p.stat().st_mtime)


def _read_symbol_info(mql5: Path) -> dict[str, str]:
    """Read the symbol sidecar written by the dump EA (tick_size, point...)."""
    found = [d / SYMBOL_INFO_NAME for d in _dump_dirs(mql5)
             if (d / SYMBOL_INFO_NAME).is_file()]
    if not found:
        return {}
    path = max(found, key=lambda p: p.stat().st_mtime)
    try:
        text = _read_text_any(path)
    except OSError:
        return {}
    info: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, val = line.partition("=")
        if sep:
            info[key.strip()] = val.strip()
    return info


def _symbol_info_for(args: argparse.Namespace) -> dict[str, str]:
    try:
        terminal_root = _terminal_path(args.terminal)
        mql5 = _pick_mql5(_mql5_candidates(terminal_root))
    except Exception:  # noqa: BLE001 - optional best-effort lookup
        return {}
    return _read_symbol_info(mql5) if mql5 is not None else {}


def _clear_dumps(mql5: Path, name: str = DUMP_NAME) -> None:
    for d in _dump_dirs(mql5):
        try:
            (d / name).unlink()
        except OSError:
            pass


def _tester_log_tail(mql5: Path, lines: int = 25) -> str:
    folder = mql5.parent / "Tester" / "logs"
    try:
        logs = sorted(folder.glob("*.log"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return ""
    if not logs:
        return ""
    try:
        with logs[-1].open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 200_000))
            raw = fh.read()
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            text = raw[2:].decode("utf-16-le", errors="replace")
        else:
            text = raw.decode("utf-8", errors="replace")
    except OSError:
        return ""
    tail = [ln for ln in text.splitlines() if ln.strip()]
    return "\n".join(tail[-lines:])


# --------------------------------------------------------------- dump CSV input
def load_dump_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, sep=";", encoding="utf-8-sig")
    needed = {"epoch", "buffer", "value"}
    missing = needed - set(df.columns)
    if missing:
        raise ValueError(
            f"{path}: not a SQX indicator dump; missing {sorted(missing)}")
    if df.empty:
        return pd.DataFrame({
            "epoch": pd.Series(dtype="int64"),
            "time": pd.Series(dtype="object"),
            "buffer": pd.Series(dtype="int64"),
            "value": pd.Series(dtype="float64"),
        })
    out = df.copy()
    out["epoch"] = pd.to_numeric(out["epoch"], errors="coerce")
    out["buffer"] = pd.to_numeric(out["buffer"], errors="coerce")
    out["value"] = pd.to_numeric(out["value"], errors="coerce")
    out = out.dropna(subset=["epoch", "buffer"])
    out["epoch"] = out["epoch"].astype("int64")
    out["buffer"] = out["buffer"].astype("int64")
    if "time" not in out.columns:
        out["time"] = out["epoch"].map(_iso)
    out["time"] = out["time"].astype(str)
    return out[["epoch", "time", "buffer", "value"]]


# -------------------------------------------------------------------- compare
def output_buffer_map(ind: Any) -> dict[str, int]:
    """Engine output key -> MQL5 buffer number (same rule as the EA exporter)."""
    return {
        o.key: (o.buffer if o.buffer is not None else i)
        for i, o in enumerate(ind.outputs)
    }


def _mt5_wide(mt5: pd.DataFrame) -> pd.DataFrame:
    """Wide MT5 dump indexed by epoch; bars whose buffers are all NaN are kept."""
    if mt5.empty:
        return pd.DataFrame()
    wide = (mt5.pivot_table(index="epoch", columns="buffer", values="value",
                            aggfunc="last")
            .sort_index())
    epochs = pd.Index(sorted(int(e) for e in mt5["epoch"].unique()), name="epoch")
    return wide.reindex(epochs)


def compare_indicator(
    py_epochs: np.ndarray,
    py_values: dict[str, np.ndarray],
    mt5_long: pd.DataFrame,
    ind: Any,
    from_epoch: int,
    to_epoch: int,
    *,
    abs_tol: float = 1e-4,
    rel_tol: float = 1e-6,
    warmup_bars: int = 0,
    max_print: int = 10,
) -> dict[str, Any]:
    """Compare every mapped engine output against MT5 on the same bar epochs."""
    py_epochs = np.asarray(py_epochs, dtype=np.int64)
    py_mask = (py_epochs >= int(from_epoch)) & (py_epochs <= int(to_epoch))
    py_indices = np.nonzero(py_mask)[0]
    py_window_epochs = [int(t) for t in py_epochs[py_indices]]
    py_by_epoch = {e: int(i) for e, i in zip(py_window_epochs, py_indices)}

    mt5 = mt5_long
    if mt5.empty:
        mt5 = mt5.copy()
        mt5_wide = pd.DataFrame()
    else:
        mt5 = mt5[(mt5["epoch"] >= int(from_epoch))
                  & (mt5["epoch"] <= int(to_epoch))].copy()
        mt5_wide = _mt5_wide(mt5)
    mt5_epochs = [int(e) for e in mt5_wide.index.tolist()]
    mt5_set = set(mt5_epochs)
    py_set = set(py_window_epochs)
    missing_mt5 = [e for e in py_window_epochs if e not in mt5_set]
    missing_py = [e for e in mt5_epochs if e not in py_set]
    common = [e for e in py_window_epochs if e in mt5_set]

    buffer_cols = ({int(c) for c in mt5_wide.columns}
                   if not mt5_wide.empty else set())
    buffer_map = output_buffer_map(ind)
    extra_buffers = sorted(buffer_cols - set(buffer_map.values()))

    outputs: dict[str, Any] = {}
    # Extra MT5 bars (not present in the local Python data) are a warning, not
    # a parity failure.  Missing MT5 bars still fail because the tester then
    # did not cover the full Python window.
    passed = not missing_mt5
    for key, buf in buffer_map.items():
        rec: dict[str, Any] = {
            "buffer": buf, "warmup_skipped": 0, "compared": 0, "mismatches": 0,
            "max_abs_diff": None, "mean_abs_diff": None,
            "examples": [], "error": None, "passed": False,
        }
        if key not in py_values:
            rec["error"] = f"engine has no output {key!r}"
            passed = False
            outputs[key] = rec
            continue
        if buf not in buffer_cols:
            rec["error"] = f"MT5 dump has no buffer {buf}"
            passed = False
            outputs[key] = rec
            continue
        if not common:
            rec["error"] = "no common bars"
            passed = False
            outputs[key] = rec
            continue
        py_arr = np.asarray(py_values[key], dtype=np.float64)
        try:
            py_sel = py_arr[[py_by_epoch[e] for e in common]]
        except IndexError:
            rec["error"] = "engine output length differs from bar count"
            passed = False
            outputs[key] = rec
            continue
        mt5_sel = mt5_wide.loc[common, buf].to_numpy(dtype=np.float64)
        if not np.isfinite(mt5_sel).any():
            rec["error"] = "MT5 buffer has no numeric values (all NaN)"
            passed = False
            outputs[key] = rec
            continue
        # MT5 often writes zero during its first bars, while the engine
        # returns NaN or a value.  Start after the indicator's warm-up window
        # so those start-up bars are not counted as real differences.
        valid = np.nonzero(np.isfinite(mt5_sel))[0]
        mt5_warmup = int(valid[0]) if len(valid) else 0
        warmup = max(mt5_warmup, max(0, int(warmup_bars)))
        if warmup >= len(common):
            rec["error"] = (f"window has {len(common)} bars but the indicator "
                            f"warm-up is {warmup} bars")
            passed = False
            outputs[key] = rec
            continue
        common_cmp = common[warmup:]
        py_cmp = py_sel[warmup:]
        mt5_cmp = mt5_sel[warmup:]
        with np.errstate(invalid="ignore"):
            close = np.isclose(py_cmp, mt5_cmp, rtol=rel_tol, atol=abs_tol,
                               equal_nan=True)
        both_inf = (np.isinf(py_cmp) & np.isinf(mt5_cmp)
                    & (np.sign(py_cmp) == np.sign(mt5_cmp)))
        close = close | both_inf
        bad = np.nonzero(~close)[0]
        diff = mt5_cmp - py_cmp
        finite = np.isfinite(diff)
        max_abs = float(np.max(np.abs(diff[finite]))) if finite.any() else 0.0
        mean_abs = float(np.mean(np.abs(diff[finite]))) if finite.any() else 0.0
        examples = []
        for j in bad[:max_print]:
            e = common_cmp[int(j)]
            examples.append({
                "epoch": int(e),
                "time": _iso(e),
                "python": _json_number(py_cmp[j]),
                "mt5": _json_number(mt5_cmp[j]),
                "diff": _json_number(diff[j]),
            })
        rec.update({
            "warmup_skipped": warmup,
            "compared": len(common_cmp),
            "mismatches": int(len(bad)),
            "max_abs_diff": max_abs,
            "mean_abs_diff": mean_abs,
            "examples": examples,
            "passed": len(bad) == 0,
        })
        if len(bad):
            passed = False
        outputs[key] = rec

    warnings: list[str] = []
    if missing_py:
        warnings.append(
            f"{len(missing_py)} extra MT5 bar(s) are not in the local Python "
            "data window and were ignored.")
    return {
        "passed": bool(passed),
        "indicator": ind.id,
        "outputs": outputs,
        "output_buffers": buffer_map,
        "extra_buffers": extra_buffers,
        "python_bars": len(py_window_epochs),
        "mt5_bars": len(mt5_epochs),
        "common_bars": len(common),
        "missing_in_mt5": len(missing_mt5),
        "missing_in_python": len(missing_py),
        "missing_in_mt5_examples": [_iso(e) for e in missing_mt5[:max_print]],
        "missing_in_python_examples": [_iso(e) for e in missing_py[:max_print]],
        "warnings": warnings,
        "abs_tol": abs_tol,
        "rel_tol": rel_tol,
        "warmup_bars": max(0, int(warmup_bars)),
    }


def comparison_frame(
    py_epochs: np.ndarray,
    py_values: dict[str, np.ndarray],
    mt5_long: pd.DataFrame,
    ind: Any,
    from_epoch: int,
    to_epoch: int,
) -> pd.DataFrame:
    """Wide CSV frame with every MT5 buffer and each mapped engine output."""
    py_epochs = np.asarray(py_epochs, dtype=np.int64)
    py_mask = (py_epochs >= int(from_epoch)) & (py_epochs <= int(to_epoch))
    py_indices = np.nonzero(py_mask)[0]
    py_by_epoch = {int(py_epochs[i]): int(i) for i in py_indices}

    mt5 = mt5_long
    if not mt5.empty:
        mt5 = mt5[(mt5["epoch"] >= int(from_epoch))
                  & (mt5["epoch"] <= int(to_epoch))]
    if mt5.empty:
        mt5_wide = pd.DataFrame()
        times: dict[int, str] = {}
    else:
        mt5_wide = _mt5_wide(mt5)
        times = (mt5.drop_duplicates("epoch").set_index("epoch")["time"]
                 .to_dict())
    all_epochs = sorted(set(py_by_epoch) | set(int(e) for e in mt5_wide.index))
    frame = pd.DataFrame({"epoch": all_epochs})
    frame["time"] = [times.get(e, _iso(e)) for e in all_epochs]

    for col in sorted(int(c) for c in mt5_wide.columns):
        frame[f"mt5_buf{col}"] = mt5_wide[col].reindex(all_epochs).to_numpy()
    for key, buf in output_buffer_map(ind).items():
        if key not in py_values:
            continue
        py_arr = np.asarray(py_values[key], dtype=np.float64)
        py_col = pd.Series(np.nan, index=all_epochs, dtype=float)
        for e in all_epochs:
            i = py_by_epoch.get(e)
            if i is not None and i < len(py_arr):
                py_col.loc[e] = py_arr[i]
        frame[f"py_{key}"] = py_col.to_numpy()
        if f"mt5_buf{buf}" in frame:
            frame[f"mt5_{key}"] = frame[f"mt5_buf{buf}"]
            frame[f"diff_{key}"] = frame[f"mt5_buf{buf}"] - frame[f"py_{key}"]
    return frame


def format_report(result: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append(f"Indicator: {result['indicator']}")
    if result.get("params") is not None:
        lines.append(f"Params:    {result['params']}")
    lines.append(
        f"Bars:      python={result['python_bars']}  mt5={result['mt5_bars']}  "
        f"common={result['common_bars']}")
    lines.append(
        f"Missing:   in mt5={result['missing_in_mt5']}  "
        f"in python={result['missing_in_python']}")
    if result.get("missing_in_mt5_examples"):
        lines.append(
            "  first missing in mt5: "
            + ", ".join(result["missing_in_mt5_examples"]))
    if result.get("missing_in_python_examples"):
        lines.append(
            "  first missing in python: "
            + ", ".join(result["missing_in_python_examples"]))
    if result.get("extra_buffers"):
        lines.append(
            "Extra MT5 buffers (not mapped to engine outputs): "
            + ", ".join(str(b) for b in result["extra_buffers"]))
    lines.append("")
    lines.append(f"  {'output':<16} {'buf':>3} {'warm':>5} {'bars':>8} {'diff':>8} "
                 f"{'max|delta|':>14} {'mean|delta|':>14}")
    for key, rec in result["outputs"].items():
        if rec.get("error"):
            lines.append(
                f"  {key:<16} {rec['buffer']:>3}  ERROR: {rec['error']}")
            continue
        max_d = rec.get("max_abs_diff")
        mean_d = rec.get("mean_abs_diff")
        max_text = "-" if max_d is None else f"{max_d:.6g}"
        mean_text = "-" if mean_d is None else f"{mean_d:.6g}"
        lines.append(
            f"  {key:<16} {rec['buffer']:>3} {int(rec.get('warmup_skipped') or 0):>5} "
            f"{rec['compared']:>8} "
            f"{rec['mismatches']:>8} {max_text:>14} {mean_text:>14}")
        for row in rec.get("examples", [])[:5]:
            lines.append(
                f"      {row['time']}  py={row['python']}  mt5={row['mt5']}  "
                f"delta={row['diff']}")
    for warning in result.get("warnings") or []:
        lines.append(f"Warning: {warning}")
    lines.append("")
    lines.append("PASS" if result["passed"] else "FAIL")
    return "\n".join(lines)


# ------------------------------------------------------------------- MT5 runner
def _prepare_tester(
    args: argparse.Namespace,
    ind: Any,
    params: dict[str, Any],
    ind_id: str,
    timeframe: str,
    from_date: date,
    to_date: date,
) -> dict[str, Any]:
    terminal_root = _terminal_path(args.terminal)
    terminal_exe = _find_exe(terminal_root, ("terminal64.exe", "terminal.exe"))
    if terminal_exe is None:
        raise ValueError(f"terminal64.exe not found in {terminal_root}")
    metaeditor = _find_exe(terminal_root, ("metaeditor64.exe", "metaeditor.exe"))
    if metaeditor is None:
        raise ValueError(f"MetaEditor not found in {terminal_root}")
    mql5 = _pick_mql5(_mql5_candidates(terminal_root))
    if mql5 is None:
        raise ValueError(
            "MQL5 data folder not found; start MetaTrader 5 once and check "
            f"the data folders for {terminal_root}")

    template = TEMPLATE.read_text(encoding="utf-8")
    ind_source = mql5 / "Indicators" / f"{ind_id}.mq5"
    shifts = plot_buffer_shifts(ind_id, params,
                               ind_source if ind_source.is_file() else None)
    source = build_dump_ea(template, ind_id, params, shifts)
    experts = mql5 / "Experts" / "SQX"
    experts.mkdir(parents=True, exist_ok=True)
    target = experts / "SQX_DumpIndicator.mq5"
    old = target.read_text(encoding="utf-8") if target.is_file() else None
    if old != source:
        target.write_text(source, encoding="utf-8")
    ex5 = target.with_suffix(".ex5")
    compile_result: dict[str, Any] = {"compiled": bool(ex5.exists())}
    if old != source or not ex5.exists() or (
            target.is_file() and ex5.stat().st_mtime < target.stat().st_mtime):
        compile_result = _compile_source(str(metaeditor), target)
    if not compile_result.get("compiled") or not ex5.exists():
        detail = (compile_result.get("error")
                  or (compile_result.get("log") or "")[-1200:]
                  or "no .ex5 produced")
        raise ValueError("SQX_DumpIndicator did not compile: " + detail)

    tester_dir = mql5 / "Profiles" / "Tester"
    tester_dir.mkdir(parents=True, exist_ok=True)
    set_path = tester_dir / "SQX_DumpIndicator.set"
    set_path.write_text(
        f"InpFrom={from_date.strftime('%Y.%m.%d')}\n"
        f"InpTo={to_date.strftime('%Y.%m.%d')}\n"
        f"InpOutFile={DUMP_NAME}\n",
        encoding="utf-8",
    )

    runs_dir = mql5.parent / "SQX_runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    reports_dir = mql5.parent / "SQX_reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    ini_path = runs_dir / f"SQX_DumpIndicator_{ind_id}_{timeframe}.ini"
    stem = "SQX_DumpIndicator"
    report_name = (f"SQX_reports\\{stem}"
                   if os.name == "nt" or terminal_exe.suffix.lower() == ".exe"
                   else f"SQX_reports/{stem}")
    warmup_seconds = max(0, int(args.warmup_bars)) * TF_SECONDS[timeframe]
    start_dt = datetime.combine(from_date, dtime.min) - timedelta(
        seconds=warmup_seconds)
    # MT5 treats ToDate as exclusive (the test stops before that day starts).
    tester_to = to_date + timedelta(days=1)
    if tester_to > date.today():
        tester_to = to_date
    lines = [
        "[Tester]",
        "Expert=SQX\\SQX_DumpIndicator",
        "ExpertParameters=SQX_DumpIndicator.set",
        f"Symbol={args.symbol.strip()}",
        f"Period={timeframe}",
        f"Model={int(args.model)}",
        "ExecutionMode=0",
        "Optimization=0",
        f"FromDate={start_dt.strftime('%Y.%m.%d')}",
        f"ToDate={tester_to.strftime('%Y.%m.%d')}",
        "ForwardMode=0",
        "Deposit=10000",
        "Currency=USD",
        "Leverage=1:30",
        "Visual=0",
        f"Report={report_name}",
        "ReplaceReport=1",
        "ShutdownTerminal=1",
    ]
    ini_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "terminal_root": terminal_root,
        "terminal_exe": terminal_exe,
        "metaeditor": metaeditor,
        "mql5": mql5,
        "source": target,
        "ex5": ex5,
        "set": set_path,
        "ini": ini_path,
        "report": reports_dir / stem,
        "compile": compile_result,
    }


def _run_tester(args: argparse.Namespace, prepared: dict[str, Any]) -> Path:
    mql5 = prepared["mql5"]
    _clear_dumps(mql5, DUMP_NAME)
    dump_dirs = _dump_dirs(mql5)

    def dump_ready() -> bool:
        for d in dump_dirs:
            p = d / DUMP_NAME
            try:
                if p.is_file() and p.stat().st_size > 0 and (
                        time.time() - p.stat().st_mtime > 0.7):
                    return True
            except OSError:
                pass
        return False

    launch = _launch_module()
    print(f"EA source:  {prepared['source']}")
    print(f"Tester ini: {prepared['ini']}")
    print(f"Tester report: {prepared['report']}.htm")
    print("Starting MT5 Strategy Tester ...")
    result = launch.launch_tester(
        ini_path=prepared["ini"],
        terminal_path=str(prepared["terminal_exe"]),
        wait_for=dump_ready,
        timeout=float(args.wait),
    )
    dump_path = _find_dump(mql5, DUMP_NAME)
    if dump_path is None:
        tail = _tester_log_tail(mql5)
        message = result.get("error") or (
            "MT5 tester finished or stopped without writing " + DUMP_NAME)
        if tail:
            message += "\n--- last tester log lines ---\n" + tail
        raise RuntimeError(message)
    print(f"MT5 dump:   {dump_path}")
    return dump_path


# ------------------------------------------------------------------------ main
def _load_engine_values(args: argparse.Namespace, ind: Any, params: dict[str, Any],
                        timeframe: str, from_date: date, to_date: date,
                        symbol_info: dict[str, str] | None = None):
    from sqx import indicators
    from sqx.bars import BARS
    from sqx.instruments import base_symbol

    data_symbol = (args.data_symbol or args.symbol).strip()
    candidates = [data_symbol, data_symbol.upper(), base_symbol(data_symbol)]
    chosen = next((name for name in candidates
                   if name and BARS.exists(name, timeframe)), None)
    if chosen is None:
        have = sorted(p.name for p in (ROOT / "data" / "parquet").iterdir()
                      if p.is_dir()) if (ROOT / "data" / "parquet").is_dir() else []
        raise ValueError(
            f"No local {data_symbol} {timeframe} bars. Use --data-symbol or "
            f"import/resample data. Local symbols: {', '.join(have)}")
    df = BARS.read(chosen, timeframe)
    if df.empty:
        raise ValueError(f"Local data for {chosen} {timeframe} is empty")
    ts_series = pd.to_datetime(df["ts"])
    end_cut = pd.Timestamp(datetime.combine(to_date, dtime(23, 59, 59)))
    df = df[ts_series <= end_cut].reset_index(drop=True)
    ts_epoch = (pd.to_datetime(df["ts"]).astype("datetime64[s]")
                .astype("int64").to_numpy(dtype=np.int64))
    # Fixed-bin profile modes fall back to the broker tick size; MT5 uses
    # SYMBOL_TRADE_TICK_SIZE (_Point), which is not derivable from the bars.
    if (symbol_info and "tick_size_override" in params
            and float(params.get("tick_size_override") or 0.0) <= 0.0):
        try:
            tick = float(symbol_info.get("tick_size", "0") or 0)
        except ValueError:
            tick = 0.0
        if tick > 0.0:
            params = {**params, "tick_size_override": tick}
    values = indicators.compute(ind.id, df, params, ts=ts_epoch)
    return chosen, df, ts_epoch, values


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--indicator", required=True,
                    help="indicator id, e.g. SqSRPercentRank")
    ap.add_argument("--symbol", required=True,
                    help="MT5 symbol, e.g. NAS100.TICK")
    ap.add_argument("--timeframe", required=True,
                    help="timeframe, e.g. M30, H1")
    ap.add_argument("--from", dest="from_date", required=True,
                    help="window start date (YYYY-MM-DD)")
    ap.add_argument("--to", dest="to_date", required=True,
                    help="window end date (YYYY-MM-DD, inclusive)")
    ap.add_argument("--params", default="",
                    help='parameters as "name=value,name=value" or JSON; '
                         "missing ones use catalogue defaults")
    ap.add_argument("--data-symbol", default="",
                    help="local bar dataset symbol when it differs from --symbol")
    ap.add_argument("--terminal", default="",
                    help="MT5 install folder (default: saved app preference)")
    ap.add_argument("--csv", default="",
                    help="compare this existing MT5 dump CSV and skip MT5")
    ap.add_argument("--out", default="",
                    help="comparison CSV path (default: data/results/parity/...)")
    ap.add_argument("--json-out", default="",
                    help="write the structured result to this JSON file")
    ap.add_argument("--abs-tol", type=float, default=1e-4)
    ap.add_argument("--rel-tol", type=float, default=1e-6)
    ap.add_argument("--max-print", type=int, default=10)
    ap.add_argument("--warmup-bars", type=int, default=600,
                    help="extra bars before --from in the tester run so "
                         "indicator warm-up is complete (default: 600)")
    ap.add_argument("--model", type=int, default=1,
                    help="tester model (default 1 = 1 minute OHLC)")
    ap.add_argument("--wait", type=int, default=600,
                    help="seconds to wait for the tester dump")
    ap.add_argument("--prepare-only", action="store_true",
                    help="install/compile the dump EA and write configs, then stop")
    args = ap.parse_args(argv)

    try:
        from sqx.indicators import INDICATORS
        from sqx.settings import RESULTS_DIR
    except Exception as exc:  # noqa: BLE001 - keep CLI errors readable
        raise SystemExit(f"import failed: {type(exc).__name__}: {exc}") from exc

    raw_id = args.indicator.strip()
    matches = [k for k in INDICATORS if k.lower() == raw_id.lower()]
    if not matches:
        raise SystemExit(
            f"Unknown indicator {raw_id!r}. Use one of: {', '.join(INDICATORS)}")
    ind_id = matches[0]
    ind = INDICATORS[ind_id]
    timeframe = args.timeframe.strip().upper()
    if timeframe not in TF_ENUM_VALUE:
        raise SystemExit(
            f"Unknown timeframe {args.timeframe!r}; use "
            f"{', '.join(TF_ENUM_VALUE)}")
    if args.model not in (0, 1, 2, 3, 4):
        raise SystemExit("--model must be 0..4")
    try:
        from_date = _parse_date(args.from_date, "--from")
        to_date = _parse_date(args.to_date, "--to")
        if from_date > to_date:
            raise ValueError("--from is after --to")
        params = resolve_params(ind, args.params)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    from_epoch, to_epoch = _date_bounds(from_date, to_date)

    dump_path: Path | None = None
    symbol_info: dict[str, str] | None = None
    if args.csv:
        dump_path = Path(args.csv)
        if not dump_path.is_file():
            raise SystemExit(f"dump CSV not found: {dump_path}")
    else:
        if not args.symbol.strip():
            raise SystemExit("--symbol is required")
        try:
            prepared = _prepare_tester(
                args, ind, params, ind_id, timeframe, from_date, to_date)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"Compiled:   {prepared['ex5']}")
        print(f"EA source:  {prepared['source']}")
        print(f"Tester set: {prepared['set']}")
        print(f"Tester ini: {prepared['ini']}")
        print(f"Window:     {from_date} .. {to_date}  warmup={args.warmup_bars} bars")
        if args.prepare_only:
            print("Prepared only. Run the tester config manually, then call this "
                  "tool again with --csv <Common/Files/" + DUMP_NAME + ">.")
            return 0
        try:
            dump_path = _run_tester(args, prepared)
        except (RuntimeError, ValueError) as exc:
            raise SystemExit(str(exc)) from exc
        symbol_info = _read_symbol_info(prepared["mql5"])

    assert dump_path is not None
    try:
        mt5_long = load_dump_csv(dump_path)
        if symbol_info is None:
            symbol_info = _symbol_info_for(args)
        data_symbol, _df, ts_epoch, values = _load_engine_values(
            args, ind, params, timeframe, from_date, to_date, symbol_info)
    except (ValueError, FileNotFoundError) as exc:
        raise SystemExit(str(exc)) from exc

    result = compare_indicator(
        ts_epoch, values, mt5_long, ind, from_epoch, to_epoch,
        abs_tol=args.abs_tol, rel_tol=args.rel_tol,
        warmup_bars=int(getattr(ind, "warmup", 0) or 0),
        max_print=args.max_print)
    result.update({
        "symbol": args.symbol.strip(),
        "data_symbol": data_symbol,
        "timeframe": timeframe,
        "from": str(from_date),
        "to": str(to_date),
        "params": params,
        "mt5_csv": str(dump_path),
    })

    print(f"Symbol:    {args.symbol.strip()} {timeframe}  "
          f"local={data_symbol}  window={from_date}..{to_date}")
    print(f"MT5 CSV:   {dump_path}")
    print(format_report(result))

    out_path = (Path(args.out) if args.out else
                RESULTS_DIR / "parity" /
                f"indicator_{ind_id}_{from_date}_{to_date}.csv")
    csv_written = False
    try:
        frame = comparison_frame(
            ts_epoch, values, mt5_long, ind, from_epoch, to_epoch)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(out_path, index=False)
        csv_written = True
        print(f"Comparison CSV: {out_path}")
    except OSError as exc:
        print(f"warning: could not write comparison CSV: {exc}")
    if args.json_out:
        payload = {**result,
                   "comparison_csv": str(out_path) if csv_written else None}
        try:
            json_path = Path(args.json_out)
            json_path.parent.mkdir(parents=True, exist_ok=True)
            json_path.write_text(json.dumps(payload, indent=2, default=str),
                                 encoding="utf-8")
        except OSError as exc:
            print(f"warning: could not write JSON result: {exc}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
