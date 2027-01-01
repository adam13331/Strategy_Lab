"""Export a strategy spec as an MQL5 Expert Advisor.

The generated EA reads its symbol and timeframe from inputs (``InpSymbol``,
``InpTimeframe``) instead of baking them in, so the same compiled file can be
attached to any chart or driven by the strategy tester.
"""

from __future__ import annotations

import copy
import hashlib
import math
import re
from pathlib import Path
from typing import Any

from . import blocks, conditions
from .indicators import INDICATORS
from .instruments import infer
from .strategy import all_exit_conditions, exit_conditions

TF_ENUM = {
    "M1": "PERIOD_M1",
    "M5": "PERIOD_M5",
    "M15": "PERIOD_M15",
    "M30": "PERIOD_M30",
    "H1": "PERIOD_H1",
    "H4": "PERIOD_H4",
    "D1": "PERIOD_D1",
    "W1": "PERIOD_W1",
    "MN1": "PERIOD_MN1",
}

# Minutes per signal bar. The engine measures cooldown_bars and
# max_bars_in_trade in its base M1 bars, so a cooldown has to be converted
# before the EA can count it in signal bars.
TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60,
              "H4": 240, "D1": 1440, "W1": 10080, "MN1": 43200}


def _safe(name: str) -> str:
    out = []
    for ch in name:
        out.append(ch if (ch.isalnum() or ch == "_") else "_")
    ident = "".join(out)
    if not ident or ident[0].isdigit():
        ident = "x_" + ident
    return ident


def _num(value: Any) -> str:
    try:
        return f"{float(value):.10g}"
    except (TypeError, ValueError):
        return "0"


def _mql5_string(value: Any) -> str:
    text = str(value)
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


# The shipped SQ indicator sources, used to find out how many inputs each
# MQL5 indicator really declares. Passing an argument an indicator does not
# have makes iCustom fail to load it (SqKAMA has no applied-price input).
_SQ_SOURCE = Path(__file__).resolve().parents[2] / "data" / "sq_source"

# Indicators whose MQL5 source pins the applied price with
# ``#property indicator_applied_price`` and takes no price input: the engine
# has to use that same price or the two sides compute different values.
_FIXED_APPLIED_PRICE = {"SqKAMA": 1}  # PRICE_CLOSE


def _mql5_input_count(indicator: str) -> int | None:
    try:
        raw = (_SQ_SOURCE / f"{indicator}.mq5").read_bytes()
    except OSError:
        return None
    # The shipped SQ sources are UTF-16 with a BOM: reading them as UTF-8
    # hides every input declaration behind NUL bytes.
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16", errors="ignore")
    elif raw[:3] == b"\xef\xbb\xbf":
        text = raw[3:].decode("utf-8", errors="ignore")
    else:
        text = raw.decode("utf-8", errors="ignore")
    return sum(1 for line in text.splitlines()
               if line.strip().startswith(("input ", "sinput ")))


def _resource_paths(indicator: str, indicator_dir: str = "") -> list[str]:
    """iCustom paths to try: configured folder, root, then the pack folder."""
    prefix = indicator_dir.strip().strip("\\/")
    paths: list[str] = []
    if prefix:
        paths.append(f"{prefix}\\{indicator}")
    paths.append(indicator)
    if prefix != "SQX_Indicators":
        paths.append(f"SQX_Indicators\\{indicator}")
    out: list[str] = []
    for path in paths:
        if path not in out:
            out.append(path)
    return out


def indicator_names(spec: dict[str, Any]) -> list[str]:
    """Every installed indicator an exported EA needs (including SqATR)."""
    spec = sanitize_spec(spec)
    entry = spec.get("entry") or {}
    ex = spec.get("exit") or {}
    conds = (list(entry.get("long") or []) + list(entry.get("short") or [])
             + all_exit_conditions(ex))
    names: set[str] = set()
    for cond in conds:
        rule = conditions.normalize(cond)
        for ref in rule.refs():
            names.add(ref.block)
    sl = ex.get("stop_loss") or {}
    tp = ex.get("take_profit") or {}
    tr = ex.get("trailing") or {}
    needs_atr = (sl.get("type") == "atr" or tp.get("type") == "atr"
                 or tr.get("mode") == "use")
    for order in ((spec.get("execution") or {}).get("orders") or []):
        if (order.get("type") in ("limit", "stop")
                and order.get("distance_type", "fixed") == "atr"):
            needs_atr = True
    if needs_atr:
        names.add("SqATR")
    return sorted(names)


def _params_list(ref: conditions.Ref) -> str:
    ind = INDICATORS[ref.block]
    params = list(ind.params)
    declared = _mql5_input_count(ref.block)
    if declared:  # 0 means the source is a stub, not "takes no inputs"
        params = params[:declared]
    vals = []
    for p in params:
        v = ref.params.get(p.name, p.default)
        if p.name.lower() == "price":
            # Specs carry SQX's own price codes (66, 130, 162, 194), which are
            # not ENUM_APPLIED_PRICE values: MT5 warns and falls back to a
            # different price, so the indicator no longer matches the engine.
            # The engine resolves anything outside 1..7 as close; do the same.
            # The engine codes and ENUM_APPLIED_PRICE both use
            # 1 close, 2 open, 3 high, 4 low, 5 median, 6 typical, 7 weighted.
            try:
                iv = int(round(float(v)))
            except (TypeError, ValueError):
                iv = 1
            code = iv if 1 <= iv <= 7 else 1
            vals.append(str(code))
        elif p.choices or p.text:
            vals.append(f'"{v}"')
        elif p.integer:
            vals.append(str(int(round(float(v)))))
        else:
            vals.append(_num(v))
    return ", ".join(vals)


