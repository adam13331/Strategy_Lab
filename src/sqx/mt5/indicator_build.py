"""Keep the shipped StrategyQuant indicators loadable in MetaTrader 5.

The SQ sources in ``data/sq_source`` were written for older MetaTrader builds
and many of them declare ``void OnInit()``.  Current MT5 builds no longer
treat that as the indicator initialisation handler, so the indicator compiles
but ``iCustom`` fails with error 4801 ("cannot create indicator").  This
module patches that handler to ``int OnInit()`` returning ``INIT_SUCCEEDED``
and recompiles the installed copy when its ``.ex5`` is missing or stale.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterable

from ..runtime import load_runtime

__all__ = ["read_mq5", "write_mq5", "patch_oninit", "patch_runtime_bugs",
           "ensure_sq_indicators", "fix_source_tree"]

_REPO_SOURCE = Path(__file__).resolve().parents[3] / "data" / "sq_source"


def _decode(raw: bytes) -> tuple[str, str]:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8"), "utf-8-sig"
    return raw.decode("utf-8", errors="replace"), "utf-8"


def read_mq5(path: Path) -> str:
    raw = Path(path).read_bytes()
    return _decode(raw)[0]


def write_mq5(path: Path, text: str, encoding: str = "utf-16") -> None:
    Path(path).write_bytes(text.encode(encoding))


def _matching_brace(text: str, open_idx: int) -> int | None:
    depth = 0
    i = open_idx
    n = len(text)
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            end = text.find("\n", i)
            i = n if end < 0 else end + 1
            continue
        if ch == "/" and nxt == "*":
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        if ch in ("\"", "'"):
            quote = ch
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def patch_oninit(text: str) -> str:
    """Turn every ``void OnInit()`` into an ``int OnInit()`` that succeeds."""
    pattern = re.compile(r"(?m)^([ \t]*)void([ \t]+OnInit[ \t]*\([^)]*\)[ \t\r\n]*\{)")
    pos = 0
    while True:
        match = pattern.search(text, pos)
        if not match:
            break
        open_idx = match.end() - 1
        close_idx = _matching_brace(text, open_idx)
        if close_idx is None:
            break
        indent = match.group(1)
        body = text[match.end():close_idx]
        ret = f"{indent}   return(INIT_SUCCEEDED);\n"
        replacement = (f"{indent}int{match.group(2)}{body}{ret}{text[close_idx]}")
        text = text[:match.start()] + replacement + text[close_idx + 1:]
        pos = match.start() + len(replacement)
    return text


def patch_runtime_bugs(text: str) -> str:
    """Fix known runtime crashes in the shipped SQ indicator sources."""
    old_label = "LabelShiftTime = time[LabelShift];"
    new_label = ("LabelShiftTime = rates_total > 0 ? "
                 "time[MathMin(MathMax(LabelShift, 0), rates_total - 1)] : 0;")
    if old_label in text:
        text = text.replace(old_label, new_label)
    old_close = ("PreviousClosingBar = FindLastTimeMatchFast("
                 "CloseMinutesIntoDay, i + 1, time, PreviousClosingBar, true);")
    if (old_close in text and "PreviousClosingBar >= rates_total" not in text):
        guard = (old_close + "\n         if(PreviousClosingBar < 0) PreviousClosingBar = 0;"
                 "\n         if(PreviousClosingBar >= rates_total) PreviousClosingBar = rates_total - 1;")
        text = text.replace(old_close, guard)
    # SqAroon: getHighestIndex/getLowestIndex index one bar before zero when a
    # tester starts with fewer bars than AroonPeriod inside prev_calculated.
    old_aroon = ("for(int a=startIndex-AroonPeriod+1; a<=startIndex; a++){")
    new_aroon = ("for(int a=MathMax(0,startIndex-AroonPeriod+1); "
                 "a<=startIndex; a++){")
    if old_aroon in text:
        text = text.replace(old_aroon, new_aroon)
    old_first = "   else first=prev_calculated-1; // starting number for calculation of new bars"
    new_first = ("   else first=MathMax(prev_calculated-1, AroonPeriod-1); "
                 "// recalc warm-up bars too")
    if old_first in text and "getHighestIndex" in text:
        text = text.replace(old_first, new_first)
    old_guard = "if(rates_total<AroonPeriod-1)"
    new_guard = "if(rates_total<AroonPeriod)"
    if old_guard in text:
        text = text.replace(old_guard, new_guard)

    # SqEfficiencyRatio: the original guard allows the first successful call
    # to return rates_total = ERperiod-1+begin.  The next call then uses
    # limit = prev_calculated-1 and reads price[limit-ERperiod] with a
    # negative index ("array out of range") whenever the tester starts with
    # fewer bars than the period (M30 cache = 29 bars).  Require one more bar
    # and clamp the incremental limit as well.
    if "NetPriceMovement" in text:
        if "if(rates_total<ERperiod-1+begin)" in text:
            text = text.replace(
                "if(rates_total<ERperiod-1+begin)",
                "if(rates_total<ERperiod+begin+1)")
        old_er_limit = "   else limit=prev_calculated-1;"
        if old_er_limit in text:
            text = text.replace(
                old_er_limit,
                "   else limit=MathMax(prev_calculated-1, ERperiod+begin);")

    # SqVWAP and SqBBWidthRatio: warm-up bars are written as 0.0, while the
    # engine returns NaN, so conditions such as vwap < bears are true in MT5
    # during warm-up but false in the engine.  Write EMPTY_VALUE like the
    # engine, and compute the oldest valid bar (the +1 was missing).
    if "VWAPPeriod" in text and "IndiBuffer[a] = 0.0;" in text:
        text = text.replace("IndiBuffer[a] = 0.0;", "IndiBuffer[a] = EMPTY_VALUE;")
        if "limit = rates_total - VWAPPeriod;" in text:
            text = text.replace(
                "limit = rates_total - VWAPPeriod;",
                "limit = rates_total - VWAPPeriod + 1;")
    if "BandsDeviations" in text and "ind_buffer[a] = 0.0;" in text:
        text = text.replace("ind_buffer[a] = 0.0;", "ind_buffer[a] = EMPTY_VALUE;")
        if "limit = rates_total - period;" in text:
            text = text.replace(
                "limit = rates_total - period;",
                "limit = rates_total - period + 1;")

    # SqADX: the terminal can wipe the indicator buffers (EMPTY_VALUE) while
    # still reporting prev_calculated > 0 (seen when the M30 series is rebuilt
    # under a tester).  Incremental ADX then continues from a wiped buffer and
    # the recursive ADX turns into inf/EMPTY.  Detect the wipe and recompute
    # from the first bar when it happens; otherwise stay incremental.
    if ("ExtADXBuffer" in text
            and "prev_calculated>1) start=prev_calculated-1" in text):
        _marker = "//--- main cycle"
        _i = text.find("   int start;")
        _j = text.find(_marker)
        if _i >= 0 and _j > _i:
            _block = text[_i:_j]
            _resets = [ln for ln in _block.splitlines() if "[0] =" in ln]
            _reset_lines = chr(10).join("      " + ln.strip() for ln in _resets)
            _new = (
                "   int start;" + chr(10)
                + "   bool __sq_need_full = false;" + chr(10)
                + "   if(prev_calculated > 1 && rates_total >= 2) {" + chr(10)
                + "      if(ExtADXBuffer[rates_total-2] == EMPTY_VALUE || !MathIsValidNumber(ExtADXBuffer[rates_total-2])) __sq_need_full = true;" + chr(10)
                + "      if(prev_calculated-2 >= 0 && prev_calculated-2 < rates_total) {" + chr(10)
                + "         if(ExtSumTrBuffer[prev_calculated-2] == EMPTY_VALUE || !MathIsValidNumber(ExtSumTrBuffer[prev_calculated-2])) __sq_need_full = true;" + chr(10)
                + "         if(ExtSumDmPlusBuffer[prev_calculated-2] == EMPTY_VALUE || !MathIsValidNumber(ExtSumDmPlusBuffer[prev_calculated-2])) __sq_need_full = true;" + chr(10)
                + "      }" + chr(10)
                + "   }" + chr(10)
                + "   if(prev_calculated <= 1 || __sq_need_full) {" + chr(10)
                + "      start = 1;" + chr(10)
                + _reset_lines + chr(10)
                + "   } else {" + chr(10)
                + "      start = prev_calculated - 1;" + chr(10)
                + "   }" + chr(10) + chr(10)
            )
            text = text[:_i] + _new + text[_j:]

    # SqATR: same buffer-reset issue for the recursive ATR (MathIsValidNumber
    # turns a wiped buffer into zero, giving a one-bar glitch).  Force a full
    # recompute when the previous bar is EMPTY_VALUE.
    if "ExtATRBuffer" in text and "MathIsValidNumber(ExtATRBuffer[i-1])" in text:
        old = "   if(prev_calculated == 0){"
        new = ("   if(prev_calculated == 0 || (prev_calculated > 1 && rates_total >= 2 "
               "&& ExtATRBuffer[rates_total-2] == EMPTY_VALUE)){")
        if old in text:
            text = text.replace(old, new, 1)

    return text


def fix_source_tree(folder: Path | None = None) -> list[Path]:
    """Patch the .mq5 files in ``folder`` in place; return what changed."""
    root = Path(folder) if folder else _REPO_SOURCE
    changed: list[Path] = []
    for path in sorted(root.glob("Sq*.mq5")):
        raw = path.read_bytes()
        text, enc = _decode(raw)
        fixed = patch_runtime_bugs(patch_oninit(text))
        if fixed != text:
            write_mq5(path, fixed, enc)
            changed.append(path)
    return changed


def _source_text(name: str, target: Path) -> tuple[str, str, bool]:
    """(text, encoding, needs_write) for one indicator."""
    if target.is_file():
        raw = target.read_bytes()
        text, enc = _decode(raw)
    else:
        repo = _REPO_SOURCE / f"{name}.mq5"
        raw = repo.read_bytes()
        text, enc = _decode(raw)
        return patch_runtime_bugs(patch_oninit(text)), enc, True
    fixed = patch_runtime_bugs(patch_oninit(text))
    return fixed, enc, fixed != text


def ensure_sq_indicators(mql5: Path, metaeditor: str | None,
                         folder: str = "",
                         names: Iterable[str] | None = None,
                         force: bool = False) -> dict[str, dict]:
    """Patch and (re)compile the SQ indicators used by an EA."""
    root = Path(mql5) / "Indicators"
    if folder:
        root = root / folder.strip().strip("\\/")
    root.mkdir(parents=True, exist_ok=True)
    # Indicators such as SqVolumeProfile include helper headers from Include/.
    include_src = _REPO_SOURCE / "Include"
    include_dst = Path(mql5) / "Include"
    if include_src.is_dir():
        include_dst.mkdir(parents=True, exist_ok=True)
        for header in include_src.glob("*.mqh"):
            target = include_dst / header.name
            if not target.is_file():
                target.write_bytes(header.read_bytes())
    wanted = sorted({str(n) for n in names if n}) if names is not None else sorted(
        p.stem for p in _REPO_SOURCE.glob("Sq*.mq5"))
    results: dict[str, dict] = {}
    todo: list[Path] = []
    for name in wanted:
        target = root / f"{name}.mq5"
        if not target.is_file() and not (_REPO_SOURCE / f"{name}.mq5").is_file():
            results[name] = {"ok": False, "error": "source not found"}
            continue
        text, enc, needs_write = _source_text(name, target)
        if needs_write or force:
            write_mq5(target, text, enc)
        ex5 = target.with_suffix(".ex5")
        stale = (force or not ex5.is_file()
                 or ex5.stat().st_mtime < target.stat().st_mtime)
        if stale:
            if metaeditor:
                todo.append(target)
            else:
                results[name] = {"ok": False, "error": "MetaEditor not found"}
        else:
            results[name] = {"ok": True, "compiled": False}
    if todo:
        from .compile import compile_ea
        workers = max(1, min(4, load_runtime().effective_workers()))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {target.stem: pool.submit(compile_ea, metaeditor, target, mql5)
                       for target in todo}
            for name, fut in futures.items():
                try:
                    res = fut.result()
                    results[name] = {"ok": bool(res.get("compiled")),
                                     "compiled": True,
                                     "error": res.get("error"),
                                     "log": (res.get("log") or "")[-500:]}
                except Exception as exc:  # noqa: BLE001
                    results[name] = {"ok": False, "compiled": True,
                                     "error": f"{type(exc).__name__}: {exc}"}
    return results