def sanitize_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Clamp every indicator parameter to the catalogue domain.

    A generation config can carry a range wider than the parameter allows:
    one 2..200 range for periods, session hours/minutes and applied-price
    codes. The engine computes with whatever it is given, while MT5's
    indicator rejects the value and silently falls back to a default, so the
    two sides run different indicators. Clamping the spec once, before both
    the reference run and the export, makes the comparison like for like.
    """
    out = copy.deepcopy(spec)
    entry = out.get("entry") or {}
    ex = out.get("exit") or {}
    conds = (list(entry.get("long") or []) + list(entry.get("short") or [])
             + all_exit_conditions(ex))
    for cond in conds:
        # A v2 rule carries one ref per side; both need the same clamp.
        for ind_id, params in conditions.param_refs(cond):
            ind = INDICATORS.get(ind_id)
            if ind is None:
                continue
            for p in ind.params:
                if p.name not in params:
                    continue
                value = params[p.name]
                if p.choices:
                    if value not in p.choices:
                        params[p.name] = p.default
                    continue
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                fixed = _FIXED_APPLIED_PRICE.get(ind_id)
                if p.name.lower() == "price" and fixed is not None:
                    params[p.name] = fixed
                elif p.name.lower() == "price":
                    # SQX price codes (66, 130, 162, 194) are not applied prices;
                    # both sides resolve those as close.
                    code = int(round(number))
                    params[p.name] = code if 1 <= code <= 7 else 1
                elif p.integer:
                    params[p.name] = int(round(min(max(number, p.min), p.max)))
                else:
                    params[p.name] = round(min(max(number, p.min), p.max), 6)
    return out


def _buffer_index(ref: conditions.Ref) -> int:
    ind = INDICATORS[ref.block]
    for i, o in enumerate(ind.outputs):
        if o.key == ref.output:
            return o.buffer if o.buffer is not None else i
    return 0


def _series_expr(series: str, bar: int) -> str:
    """MQL5 expression for a price-series block read ``bar`` bars back."""
    block = blocks.PRICE_SERIES.get(series)
    if block is None or not block.mql5:
        return "0"
    return block.mql5.format(shift=bar)


def _magic(strategy_id: str) -> int:
    raw = hashlib.sha1(strategy_id.encode()).hexdigest()[:6]
    return int(raw, 16) % 90000000 + 1000000


def build_ea(spec: dict[str, Any], strategy_id: str = "sqx_strategy",
             indicator_dir: str = "", group_prefix: str = "",
             default_symbol: str = "") -> str:
    """Render an EA. ``indicator_dir`` is the folder under MQL5/Indicators
    that holds the exported SQX indicators (empty when they sit in the root).
    ``default_symbol`` sets the default ``InpSymbol``; empty keeps the chart
    symbol, which is what single-strategy exports use."""
    spec = sanitize_spec(spec)
    plan_symbol = spec.get("symbol", "") or ""
    symbol_default = _mql5_string(str(default_symbol or "").strip())
    plan_tf = spec.get("timeframe", "H1") or "H1"
    direction = spec.get("direction", "both") or "both"
    entry = spec.get("entry", {}) or {}
    ex = spec.get("exit", {}) or {}
    session = spec.get("session", {}) or {}
    risk = spec.get("risk", {}) or {}

    long_conds = entry.get("long", []) or []
    short_conds = entry.get("short", []) or []
    # Exit rules per side: a long and a short each close on their own set, so
    # the two expressions are built separately.
    exit_long_conds = exit_conditions(ex, "long")
    exit_short_conds = exit_conditions(ex, "short")
    exit_conds = all_exit_conditions(ex)

    # Normalise every condition once: the exporter does not care whether the
    # spec is written in schema v1, v2 or as a time block.
    long_rules = [conditions.normalize(c) for c in long_conds]
    short_rules = [conditions.normalize(c) for c in short_conds]
    exit_long_rules = [conditions.normalize(c) for c in exit_long_conds]
    exit_short_rules = [conditions.normalize(c) for c in exit_short_conds]
    all_rules = long_rules + short_rules + exit_long_rules + exit_short_rules
    for rule in all_rules:
        for ref in rule.refs():
            if ref.block not in INDICATORS:
                raise ValueError(
                    f"Indicator '{ref.block}' has no validated MQL5 implementation; "
                    "export is blocked. Implement or disable it first.")

    # One handle per (block, params) pair; one buffer per output actually read.
    unique: list[conditions.Ref] = []
    seen: set[tuple] = set()
    for rule in all_rules:
        for ref in rule.refs():
            key = (ref.block, tuple(sorted(ref.params.items())))
            if key not in seen:
                seen.add(key)
                unique.append(ref)

    def key_index(ref: conditions.Ref) -> tuple[int, int]:
        key = (ref.block, tuple(sorted(ref.params.items())))
        for i, u in enumerate(unique):
            if (u.block, tuple(sorted(u.params.items()))) == key:
                return i, _buffer_index(ref)
        return 0, 0

    buffer_keys: list[tuple[int, int]] = []
    for rule in all_rules:
        for ref in rule.refs():
            kb = key_index(ref)
            if kb not in buffer_keys:
                buffer_keys.append(kb)

    def buffer_shift(ui: int) -> int:
        """Furthest bar back any rule reads this indicator at."""
        shift = 0
        for rule in all_rules:
            for ref in rule.refs():
                if key_index(ref)[0] == ui:
                    shift = max(shift, int(ref.shift))
        return shift

    def ref_read(ref: conditions.Ref, bar: int) -> str:
        """Read one indicator value from the explicit bar shift it sits at.

        Buffers are copied with ``CopyBuffer(handle, num, 1, count, buf)``:
        the copy starts at bar shift 1 (the last closed signal bar), so the
        array is ordered oldest-first and ``buf[count - shift]`` is buffer
        shift ``shift``.  ``bar`` is 1 for the last closed signal bar and 2
        for the bar before it (cross comparisons); ``ref.shift`` and the
        condition's own bar shift move both back by the same amount.
        """
        ui, bi = key_index(ref)
        count = 3 + buffer_shift(ui)
        idx = count - (bar + int(ref.shift))
        return f"buf_{ui}_{bi}[{idx}]"

    def time_expr(rule: conditions.Condition) -> str:
        """Time blocks read the signal bar's own timestamp, like the engine."""
        fn = {"BarHourIs": "SQX_Hour", "BarDayOfWeekIs": "SQX_Weekday",
              "BarMonthIs": "SQX_Month"}.get(rule.time_block or "")
        if fn is None:
            return "false"
        bar = 1 + int(rule.shift or 0)
        return (f"({fn}((datetime)(iTime(SYM(), InpTimeframe, {bar}) "
                f"- InpServerOffsetHours * 3600)) == {int(rule.time_value or 0)})")

    def cond_expr(rule: conditions.Condition) -> str:
        if rule.time_block:
            return time_expr(rule)
        last = ref_read(rule.lhs, 1)
        prev = ref_read(rule.lhs, 2)
        op = rule.op
        if op == "is_true":
            return f"({last} > 0.5)"
        if rule.kind == "level":
            base_rhs = prev_rhs = _num(rule.level)
        elif rule.kind == "series":
            last_series = rule.series or "close"
            base_rhs = _series_expr(last_series, 1)
            prev_rhs = _series_expr(last_series, 2)
        elif rule.kind == "ref":
            base_rhs = ref_read(rule.rhs, 1)
            prev_rhs = ref_read(rule.rhs, 2)
        else:
            return "false"
        if op == "gt":
            return f"({last} > {base_rhs})"
        if op in ("ge", "gte"):
            return f"({last} >= {base_rhs})"
        if op == "lt":
            return f"({last} < {base_rhs})"
        if op in ("le", "lte"):
            return f"({last} <= {base_rhs})"
        if op == "cross_above":
            return f"({last} > {base_rhs} && {prev} <= {prev_rhs})"
        if op == "cross_below":
            return f"({last} < {base_rhs} && {prev} >= {prev_rhs})"
        return "false"

    def run_expr(rules: list[conditions.Condition]) -> str:
        return " && ".join(cond_expr(r) for r in rules) if rules else "true"

    # An empty condition list means "no signal" in the engine, not "always".
    # Generating `true` for an empty exit list made every exported EA close a
    # position on the first tick after it opened.
    long_expr = run_expr(long_rules) if long_rules else "false"
    short_expr = run_expr(short_rules) if short_rules else "false"
    exit_long_expr = run_expr(exit_long_rules) if exit_long_rules else "false"
    exit_short_expr = run_expr(exit_short_rules) if exit_short_rules else "false"

    sl = ex.get("stop_loss", {}) or {}
    tp = ex.get("take_profit", {}) or {}
    tr = ex.get("trailing", {}) or {}
    max_bars = int(ex.get("max_bars_in_trade", 0) or 0)
    close_session = bool(session.get("close_at_end", True))
    start_hour = int(session.get("start_hour", 0))
    end_hour = int(session.get("end_hour", 23))
    days = session.get("days", [0, 1, 2, 3, 4]) or []
    cooldown_val = int(ex.get("cooldown_bars", 0) or 0)
    reverse = (ex.get("opposite_signal") or "ignore") == "reverse"

    sl_enabled = sl.get("mode") not in (None, "none")
    tp_enabled = tp.get("mode") not in (None, "none")
    trail_enabled = tr.get("mode") == "use"
    sl_type = sl.get("type") if sl_enabled else None
    tp_type = tp.get("type") if tp_enabled else None
    sl_pips = _num(sl.get("pips", 0) or 0)
    tp_pips = _num(tp.get("pips", 0) or 0)
    sl_atr_period = int(sl.get("atr_period", 14) or 14)
    sl_atr_mult = _num(sl.get("atr_mult", 1) or 1)
    tp_atr_period = int(tp.get("atr_period", 14) or 14)
    tp_atr_mult = _num(tp.get("atr_mult", 1) or 1)
    trail_atr_period = int(tr.get("atr_period", 14) or 14)
    trail_atr_mult = _num(tr.get("atr_mult", 1) or 1)

    # Indicator parameters become inputs, grouped by entry/exit usage.
    entry_keys = {(ref.block, tuple(sorted(ref.params.items())))
                  for rule in long_rules + short_rules
                  for ref in rule.refs()}
    exit_keys = {(ref.block, tuple(sorted(ref.params.items())))
                 for rule in exit_long_rules + exit_short_rules
                 for ref in rule.refs()}

    def ref_params(ref: conditions.Ref) -> list[Any]:
        ind = INDICATORS[ref.block]
        params = list(ind.params)
        declared = _mql5_input_count(ref.block)
        if declared:
            params = params[:declared]
        return params

    def param_default(ref: conditions.Ref, p: Any) -> str:
        value = ref.params.get(p.name, p.default)
        if p.name.lower() == "price":
            fixed = _FIXED_APPLIED_PRICE.get(ref.block)
            if fixed is not None:
                return str(int(fixed))
            try:
                code = int(round(float(value)))
            except (TypeError, ValueError):
                code = 1
            return str(code if 1 <= code <= 7 else 1)
        if p.choices or p.text:
            return _mql5_string(value)
        if p.integer:
            try:
                return str(int(round(float(value))))
            except (TypeError, ValueError):
                return str(int(p.default))
        return _num(value)

    ref_input_names: dict[int, list[str]] = {}
    indicator_inputs: dict[str, list[tuple[str, str, str, str]]] = {
        "Entry": [], "Exit": []}
    for i, ref in enumerate(unique):
        key = (ref.block, tuple(sorted(ref.params.items())))
        in_entry = key in entry_keys
        in_exit = key in exit_keys
        role = "Entry" if in_entry else "Exit"
        used = "entry + exit" if (in_entry and in_exit) else role.lower()
        names: list[str] = []
        for p in ref_params(ref):
            var = f"Inp{role}{i}_{_safe(ref.block)}_{_safe(p.name)}"
            typ = ("string" if (p.choices or p.text)
                   else "int" if p.integer else "double")
            default = param_default(ref, p)
            label = p.label or p.name
            indicator_inputs[role].append(
                (typ, var, default, f"{ref.block} {label} ({used})"))
            names.append(var)
        ref_input_names[i] = names

    atr_roles = ["risk"]
    if sl_enabled and sl_type == "atr":
        atr_roles.append("sl")
    if tp_enabled and tp_type == "atr":
        atr_roles.append("tp")
    if trail_enabled:
        atr_roles.append("trail")
    atr_period_vars = {"risk": "InpRiskAtrPeriod", "sl": "InpSLAtrPeriod",
                       "tp": "InpTPAtrPeriod", "trail": "InpTrailAtrPeriod"}
    atr_mult_vars = {"risk": "InpRiskAtrMult", "sl": "InpSLAtrMult",
                     "tp": "InpTPAtrMult", "trail": "InpTrailAtrMult"}

    def policy_dist(kind: str, pol: dict[str, Any]) -> str:
        if not ((kind == "sl" and sl_enabled) or (kind == "tp" and tp_enabled)):
            return "0"
        if pol.get("type") == "fixed":
            return f"(Inp{kind.upper()}Pips * SQX_PipSize())"
        if pol.get("type") == "atr":
            return f"({atr_mult_vars[kind]} * atr_{kind})"
        return "0"

    sl_expr = policy_dist("sl", sl)
    tp_expr = policy_dist("tp", tp)
    trailing_on = "InpUseTrailing" if trail_enabled else "false"
    trail_dist_expr = (f"({atr_mult_vars['trail']} * atr_trail)"
                       if trail_enabled else "0")
    sl_on = "InpUseStopLoss" if sl_enabled else "false"
    tp_on = "InpUseTakeProfit" if tp_enabled else "false"

    session_check = (
        "(InpSessionStartHour == InpSessionEndHour ? true : "
        "(InpSessionStartHour < InpSessionEndHour ? "
        "(hour >= InpSessionStartHour && hour < InpSessionEndHour) : "
        "(hour >= InpSessionStartHour || hour < InpSessionEndHour)))")
    if days:
        # SQX day 0 = Monday; MqlDateTime.day_of_week 0 = Sunday.
        mql_days = sorted({(int(d) + 1) % 7 for d in days})
        day_check = "(" + " || ".join(f"dt.day_of_week == {d}" for d in mql_days) + ")"
    else:
        day_check = "true"

    prefix = indicator_dir.strip().strip("\\/")
    fixed_lot = _num(risk.get("fixed_lot", 0.1) or 0.1)
    sizing_mode = str(risk.get("sizing") or "fixed_lot").strip().lower()
    if sizing_mode not in ("fixed_lot", "risk_percent", "lot_per_10k", "fixed_risk"):
        sizing_mode = "fixed_lot"
    sizing_enum = {"fixed_lot": "SQX_FIXED_LOT",
                   "risk_percent": "SQX_RISK_PERCENT",
                   "lot_per_10k": "SQX_LOT_PER_10K",
                   "fixed_risk": "SQX_FIXED_RISK"}[sizing_mode]
    risk_pct = _num(risk.get("risk_percent", 1.0) or 1.0)
    lot_per_10k = _num(risk.get("lot_per_10k", 0.1) or 0.1)
    fixed_risk_money = _num(risk.get("fixed_risk_money", 100.0) or 100.0)

    L: list[str] = []
    add = L.append

    add("//+------------------------------------------------------------------+")
    add(f"//| {strategy_id} - SQX exported Expert Advisor (MQL5)")
    add(f"//| sampled on {plan_symbol or 'any symbol'} {plan_tf}")
    add("//+------------------------------------------------------------------+")
    add('#property copyright "SQX Strategy Lab"')
    add('#property version   "1.10"')
    add("#include <Trade\\Trade.mqh>")
    add("")
    add("CTrade trade;")
    add("enum ENUM_SQX_SIZING { SQX_FIXED_LOT=0, SQX_RISK_PERCENT=1, SQX_LOT_PER_10K=2, SQX_FIXED_RISK=3 };")
    add("")
    tf_const = TF_ENUM.get(str(plan_tf).upper(), "PERIOD_CURRENT")

    def group(name: str) -> None:
        add(f"input group {_mql5_string(group_prefix + name)}")

    group("General")
    add(f'input string          InpSymbol    = {symbol_default};              // Symbol (empty = chart symbol)')
    add(f"input ENUM_TIMEFRAMES InpTimeframe = {tf_const};  // Signal timeframe (generated on {plan_tf})")
    add("input int             InpServerOffsetHours = 0;      // Broker time minus data time (hours)")
    add(f"input int             InpMagic     = {_magic(strategy_id)};  // Magic number")
    add("input ulong           InpDeviation = 30;               // Max deviation (points)")
    add("input bool            InpJournal   = true;             // Write a trade journal")
    add('input string          InpTradesFile = "";             // Journal name (empty = sqx_<magic>_trades.csv)')
    add("")

    group("Entry")
    allow_long_default = "true" if direction in ("long", "both") else "false"
    allow_short_default = "true" if direction in ("short", "both") else "false"
    add(f"input bool            InpTradeLong = {allow_long_default};  // Allow long entries")
    add(f"input bool            InpTradeShort = {allow_short_default};  // Allow short entries")
    for typ, var, default, comment in indicator_inputs["Entry"]:
        add(f"input {typ:<7} {var} = {default}; // {comment}")
    add("")

    group("Exit")
    add("input bool            InpUseExitSignals = true;  // Use exit signal rules")
    for typ, var, default, comment in indicator_inputs["Exit"]:
        add(f"input {typ:<7} {var} = {default}; // {comment}")
    add("")

    group("Management")
    if sl_enabled:
        add("input bool            InpUseStopLoss = true;  // Use stop loss")
        if sl_type == "fixed":
            add(f"input double          InpSLPips = {sl_pips};  // Stop loss (pips)")
        elif sl_type == "atr":
            add(f"input int             InpSLAtrPeriod = {sl_atr_period};  // Stop loss ATR period")
            add(f"input double          InpSLAtrMult = {sl_atr_mult};  // Stop loss ATR multiple")
    if tp_enabled:
        add("input bool            InpUseTakeProfit = true;  // Use take profit")
        if tp_type == "fixed":
            add(f"input double          InpTPPips = {tp_pips};  // Take profit (pips)")
        elif tp_type == "atr":
            add(f"input int             InpTPAtrPeriod = {tp_atr_period};  // Take profit ATR period")
            add(f"input double          InpTPAtrMult = {tp_atr_mult};  // Take profit ATR multiple")
    if trail_enabled:
        add("input bool            InpUseTrailing = true;  // Use trailing stop")
        add(f"input int             InpTrailAtrPeriod = {trail_atr_period};  // Trailing ATR period")
        add(f"input double          InpTrailAtrMult = {trail_atr_mult};  // Trailing ATR multiple")
    add(f"input int             InpMaxBarsInTrade = {max_bars};  // Max bars in trade (M1 bars)")
    add(f"input int             InpCooldownBars = {cooldown_val};  // Cooldown after exit (M1 bars)")
    add(f"input bool            InpCloseAtSessionEnd = {str(close_session).lower()};  // Close at session end")
    add(f"input int             InpSessionStartHour = {start_hour};  // Session start hour")
    add(f"input int             InpSessionEndHour = {end_hour};  // Session end hour")
    add(f"input bool            InpReverseOnOpposite = {str(reverse).lower()};  // Reverse on opposite signal")
    add("")

    group("Position sizing (risk management)")
    add(f"input ENUM_SQX_SIZING InpSizing = {sizing_enum};  // Position sizing")
    add(f"input double          InpLots = {fixed_lot};  // Fixed lot size")
    add(f"input double          InpRiskPercent = {risk_pct};  // Risk % per trade")
    add(f"input double          InpLotsPer10K = {lot_per_10k};  // Lots per 10k balance (fallback)")
    add(f"input double          InpFixedRiskMoney = {fixed_risk_money};  // Fixed money risked per trade")
    add("input int             InpRiskAtrPeriod = 14;  // Fallback ATR period (when no stop loss)")
    add("input double          InpRiskAtrMult = 2.0;  // Fallback ATR stop multiple (when no stop loss)")
    add("")
    add('string SYM() { return (InpSymbol == "" ? _Symbol : InpSymbol); }')
    add("")
    add("//--- Signal-bar timestamp, in the spec's own calendars -----------")
    add("// The engine reads hour/day-of-week/month straight off the bar")
    add("// timestamp; weekday 0 = Monday there and 0 = Sunday in MqlDateTime.")
    add("int SQX_Hour(datetime t)")
    add("{")
    add("   MqlDateTime d; TimeToStruct(t, d); return d.hour;")
    add("}")
    add("int SQX_Weekday(datetime t)")
    add("{")
    add("   MqlDateTime d; TimeToStruct(t, d); return (d.day_of_week + 6) % 7;")
    add("}")
    add("int SQX_Month(datetime t)")
    add("{")
    add("   MqlDateTime d; TimeToStruct(t, d); return d.mon;")
    add("}")
    add("")
    add("//--- Open position of *this* expert only --------------------------")
    add("// A portfolio EA runs several strategies on the same chart, so a")
    add("// position is only ours when its magic number matches; selecting by")
    add("// symbol alone would let one strategy manage or close another's trade.")
    add("ulong SQX_PosTicket()")
    add("{")
    add("   int total = PositionsTotal();")
    add("   for(int i = 0; i < total; i++)")
    add("   {")
    add("      ulong ticket = PositionGetTicket(i);")
    add("      if(ticket == 0) continue;")
    add("      if(PositionGetString(POSITION_SYMBOL) != SYM()) continue;")
    add("      if(PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;")
    add("      return ticket;")
    add("   }")
    add("   return 0;")
    add("}")
    add("")
    add("//--- Position sizing ---------------------------------------------")
    add("int SQX_Digits()")
    add("{")
    add("   return (int)SymbolInfoInteger(SYM(), SYMBOL_DIGITS);")
    add("}")
    add("double SQX_Point()")
    add("{")
    add("   double pt = SymbolInfoDouble(SYM(), SYMBOL_POINT);")
    add("   if(pt <= 0.0) pt = MathPow(10.0, -SQX_Digits());")
    add("   return pt;")
    add("}")
    add("double SQX_PipSize()")
    add("{")
    add("   int digits = SQX_Digits();")
    add("   double pt = SQX_Point();")
    add("   if(digits == 3 || digits == 5) return pt * 10.0;")
    add("   return pt;")
    add("}")
    add("double SQX_ContractSize()")
    add("{")
    add("   double cs = SymbolInfoDouble(SYM(), SYMBOL_TRADE_CONTRACT_SIZE);")
    add("   return (cs > 0.0 ? cs : 1.0);")
    add("}")
    add("")
    add("double SQX_PipValue()")
    add("{")
    add("   double pip = SQX_PipSize();")
    add("   if(pip <= 0.0) return 0.0;")
    add("   double ts = SymbolInfoDouble(SYM(), SYMBOL_TRADE_TICK_SIZE);")
    add("   double tv = SymbolInfoDouble(SYM(), SYMBOL_TRADE_TICK_VALUE);")
    add("   if(ts > 0.0 && tv > 0.0) return tv * (pip / ts);")
    add("   return pip * SQX_ContractSize();")
    add("}")
    add("")
    add("double SQX_Lots(double slDist)")
    add("{")
    add("   double balance = AccountInfoDouble(ACCOUNT_BALANCE);")
    add("   double lots = InpLots;")
    add("   double pip = SQX_PipSize();")
    add("   if(InpSizing == SQX_RISK_PERCENT)")
    add("   {")
    add("      double pipv = SQX_PipValue();")
    add("      double slPips = (pip > 0.0 ? slDist / pip : 0.0);")
    add("      if(balance > 0.0 && slPips > 0.0 && pipv > 0.0)")
    add("         lots = balance * InpRiskPercent / 100.0 / (slPips * pipv);")
    add("      else if(balance > 0.0 && InpLotsPer10K > 0.0)")
    add("         lots = InpLotsPer10K * balance / 10000.0;")
    add("   }")
    add("   else if(InpSizing == SQX_LOT_PER_10K)")
    add("   {")
    add("      if(balance > 0.0) lots = InpLotsPer10K * balance / 10000.0;")
    add("   }")
    add("   else if(InpSizing == SQX_FIXED_RISK)")
    add("   {")
    add("      double pipv = SQX_PipValue();")
    add("      double slPips = (pip > 0.0 ? slDist / pip : 0.0);")
    add("      if(slPips > 0.0 && pipv > 0.0)")
    add("         lots = InpFixedRiskMoney / (slPips * pipv);")
    add("      else if(balance > 0.0 && InpLotsPer10K > 0.0)")
    add("         lots = InpLotsPer10K * balance / 10000.0;")
    add("   }")
    add("   double step = SymbolInfoDouble(SYM(), SYMBOL_VOLUME_STEP);")
    add("   if(step <= 0.0) step = 0.01;")
    add("   double vmin = SymbolInfoDouble(SYM(), SYMBOL_VOLUME_MIN);")
    add("   double vmax = SymbolInfoDouble(SYM(), SYMBOL_VOLUME_MAX);")
    add("   lots = MathFloor(lots / step + 0.0000001) * step;")
    add("   if(vmin > 0.0 && lots < vmin) lots = vmin;")
    add("   if(vmax > 0.0 && lots > vmax) lots = vmax;")
    add("   // Free-margin check: shrink the order until its margin fits.")
    add("   double px = SymbolInfoDouble(SYM(), SYMBOL_ASK);")
    add("   double freeMargin = AccountInfoDouble(ACCOUNT_MARGIN_FREE);")
    add("   double margin = 0.0;")
    add("   if(freeMargin > 0.0 && px > 0.0")
    add("      && OrderCalcMargin(ORDER_TYPE_BUY, SYM(), lots, px, margin)")
    add("      && margin > 0.0)")
    add("   {")
    add("      double usable = freeMargin * 0.95;")
    add("      if(margin > usable)")
    add("      {")
    add("         lots = lots * usable / margin;")
    add("         lots = MathFloor(lots / step + 0.0000001) * step;")
    add("         if(vmax > 0.0 && lots > vmax) lots = vmax;")
    add("      }")
    add("   }")
    add("   if(lots <= 0.0) return 0.0;")
    add("   if(vmin > 0.0 && lots < vmin) return 0.0;")
    add("   return NormalizeDouble(lots, 2);")
    add("}")
    add("")
    add("//--- Exit reasons ------------------------------------------------")
    add("ulong  g_rsn_id[];   int g_rsn_code[];   int g_rsn_n = 0;")
    add("ulong  g_trk_id[];   double g_trk_sl0[]; double g_trk_sl[]; double g_trk_tp[]; int g_trk_n = 0;")
    add("")
    add("void SQX_SetReason(ulong ticket, int reason)")
    add("{")
    add("   for(int i = 0; i < g_rsn_n; i++)")
    add("      if(g_rsn_id[i] == ticket) { g_rsn_code[i] = reason; return; }")
    add("   ArrayResize(g_rsn_id, g_rsn_n + 1); ArrayResize(g_rsn_code, g_rsn_n + 1);")
    add("   g_rsn_id[g_rsn_n] = ticket; g_rsn_code[g_rsn_n] = reason; g_rsn_n++;")
    add("}")
    add("")
    add("void SQX_Close(ulong ticket, int reason)")
    add("{")
    add("   SQX_SetReason(ticket, reason);")
    add("   trade.PositionClose(ticket);")
    add("}")
    add("")
    add("// The stop levels of the open position, kept per tick, so a broker-side")
    add("// stop or target hit can be labelled in the journal after the fact.")
    add("void SQX_Track(ulong ticket)")
    add("{")
    add("   double sl = PositionGetDouble(POSITION_SL);")
    add("   double tp = PositionGetDouble(POSITION_TP);")
    add("   for(int i = 0; i < g_trk_n; i++)")
    add("      if(g_trk_id[i] == ticket)")
    add("      {")
    add("         if(g_trk_sl0[i] == 0.0) g_trk_sl0[i] = sl;")
    add("         g_trk_sl[i] = sl; g_trk_tp[i] = tp;")
    add("         return;")
    add("      }")
    add("   ArrayResize(g_trk_id, g_trk_n + 1); ArrayResize(g_trk_sl0, g_trk_n + 1);")
    add("   ArrayResize(g_trk_sl, g_trk_n + 1); ArrayResize(g_trk_tp, g_trk_n + 1);")
    add("   g_trk_id[g_trk_n] = ticket; g_trk_sl0[g_trk_n] = sl;")
    add("   g_trk_sl[g_trk_n] = sl; g_trk_tp[g_trk_n] = tp; g_trk_n++;")
    add("}")
    add("")
    add("int SQX_ExitReason(long posId, double exitPx, bool trailing)")
    add("{")
    add("   for(int i = 0; i < g_rsn_n; i++)")
    add("      if((long)g_rsn_id[i] == posId) return g_rsn_code[i];")
    add("   double tol = SQX_PipSize() * 0.5;")
    add("   for(int i = 0; i < g_trk_n; i++)")
    add("   {")
    add("      if((long)g_trk_id[i] != posId) continue;")
    add("      if(g_trk_tp[i] > 0.0 && MathAbs(exitPx - g_trk_tp[i]) <= tol) return 2;")
    add("      if(g_trk_sl[i] > 0.0 && MathAbs(exitPx - g_trk_sl[i]) <= tol)")
    add("         return (trailing && g_trk_sl0[i] != g_trk_sl[i]) ? 3 : 1;")
    add("   }")
    add("   return -1;")
    add("}")
    add("")
    add("//--- Trade journal ------------------------------------------------")
    add('string SQX_JournalName()')
    add("{")
    add('   if(InpTradesFile != "") return InpTradesFile;')
    add('   return "sqx_" + (string)InpMagic + "_trades.csv";')
    add("}")
    add("")
    add("void SQX_WriteJournalFromHistory()")
    add("{")
    add("   if(!InpJournal) return;")
    add("   string name = SQX_JournalName();")
    add("   int h = FileOpen(name, FILE_COMMON|FILE_WRITE|FILE_CSV|FILE_ANSI, ';');")
    add("   if(h == INVALID_HANDLE)")
    add("   {")
    add('      Print("SQX: cannot write trade journal ", name, " err=", GetLastError());')
    add("      return;")
    add("   }")
    add('   FileWrite(h, "position_id", "entry_epoch", "exit_epoch", "side",')
    add('             "entry_price", "exit_price", "lots", "commission", "swap",')
    add('             "profit", "reason", "symbol", "magic");')
    add("")
    add("   if(!HistorySelect(0, TimeCurrent()))")
    add("   {")
    add("      FileClose(h);")
    add("      return;")
    add("   }")
    add("")
    add("   long   pos_ids[]; long   in_time[]; double in_price[];")
    add("   long   in_type[]; double in_lots[]; double in_comm[];  int    n = 0;")
    add("   int total = HistoryDealsTotal();")
    add("   for(int i = 0; i < total; i++)")
    add("   {")
    add("      ulong ticket = HistoryDealGetTicket(i);")
    add("      if(ticket == 0) continue;")
    add("      long dtype = HistoryDealGetInteger(ticket, DEAL_TYPE);")
    add("      if(dtype != DEAL_TYPE_BUY && dtype != DEAL_TYPE_SELL) continue;")
    add("      // Only this expert's deals: a portfolio runs many magics in one account.")
    add("      if(HistoryDealGetInteger(ticket, DEAL_MAGIC) != InpMagic) continue;")
    add("      long posid = HistoryDealGetInteger(ticket, DEAL_POSITION_ID);")
    add("      if(posid == 0) continue;")
    add("      long entry = HistoryDealGetInteger(ticket, DEAL_ENTRY);")
    add("      long t     = HistoryDealGetInteger(ticket, DEAL_TIME);")
    add("      double px  = HistoryDealGetDouble(ticket, DEAL_PRICE);")
    add("      double vol = HistoryDealGetDouble(ticket, DEAL_VOLUME);")
    add("      double com = HistoryDealGetDouble(ticket, DEAL_COMMISSION);")
    add("")
    add("      if(entry == DEAL_ENTRY_IN)")
    add("      {")
    add("         ArrayResize(pos_ids, n + 1); ArrayResize(in_time, n + 1);")
    add("         ArrayResize(in_price, n + 1); ArrayResize(in_type, n + 1);")
    add("         ArrayResize(in_lots, n + 1); ArrayResize(in_comm, n + 1);")
    add("         pos_ids[n] = posid; in_time[n] = t; in_price[n] = px;")
    add("         in_type[n] = dtype; in_lots[n] = vol; in_comm[n] = com; n++;")
    add("         continue;")
    add("      }")
    add("")
    add("      for(int k = 0; k < n; k++)")
    add("      {")
    add("         if(pos_ids[k] != posid) continue;")
    add('         string side = (in_type[k] == DEAL_TYPE_BUY ? "long" : "short");')
    add('         double _com = in_comm[k] + HistoryDealGetDouble(ticket, DEAL_COMMISSION);')
    add('         double _swap = HistoryDealGetDouble(ticket, DEAL_SWAP);')
    add('         double _profit = HistoryDealGetDouble(ticket, DEAL_PROFIT) + _com + _swap;')
    add('         int rsn = SQX_ExitReason((long)posid, px, '
        + trailing_on + ');')
    add('         FileWrite(h, (string)posid, (string)in_time[k], (string)t, side,')
    add("                   DoubleToString(in_price[k], SQX_Digits()),")
    add("                   DoubleToString(px, SQX_Digits()),")
    add("                   DoubleToString(in_lots[k], 2),")
    add("                   DoubleToString(_com, 2), DoubleToString(_swap, 2),")
    add("                   DoubleToString(_profit, 2), IntegerToString(rsn), SYM(),")
    add("                   (string)InpMagic);")
    add("         pos_ids[k] = 0;")
    add("         break;")
    add("      }")
    add("   }")
    add("   FileFlush(h);")
    add("   FileClose(h);")
    add("}")
    add("")
    for i, ref in enumerate(unique):
        add(f"int h_{i} = INVALID_HANDLE;  // {ref.block}")
    for role in atr_roles:
        add(f"int h_atr_{role} = INVALID_HANDLE;")
    add("")
    for ui, bi in buffer_keys:
        add(f"double buf_{ui}_{bi}[{3 + buffer_shift(ui)}];")
    add("")
    add("int OnInit()")
    add("{")
    def add_icustom(var: str, block: str, args: str) -> None:
        for k, path in enumerate(_resource_paths(block, indicator_dir)):
            res = path.replace("\\", "\\\\")
            if k == 0:
                add(f'   {var} = iCustom(SYM(), InpTimeframe, "{res}"{args});')
            else:
                add(f'   if({var} == INVALID_HANDLE) {var} = iCustom(SYM(), InpTimeframe, "{res}"{args});')
        add(f'   if({var} == INVALID_HANDLE) Print("SQX: could not attach {block}");')

    for i, ref in enumerate(unique):
        params = ", ".join(ref_input_names.get(i, []))
        args = f", {params}" if params else ""
        add_icustom(f"h_{i}", ref.block, args)
    for role in atr_roles:
        period_var = atr_period_vars[role]
        add_icustom(f"h_atr_{role}", "SqATR", f", {period_var}")
    add("   trade.SetExpertMagicNumber(InpMagic);")
    add("   trade.SetDeviationInPoints(InpDeviation);")
    add("   return INIT_SUCCEEDED;")
    add("}")
    add("")
    add("void OnDeinit(const int reason)")
    add("{")
    add("}")
    add("")
    add("void OnTick()")
    add("{")
    add("   static datetime lastSignalBar = 0;")
    add("   static datetime lastM1Bar = 0;")
    add("   static long barIndex = 0;")
    add("   static long cooldownUntil = -1000000;")
    add("   static ulong lastTicket = 0;")
    add("   static long entryBar = 0;")
    add("   static bool eaClosing = false;")
    add("   static bool longSignal = false;")
    add("   static bool shortSignal = false;")
    add("   static bool exitLongSignal = false;")
    add("   static bool exitShortSignal = false;")
    add("   static double slLevel = 0.0;")
    add("   static double trailLevel = 0.0;")
    for role in atr_roles:
        add(f"   static double atr_{role} = 0.0;")
    add("")
    add("   datetime curM1 = iTime(SYM(), PERIOD_M1, 0);")
    add("   if(curM1 == 0) return;")
    add("   bool newM1Bar = (curM1 != lastM1Bar);")
    add("   long prevBar = barIndex;")
    add("   if(newM1Bar)")
    add("   {")
    add("      lastM1Bar = curM1;")
    add("      barIndex++;")
    add("   }")
    add("")
    add("   datetime curSignal = iTime(SYM(), InpTimeframe, 0);")
    add("   bool newSignalBar = false;")
    add("   if(curSignal != 0 && curSignal != lastSignalBar)")
    add("   {")
    add("      lastSignalBar = curSignal;")
    add("      newSignalBar = true;")
    add("   }")
    add("")
    add("   ulong posTicket = SQX_PosTicket();")
    # A position that vanished without the EA closing it was taken out by the
    # broker (stop loss, take profit or trailing stop).  The engine cools down
    # after every exit, including those, so do the same here.
    add("   if(posTicket == 0 && lastTicket != 0)")
    add("   {")
    add("      if(!eaClosing) cooldownUntil = (newM1Bar ? prevBar : barIndex) + InpCooldownBars;")
    add("      eaClosing = false;")
    add("      lastTicket = 0;")
    add("   }")
    add("   if(posTicket != 0) SQX_Track(posTicket);")
    add("")
    # Trailing moves once per M1 bar, from the previous bar's close and the ATR
    # known at the start of that bar (the engine's end-of-bar update).  This
    # runs before the new signal bar refreshes ATR so the two timelines match.
    allow_long = "InpTradeLong"
    allow_short = "InpTradeShort"
    add(f"   if(newM1Bar && posTicket != 0 && {trailing_on})")
    add("   {")
    add(f"      double trailDist = {trail_dist_expr};")
    add("      double prevClose = iClose(SYM(), PERIOD_M1, 1);")
    add("      if(trailDist > 0.0 && prevClose > 0.0)")
    add("      {")
    add("         long posType = (long)PositionGetInteger(POSITION_TYPE);")
    add("         if(posType == POSITION_TYPE_BUY)")
    add("         {")
    add("            double cand = prevClose - trailDist;")
    add("            if(cand > trailLevel) trailLevel = cand;")
    add(f"            if({sl_on} && trailLevel < slLevel) trailLevel = slLevel;")
    add("         }")
    add("         else")
    add("         {")
    add("            double cand = prevClose + trailDist;")
    add("            if(trailLevel == 0.0 || cand < trailLevel) trailLevel = cand;")
    add(f"            if({sl_on} && trailLevel > slLevel) trailLevel = slLevel;")
    add("         }")
    add("         if(trailLevel > 0.0)")
    add("         {")
    add("            double posSL = PositionGetDouble(POSITION_SL);")
    add("            double posTP = PositionGetDouble(POSITION_TP);")
    add("            double bid = SymbolInfoDouble(SYM(), SYMBOL_BID);")
    add("            double ask = SymbolInfoDouble(SYM(), SYMBOL_ASK);")
    add("            if(posType == POSITION_TYPE_BUY && trailLevel < bid && trailLevel != posSL)")
    add("               trade.PositionModify(posTicket, trailLevel, posTP);")
    add("            else if(posType == POSITION_TYPE_SELL && trailLevel > ask && trailLevel != posSL)")
    add("               trade.PositionModify(posTicket, trailLevel, posTP);")
    add("         }")
    add("      }")
    add("   }")
    add("")
    # Refresh indicators, ATR and signals only on a new signal bar.  Signals
    # are consumed on the first M1 bar of that signal bar, never latched for
    # later M1 bars, because the engine places them on exactly one M1 bar.
    add("   if(newSignalBar)")
    add("   {")
    for ui, bi in buffer_keys:
        # CopyBuffer starts at bar shift 1 (last closed signal bar); copy enough
        # bars for the deepest shifted condition.
        add(f"      if(CopyBuffer(h_{ui}, {bi}, 1, {3 + buffer_shift(ui)}, buf_{ui}_{bi}) <= 0) return;")
    add("")
    for role in atr_roles:
        add(f"      if(h_atr_{role} != INVALID_HANDLE)")
        add("      {")
        add(f"         double ab_{role}[];")
        add(f"         if(CopyBuffer(h_atr_{role}, 0, 1, 1, ab_{role}) > 0) atr_{role} = ab_{role}[0];")
        add("      }")
    add("")
    add(f"      longSignal = ({long_expr});")
    add(f"      shortSignal = ({short_expr});")
    add(f"      exitLongSignal = ({exit_long_expr});")
    add(f"      exitShortSignal = ({exit_short_expr});")
    add("   }")
    add("")
    add("   if(!newM1Bar) return;")
    add("")
    add("   MqlDateTime dt;")
    add("   TimeToStruct((datetime)(curM1 - InpServerOffsetHours * 3600), dt);")
    add("   int hour = dt.hour;")
    add("   int minute = dt.min;")
    add(f"   bool sessionOk = {session_check};")
    add(f"   bool dayOk = {day_check};")
    add("   bool entryOk = sessionOk && dayOk;")
    add("")
    # Open-position exits at the M1 bar open, in the engine's priority order:
    # forced session close, max bars, indicator exit, opposite-signal reverse.
    add("   if(posTicket != 0)")
    add("   {")
    add("      long posType = (long)PositionGetInteger(POSITION_TYPE);")
    add("      if(InpCloseAtSessionEnd && InpSessionStartHour != InpSessionEndHour && hour == InpSessionEndHour && minute == 0 && dayOk)")
    add("      {")
    add("         eaClosing = true;")
    add("         SQX_Close(posTicket, 6);")
    add("         cooldownUntil = barIndex + InpCooldownBars;")
    add("         posTicket = 0;")
    add("      }")
    add("      else if(InpMaxBarsInTrade > 0 && (barIndex - entryBar) >= InpMaxBarsInTrade)")
    add("      {")
    add("         eaClosing = true;")
    add("         SQX_Close(posTicket, 7);")
    add("         cooldownUntil = barIndex + InpCooldownBars;")
    add("         posTicket = 0;")
    add("      }")
    add("      if(posTicket != 0 && newSignalBar && InpUseExitSignals)")
    add("      {")
    add("         if((posType == POSITION_TYPE_BUY && exitLongSignal)")
    add("            || (posType == POSITION_TYPE_SELL && exitShortSignal))")
    add("         {")
    add("            eaClosing = true;")
    add("            SQX_Close(posTicket, 4);")
    add("            cooldownUntil = barIndex + InpCooldownBars;")
    add("            posTicket = 0;")
    add("         }")
    add("         else if(InpReverseOnOpposite && entryOk && ((posType == POSITION_TYPE_BUY && shortSignal)")
    add("            || (posType == POSITION_TYPE_SELL && longSignal)))")
    add("         {")
    add("            eaClosing = true;")
    add("            SQX_Close(posTicket, 5);")
    add("            cooldownUntil = barIndex - 1;")
    add("            posTicket = 0;")
    add("         }")
    add("      }")
    add("   }")
    add("")
    # Fresh entries: only at the M1 bar where a signal bar closes, inside the
    # session, and strictly after the cooldown bar.
    add("   if(posTicket == 0 && newSignalBar && entryOk && barIndex > cooldownUntil)")
    add("   {")
    add("      if(!longSignal && !shortSignal) return;")
    add(f"      double slDist = {sl_expr};")
    add(f"      double tpDist = {tp_expr};")
    add(f"      double trailDist = {trail_dist_expr};")
    add("      if(" + sl_on + " && slDist <= 0.0) return;")
    add("      if(" + tp_on + " && tpDist <= 0.0) return;")
    add(f"      if({trailing_on} && trailDist <= 0.0) return;")
    add("      double riskDist = (" + sl_on + " && slDist > 0.0) ? slDist : (InpRiskAtrMult * atr_risk);")
    add("      if(riskDist <= 0.0) riskDist = slDist;")
    add(f"      if({allow_long} && longSignal)")
    add("      {")
    add("         double ask = SymbolInfoDouble(SYM(), SYMBOL_ASK);")
    add(f"         double sl = ({sl_on} ? ask - slDist : 0.0);")
    add(f"         double tp = ({tp_on} ? ask + tpDist : 0.0);")
    add("         if(trade.Buy(SQX_Lots(riskDist), SYM(), ask, sl, tp, \"SQX\"))")
    add("         {")
    add("            lastTicket = SQX_PosTicket();")
    add("            entryBar = barIndex;")
    add("            slLevel = sl;")
    add(f"            trailLevel = ({trailing_on} ? ask - trailDist : 0.0);")
    add("            eaClosing = false;")
    add("         }")
    add("      }")
    add(f"      else if({allow_short} && shortSignal)")
    add("      {")
    add("         double bid = SymbolInfoDouble(SYM(), SYMBOL_BID);")
    add(f"         double sl = ({sl_on} ? bid + slDist : 0.0);")
    add(f"         double tp = ({tp_on} ? bid - tpDist : 0.0);")
    add("         if(trade.Sell(SQX_Lots(riskDist), SYM(), bid, sl, tp, \"SQX\"))")
    add("         {")
    add("            lastTicket = SQX_PosTicket();")
    add("            entryBar = barIndex;")
    add("            slLevel = sl;")
    add(f"            trailLevel = ({trailing_on} ? bid + trailDist : 0.0);")
    add("            eaClosing = false;")
    add("         }")
    add("      }")
    add("   }")
    add("}")
    add("")
    add("double OnTester()")
    add("{")
    add("   SQX_WriteJournalFromHistory();")
    add("   return 0.0;")
    add("}")
    add("")
    return "\n".join(L)


def _module_code(spec: dict[str, Any], strategy_id: str, index: int,
                 indicator_dir: str = "", group_prefix: str = "",
                 default_symbol: str = "") -> str:
    """Render one strategy as a namespaced module (prefixed identifiers,
    suffixed OnInit/OnTick/...) so several of them can be combined into a
    single master Expert Advisor."""
    code = build_ea(spec, strategy_id, indicator_dir=indicator_dir,
                    group_prefix=group_prefix,
                    default_symbol=default_symbol)
    # The master header defines these once.  A copy per module makes the
    # compiler reject duplicate #property/enum declarations.
    filtered: list[str] = []
    for line in code.splitlines():
        stripped = line.strip()
        if stripped.startswith("#property "):
            continue
        if stripped == "#include <Trade\\Trade.mqh>":
            continue
        if stripped.startswith("enum ENUM_SQX_SIZING "):
            continue
        filtered.append(line)
    code = "\n".join(filtered)
    # Suffix the lifecycle entry points so they do not collide across
    # strategies.
    code = code.replace("int OnInit()", f"int s{index}_OnInit()")
    code = code.replace("void OnDeinit(const int reason)",
                        f"void s{index}_OnDeinit(const int reason)")
    code = code.replace("void OnTick()", f"void s{index}_OnTick()")
    code = code.replace("double OnTester()", f"double s{index}_OnTester()")
    # Prefix the top-level identifiers (inputs, handles, buffers, helpers)
    # that must be unique per strategy.
    for token in ("trade", "SYM", "SQX_JournalName",
                  "SQX_WriteJournalFromHistory", "SQX_PosTicket", "SQX_Lots",
                  "SQX_PipValue", "SQX_Digits", "SQX_Point", "SQX_PipSize",
                  "SQX_ContractSize", "SQX_Close", "SQX_SetReason", "SQX_Track",
                  "SQX_Lag", "SQX_Hour", "SQX_Weekday", "SQX_Month",
                  "SQX_ExitReason", "g_rsn_id", "g_rsn_code", "g_rsn_n",
                  "g_trk_id", "g_trk_sl0", "g_trk_sl", "g_trk_tp", "g_trk_n"):
        code = re.sub(r"\b" + token + r"\b", f"s{index}_{token}", code)
    code = re.sub(r"\bInp([A-Za-z0-9_]+)\b", rf"s{index}_Inp\1", code)
    code = re.sub(r"\bh_(\d+)\b", rf"s{index}_h_\1", code)
    code = re.sub(r"\bh_atr_([A-Za-z0-9_]+)\b", rf"s{index}_h_atr_\1", code)
    code = re.sub(r"\bbuf_(\d+)_(\d+)\b", rf"s{index}_buf_\1_\2", code)
    return code


def _scale_portfolio_spec(spec: dict[str, Any], factor: float) -> dict[str, Any]:
    """Scale a strategy's position-sizing inputs by its portfolio weight."""
    out = copy.deepcopy(spec or {})
    factor = max(0.0, float(factor))
    risk = out.setdefault("risk", {})
    # Scale only percentage-based sizing modes by the portfolio weight; fixed
    # lot is left untouched so weights act through risk_percent/lot_per_10k.
    for key, default in (("risk_percent", 1.0),
                         ("lot_per_10k", 0.1), ("fixed_risk_money", 100.0)):
        risk[key] = float(risk.get(key, default) or default) * factor
    return out


def build_portfolio_ea(specs: list[dict[str, Any]],
                       strategy_ids: list[str],
                       indicator_dir: str = "",
                       weights: dict[str, float] | None = None,
                       exposure: float = 1.0,
                       symbols: dict[str, str] | None = None) -> str:
    """Combine several strategy specs into one multi-symbol master EA.

    Each strategy keeps its own inputs, indicators, magic number, timeframe and
    symbol.  The default ``InpSymbol`` comes from the strategy spec (or the
    optional ``symbols`` map keyed by strategy id), so one EA can trade a
    portfolio across several symbols; empty means the chart symbol.  When
    ``weights`` is given, each module's position sizing is scaled by its
    portfolio weight times ``exposure``.
    """
    items = list(zip(specs, strategy_ids))
    modules = []
    for i, (spec, sid) in enumerate(items):
        factor = float(exposure or 1.0)
        if weights is not None:
            factor *= float(weights.get(sid, 0.0))
            spec = _scale_portfolio_spec(spec or {}, factor)
        default_symbol = str((symbols or {}).get(sid) or
                             (spec or {}).get("symbol") or "").strip()
        modules.append(_module_code(
            spec or {}, sid, i, indicator_dir,
            group_prefix=f"Strategy {i + 1} [{sid}] - ",
            default_symbol=default_symbol))

    L: list[str] = []
    L.append("//+------------------------------------------------------------------+")
    L.append("//| SQX portfolio master Expert Advisor")
    L.append(f"//| combines {len(items)} strategies")
    L.append("//+------------------------------------------------------------------+")
    L.append('#property copyright "SQX Strategy Lab"')
    L.append('#property version   "1.10"')
    L.append("#include <Trade\\Trade.mqh>")
    L.append("enum ENUM_SQX_SIZING { SQX_FIXED_LOT=0, SQX_RISK_PERCENT=1, SQX_LOT_PER_10K=2, SQX_FIXED_RISK=3 };")
    L.append("")
    for m in modules:
        L.append(m)
        L.append("")
    L.append("int OnInit()")
    L.append("{")
    for i in range(len(items)):
        # Make sure every module symbol is available in Market Watch.
        L.append(f"   if(!SymbolSelect(s{i}_SYM(), true))")
        L.append(f"      Print(\"SQX: cannot add symbol \", s{i}_SYM(), \" to Market Watch\");")
        L.append(f"   if(s{i}_OnInit() != INIT_SUCCEEDED) return INIT_FAILED;")
    L.append("   return INIT_SUCCEEDED;")
    L.append("}")
    L.append("")
    L.append("void OnDeinit(const int reason)")
    L.append("{")
    L.append("}")
    L.append("")
    L.append("void OnTick()")
    L.append("{")
    for i in range(len(items)):
        L.append(f"   s{i}_OnTick();")
    L.append("}")
    L.append("")
    L.append("double OnTester()")
    L.append("{")
    for i in range(len(items)):
        L.append(f"   s{i}_OnTester();")
    L.append("   return 0.0;")
    L.append("}")
    L.append("")
    return "\n".join(L)
