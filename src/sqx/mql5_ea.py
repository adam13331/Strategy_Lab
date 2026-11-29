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


# The shipped SQ indicator sources, used to find out how many inputs each
# MQL5 indicator really declares. Passing an argument an indicator does not
# have makes iCustom fail to load it (SqKAMA has no applied-price input).
_SQ_SOURCE = Path(__file__).resolve().parents[2] / "data" / "sq_source"

# Indicators whose MQL5 source pins the applied price with
# ``#property indicator_applied_price`` and takes no price input: the engine
# has to use that same price or the two sides compute different values.
_FIXED_APPLIED_PRICE = {"SqKAMA": 2}  # PRICE_OPEN


def _mql5_input_count(indicator: str) -> int | None:
    try:
        text = (_SQ_SOURCE / f"{indicator}.mq5").read_text(errors="ignore")
    except OSError:
        return None
    return sum(1 for line in text.splitlines() if line.strip().startswith("input "))


def _params_list(cond: dict[str, Any]) -> str:
    ind = INDICATORS[cond["indicator"]]
    params = list(ind.params)
    declared = _mql5_input_count(cond["indicator"])
    if declared:  # 0 means the source is a stub, not "takes no inputs"
        params = params[:declared]
    vals = []
    for p in params:
        v = cond["params"].get(p.name, p.default)
        if p.name.lower() == "price":
            # Specs carry SQX's own price codes (66, 130, 162, 194), which are
            # not ENUM_APPLIED_PRICE values: MT5 warns and falls back to a
            # different price, so the indicator no longer matches the engine.
            # The engine resolves anything outside 1..7 as close; do the same.
            try:
                iv = int(round(float(v)))
            except (TypeError, ValueError):
                iv = 1
            vals.append(str(iv if 1 <= iv <= 7 else 1))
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
        ind = INDICATORS.get(cond.get("indicator") or "")
        params = cond.get("params")
        if not ind or not isinstance(params, dict):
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
            fixed = _FIXED_APPLIED_PRICE.get(cond.get("indicator") or "")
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


def _buffer_index(cond: dict[str, Any]) -> int:
    ind = INDICATORS[cond["indicator"]]
    for i, o in enumerate(ind.outputs):
        if o.key == cond["output"]:
            return o.buffer if o.buffer is not None else i
    return 0


def _rhs(cond: dict[str, Any], shift: int) -> str:
    """Right hand side of a condition at the given bar shift (1 = last closed)."""
    kind = cond["operand"]["kind"]
    if kind == "price":
        return f"iClose(SYM(), InpTimeframe, {shift})"
    if kind == "level":
        return _num(cond["operand"]["value"])
    return "0"


def _magic(strategy_id: str) -> int:
    raw = hashlib.sha1(strategy_id.encode()).hexdigest()[:6]
    return int(raw, 16) % 90000000 + 1000000


def build_ea(spec: dict[str, Any], strategy_id: str = "sqx_strategy",
             indicator_dir: str = "") -> str:
    """Render an EA. ``indicator_dir`` is the folder under MQL5/Indicators
    that holds the exported SQX indicators (empty when they sit in the root)."""
    spec = sanitize_spec(spec)
    plan_symbol = spec.get("symbol", "") or ""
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
    for c in long_conds + short_conds + exit_conds:
        ind_id = c.get("indicator")
        if ind_id and ind_id not in INDICATORS:
            raise ValueError(
                f"Indicator '{ind_id}' has no validated MQL5 implementation; "
                "export is blocked. Implement or disable it first.")

    # One handle per (indicator, params) pair; one buffer array per output used.
    unique: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for c in long_conds + short_conds + exit_conds:
        key = (c["indicator"], tuple(sorted(c["params"].items())))
        if key not in seen:
            seen.add(key)
            unique.append(c)

    def key_index(c: dict[str, Any]) -> tuple[int, int]:
        key = (c["indicator"], tuple(sorted(c["params"].items())))
        for i, u in enumerate(unique):
            if (u["indicator"], tuple(sorted(u["params"].items()))) == key:
                return i, _buffer_index(c)
        return 0, 0

    buffer_keys: list[tuple[int, int]] = []
    for c in long_conds + short_conds + exit_conds:
        kb = key_index(c)
        if kb not in buffer_keys:
            buffer_keys.append(kb)

    def cond_expr(c: dict[str, Any]) -> str:
        ui, bi = key_index(c)
        arr = f"buf_{ui}_{bi}"
        # lag_N shifts every read back onto the bar the engine evaluated.
        last = f"{arr}[1-lag_{ui}]"
        prev = f"{arr}[2-lag_{ui}]"
        op = c["operator"]
        if op == "is_true":
            return f"({last} > 0.5)"
        if c["operand"]["kind"] not in ("price", "level"):
            return "false"
        if op == "gt":
            return f"({last} > {_rhs(c, 1)})"
        if op in ("ge", "gte"):
            return f"({last} >= {_rhs(c, 1)})"
        if op == "lt":
            return f"({last} < {_rhs(c, 1)})"
        if op in ("le", "lte"):
            return f"({last} <= {_rhs(c, 1)})"
        if op == "cross_above":
            return f"({last} > {_rhs(c, 1)} && {prev} <= {_rhs(c, 2)})"
        if op == "cross_below":
            return f"({last} < {_rhs(c, 1)} && {prev} >= {_rhs(c, 2)})"
        return "false"

    def run_expr(conds: list[dict[str, Any]]) -> str:
        return " && ".join(cond_expr(c) for c in conds) if conds else "true"

    # An empty condition list means "no signal" in the engine, not "always".
    # Generating `true` for an empty exit list made every exported EA close a
    # position on the first tick after it opened.
    long_expr = run_expr(long_conds) if long_conds else "false"
    short_expr = run_expr(short_conds) if short_conds else "false"
    exit_long_expr = run_expr(exit_long_conds) if exit_long_conds else "false"
    exit_short_expr = run_expr(exit_short_conds) if exit_short_conds else "false"

    sl = ex.get("stop_loss", {}) or {}
    tp = ex.get("take_profit", {}) or {}
    tr = ex.get("trailing", {}) or {}
    max_bars = int(ex.get("max_bars_in_trade", 0) or 0)
    close_session = bool(session.get("close_at_end", True))
    start_hour = int(session.get("start_hour", 0))
    end_hour = int(session.get("end_hour", 23))
    days = session.get("days", [0, 1, 2, 3, 4]) or []

    # ATR periods actually needed by SL, TP and trailing.
    atr_periods: set[int] = set()
    for pol, on in ((sl, sl.get("type") == "atr"),
                    (tp, tp.get("type") == "atr"),
                    (tr, tr.get("mode") == "use")):
        if on:
            atr_periods.add(int(pol.get("atr_period", 14) or 14))
    # trailing_period is referenced in the (possibly disabled) trailing block,
    # so its handle/variable must always exist.
    atr_periods.add(int(tr.get("atr_period", 14) or 14))

    def policy_dist(pol: dict[str, Any]) -> str:
        if pol.get("mode") in (None, "none"):
            return "0"
        if pol.get("type") == "fixed":
            return f"(({_num(pol.get('pips', 0))}) * InpPipSize)"
        if pol.get("type") == "atr":
            period = int(pol.get("atr_period", 14) or 14)
            return f"({_num(pol.get('atr_mult', 1))} * atr_{period})"
        return "0"

    sl_expr = policy_dist(sl)
    tp_expr = policy_dist(tp)
    trailing_on = "true" if tr.get("mode") == "use" else "false"
    trailing_mult = _num(tr.get("atr_mult", 1))
    trailing_period = int(tr.get("atr_period", 14) or 14)

    if start_hour <= end_hour:
        session_check = f"(hour >= {start_hour} && hour < {end_hour})"
    else:
        session_check = f"(hour >= {start_hour} || hour < {end_hour})"
    if days:
        # SQX day 0 = Monday; MqlDateTime.day_of_week 0 = Sunday.
        mql_days = sorted({(int(d) + 1) % 7 for d in days})
        day_check = "(" + " || ".join(f"dt.day_of_week == {d}" for d in mql_days) + ")"
    else:
        day_check = "true"

    reverse = (ex.get("opposite_signal") or "ignore") == "reverse"

    prefix = indicator_dir.strip().strip("\\/")
    fixed_lot = _num(risk.get("fixed_lot", 0.1) or 0.1)
    # Sizing mode baked in as the input default; the tester's .set overrides it,
    # so one compiled EA can be re-run at another method without a recompile.
    sizing_mode = str(risk.get("sizing") or "fixed_lot").strip().lower()
    if sizing_mode not in ("fixed_lot", "risk_percent", "lot_per_10k"):
        sizing_mode = "fixed_lot"
    sizing_enum = {"fixed_lot": "SQX_FIXED_LOT",
                   "risk_percent": "SQX_RISK_PERCENT",
                   "lot_per_10k": "SQX_LOT_PER_10K"}[sizing_mode]
    risk_pct = _num(risk.get("risk_percent", 1.0) or 1.0)
    lot_per_10k = _num(risk.get("lot_per_10k", 0.1) or 0.1)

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
    add("")
    tf_const = TF_ENUM.get(str(plan_tf).upper(), "PERIOD_CURRENT")
    add('input string          InpSymbol    = "";              // Symbol (empty = chart symbol)')
    add(f"input ENUM_TIMEFRAMES InpTimeframe = {tf_const};  // Signal timeframe (generated on {plan_tf})")
    add("enum ENUM_SQX_SIZING { SQX_FIXED_LOT=0, SQX_RISK_PERCENT=1, SQX_LOT_PER_10K=2 };")
    add("")
    add(f"input double          InpLots      = {fixed_lot};      // Fixed lot size")
    add(f"input ENUM_SQX_SIZING InpSizing    = {sizing_enum};  // Position sizing")
    add(f"input double          InpRiskPercent = {risk_pct};    // Risk % per trade (needs a stop loss)")
    add(f"input double          InpLotsPer10K  = {lot_per_10k};    // Lots per 10k balance (no stop loss)")
    add("input int             InpServerOffsetHours = 0;      // Broker time minus data time (hours)")
    add(f"input int             InpMagic     = {_magic(strategy_id)};  // Magic number")
    add("input ulong           InpDeviation = 30;               // Max deviation (points)")
    # instrument / cost inputs (baked from the stored instrument record, or
    # inferred when the symbol has none; overridable in the tester)
    from .store import store as _store
    try:
        _inst = _store.instrument(plan_symbol) if plan_symbol else None
    except Exception:  # noqa: BLE001 - export must work without a database
        _inst = None
    inst = _inst or infer(plan_symbol or "UNKNOWN")
    pip_size_val = float(inst["pip_size"])
    contract_val = float(inst["contract_size"])
    digits_val = int(inst["digits"])
    spread_val = float((risk.get("spread_pips", 0) or 0))
    slip_val = float((risk.get("slippage_pips", 0) or 0))
    comm_val = float((risk.get("commission_per_lot", 0) or 0))
    # The engine counts the cooldown in base (M1) bars; the EA ticks it down
    # once per signal bar, so 480 M1 bars on M30 must become 16 signal bars
    # rather than 480 (which silently meant ten days instead of eight hours).
    cooldown_base = int(ex.get("cooldown_bars", 0) or 0)
    tf_minutes = TF_MINUTES.get(str(plan_tf).upper(), 1)
    cooldown_val = (int(math.ceil(cooldown_base / tf_minutes))
                    if tf_minutes > 1 else cooldown_base)
    add(f"input double          InpPipSize        = {_num(pip_size_val)};  // Pip size (instrument)")
    add(f"input double          InpContractSize   = {_num(contract_val)};  // Contract size (units/price point)")
    add(f"input int             InpDigits        = {digits_val};         // Price digits (instrument)")
    add(f"input double          InpSpreadPips     = {_num(spread_val)};    // Spread (pips)")
    add(f"input double          InpSlippagePips  = {_num(slip_val)};     // Slippage (pips)")
    add(f"input double          InpCommissionPerLot = {_num(comm_val)};  // Commission per lot")
    add(f"input int             InpCooldownBars   = {cooldown_val};      // Cooldown (signal bars)")
    add("input bool            InpJournal   = true;             // Write a trade journal")
    add('input string          InpTradesFile = "";             // Journal name (empty = sqx_<magic>_trades.csv)')
    add("")
    add('string SYM() { return (InpSymbol == "" ? _Symbol : InpSymbol); }')
    add("")
    add("//--- How many bars behind the indicator buffers are ------------------")
    add("// At the first tick of a new bar a custom indicator has not recalculated")
    add("// for it yet, so buffer index 0 still holds the bar that just closed and")
    add("// every fixed index would be read one bar too old. The lag is measured")
    add("// against the chart's own bar count and folded into the indices below.")
    add("int SQX_Lag(int handle)")
    add("{")
    add("   int calc = BarsCalculated(handle);")
    add("   int all = Bars(SYM(), InpTimeframe);")
    add("   if(calc <= 0 || all <= 0 || calc >= all) return 0;")
    add("   int lag = all - calc;")
    add("   return (lag > 2 ? 2 : lag);")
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
    add("double SQX_PipValue()")
    add("{")
    add("   double ts = SymbolInfoDouble(SYM(), SYMBOL_TRADE_TICK_SIZE);")
    add("   double tv = SymbolInfoDouble(SYM(), SYMBOL_TRADE_TICK_VALUE);")
    add("   if(ts > 0.0 && tv > 0.0 && InpPipSize > 0.0) return tv * (InpPipSize / ts);")
    add("   return InpPipSize * InpContractSize;")
    add("}")
    add("")
    add("double SQX_Lots(double slDist)")
    add("{")
    add("   double balance = AccountInfoDouble(ACCOUNT_BALANCE);")
    add("   double lots = InpLots;")
    add("   if(InpSizing == SQX_RISK_PERCENT)")
    add("   {")
    add("      double pipv = SQX_PipValue();")
    add("      double slPips = (InpPipSize > 0.0 ? slDist / InpPipSize : 0.0);")
    add("      if(balance > 0.0 && slPips > 0.0 && pipv > 0.0)")
    add("         lots = balance * InpRiskPercent / 100.0 / (slPips * pipv);")
    add("      else if(balance > 0.0 && InpLotsPer10K > 0.0)")
    add("         lots = InpLotsPer10K * balance / 10000.0;")
    add("   }")
    add("   else if(InpSizing == SQX_LOT_PER_10K)")
    add("   {")
    add("      if(balance > 0.0) lots = InpLotsPer10K * balance / 10000.0;")
    add("   }")
    add("   double step = SymbolInfoDouble(SYM(), SYMBOL_VOLUME_STEP);")
    add("   if(step <= 0.0) step = 0.01;")
    add("   double vmin = SymbolInfoDouble(SYM(), SYMBOL_VOLUME_MIN);")
    add("   double vmax = SymbolInfoDouble(SYM(), SYMBOL_VOLUME_MAX);")
    add("   lots = MathFloor(lots / step + 0.0000001) * step;")
    add("   if(vmin > 0.0 && lots < vmin) lots = vmin;")
    add("   if(vmax > 0.0 && lots > vmax) lots = vmax;")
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
    add("   double tol = InpPipSize * 0.5;")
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
        + ('true' if trailing_on == "true" else 'false') + ');')
    add('         FileWrite(h, (string)posid, (string)in_time[k], (string)t, side,')
    add("                   DoubleToString(in_price[k], _Digits),")
    add("                   DoubleToString(px, _Digits),")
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
    for i, c in enumerate(unique):
        add(f"int h_{i} = INVALID_HANDLE;  // {c['indicator']}")
    for period in sorted(atr_periods):
        add(f"int h_atr_{period} = INVALID_HANDLE;")
    add("")
    for ui, bi in buffer_keys:
        add(f"double buf_{ui}_{bi}[3];")
    add("")
    add("int OnInit()")
    add("{")
    for i, c in enumerate(unique):
        resource = f"{prefix}\\{c['indicator']}" if prefix else c["indicator"]
        resource = resource.replace("\\", "\\\\")
        params = _params_list(c)
        args = f", {params}" if params else ""
        add(f'   h_{i} = iCustom(SYM(), InpTimeframe, "{resource}"{args});')
        add(f'   if(h_{i} == INVALID_HANDLE) Print("SQX: could not attach {c["indicator"]}");')
    for period in sorted(atr_periods):
        add(f"   h_atr_{period} = iATR(SYM(), InpTimeframe, {period});")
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
    add("   static ulong lastTicket = 0;")
    add("   static int barsInTrade = 0;")
    add("   static int cooldownLeft = 0;")
    add("   static bool eaClosing = false;")
    add("   static bool longSignal = false;")
    add("   static bool shortSignal = false;")
    add("   static bool exitLongSignal = false;")
    add("   static bool exitShortSignal = false;")
    add("   static bool canEnter = false;")
    for period in sorted(atr_periods):
        add(f"   static double atr_{period} = 0.0;")
    add("")
    # Keep the per-tick path small: one timeseries read, the cooldown tick,
    # and a position lookup. Signals are refreshed once per signal bar; a flat
    # EA exits before any position, session or indicator work.
    add("   datetime curM1 = iTime(SYM(), PERIOD_M1, 0);")
    add("   if(curM1 == 0) return;")
    add("   bool newM1Bar = (curM1 != lastM1Bar);")
    add("   if(newM1Bar)")
    add("   {")
    add("      lastM1Bar = curM1;")
    add("   }")
    add("")
    add("   bool newSignalBar = false;")
    add("   datetime curSignal = iTime(SYM(), InpTimeframe, 0);")
    add("   if(curSignal != 0 && curSignal != lastSignalBar)")
    add("   {")
    add("      lastSignalBar = curSignal;")
    add("      newSignalBar = true;")
    add("   }")
    add("")
    # Refresh indicators + signals only on a new signal bar.
    add("   if(newSignalBar)")
    add("   {")
    add("      if(cooldownLeft > 0) cooldownLeft--;")
    for ui, bi in buffer_keys:
        add(f"      if(CopyBuffer(h_{ui}, {bi}, 0, 3, buf_{ui}_{bi}) <= 0) return;")
    for ui, _c in enumerate(unique):
        add(f"      int lag_{ui} = SQX_Lag(h_{ui});")
    add("")
    for period in sorted(atr_periods):
        add(f"      if(h_atr_{period} != INVALID_HANDLE)")
        add("      {")
        add(f"         double ab_{period}[];")
        add(f"         if(CopyBuffer(h_atr_{period}, 0, 1, 1, ab_{period}) > 0) atr_{period} = ab_{period}[0];")
        add("      }")
    add("")
    add("      MqlDateTime dt;")
    add("      TimeToStruct((datetime)(curSignal - InpServerOffsetHours * 3600), dt);")
    add("      int hour = dt.hour;")
    add("      int minute = dt.min;")
    add(f"      bool sessionOk = {session_check};")
    add(f"      bool dayOk = {day_check};")
    add("")
    add(f"      longSignal = sessionOk && dayOk && ({long_expr});")
    add(f"      shortSignal = sessionOk && dayOk && ({short_expr});")
    add(f"      exitLongSignal = ({exit_long_expr});")
    add(f"      exitShortSignal = ({exit_short_expr});")
    add("      canEnter = (SQX_PosTicket() == 0);")
    add("   }")
    add("")
    add("   ulong posTicket = SQX_PosTicket();")
    # A position that vanished without the EA closing it was taken out by the
    # broker (stop loss or take profit). The engine cools down after every
    # exit, including those, so do the same here.
    add("   if(posTicket == 0 && lastTicket != 0)")
    add("   {")
    add("      if(!eaClosing) cooldownLeft = InpCooldownBars;")
    add("      eaClosing = false;")
    add("      lastTicket = 0;")
    add("   }")
    add("   if(posTicket != 0) SQX_Track(posTicket);")
    add("")
    # Flat: the only possible action is an entry, and only from a signal that
    # arrived while flat. Without this a signal latched for two bars can fire
    # mid-bar right after an exit, at a price the engine never trades.
    add("   if(posTicket == 0 && canEnter)")
    add("   {")
    add("      if(cooldownLeft > 0) return;")
    add("      if(!longSignal && !shortSignal) return;")
    add("")
    add(f"      double slDist = {sl_expr};")
    add(f"      double tpDist = {tp_expr};")
    allow_long = "true" if direction in ("long", "both") else "false"
    allow_short = "true" if direction in ("short", "both") else "false"
    add(f"      if({allow_long} && longSignal)")
    add("      {")
    add("         double ask = SymbolInfoDouble(SYM(), SYMBOL_ASK);")
    add("         double sl = (slDist > 0.0 ? ask - slDist : 0.0);")
    add("         double tp = (tpDist > 0.0 ? ask + tpDist : 0.0);")
    add('         trade.Buy(SQX_Lots(slDist), SYM(), ask, sl, tp, "SQX");')
    add("         longSignal = false;")
    add("         canEnter = false;")
    add("      }")
    add(f"      else if({allow_short} && shortSignal)")
    add("      {")
    add("         double bid = SymbolInfoDouble(SYM(), SYMBOL_BID);")
    add("         double sl = (slDist > 0.0 ? bid + slDist : 0.0);")
    add("         double tp = (tpDist > 0.0 ? bid - tpDist : 0.0);")
    add('         trade.Sell(SQX_Lots(slDist), SYM(), bid, sl, tp, "SQX");')
    add("         shortSignal = false;")
    add("         canEnter = false;")
    add("      }")
    add("      return;")
    add("   }")
    add("")
    # Open position: count M1 bars from the counter instead of iBarShift on
    # every tick, and keep trailing alone on the per-tick path.
    add("   if(posTicket != lastTicket)")
    add("   {")
    add("      lastTicket = posTicket;")
    add("      barsInTrade = 0;")
    add("   }")
    add("   if(newM1Bar) barsInTrade++;")
    add("")
    add("   long posType = (long)PositionGetInteger(POSITION_TYPE);")
    add("")
    add(f"   if({trailing_on})")
    add("   {")
    add(f"      double trailDist = {trailing_mult} * atr_{trailing_period};")
    add("      if(trailDist > 0.0)")
    add("      {")
    add("         double posSL = PositionGetDouble(POSITION_SL);")
    add("         double posTP = PositionGetDouble(POSITION_TP);")
    add("         if(posType == POSITION_TYPE_BUY)")
    add("         {")
    add("            double bid = SymbolInfoDouble(SYM(), SYMBOL_BID);")
    add("            double newSL = bid - trailDist;")
    add("            if(newSL > posSL && newSL < bid) trade.PositionModify(posTicket, newSL, posTP);")
    add("         }")
    add("         else")
    add("         {")
    add("            double ask = SymbolInfoDouble(SYM(), SYMBOL_ASK);")
    add("            double newSL = ask + trailDist;")
    add("            if((posSL == 0.0 || newSL < posSL) && newSL > ask) trade.PositionModify(posTicket, newSL, posTP);")
    add("         }")
    add("      }")
    add("   }")
    add("")
    add(f"   if({max_bars} > 0 && barsInTrade >= {max_bars})")
    add("   {")
    add("      eaClosing = true;")
    add("      SQX_Close(posTicket, 7);")
    add("      cooldownLeft = InpCooldownBars;")
    add("      return;")
    add("   }")
    if close_session:
        add("   MqlDateTime dt2;")
        add("   TimeToStruct((datetime)(curM1 - InpServerOffsetHours * 3600), dt2);")
        add(f"   if(dt2.hour == {end_hour} && dt2.min == 0)")
        add("   {")
        add("      eaClosing = true;")
        add("      SQX_Close(posTicket, 6);")
        add("      cooldownLeft = InpCooldownBars;")
        add("      return;")
        add("   }")
    if reverse:
        add("   if(newSignalBar && posType == POSITION_TYPE_BUY && shortSignal)")
        add("   {")
        add("      eaClosing = true;")
        add("      SQX_Close(posTicket, 5);")
        add("      cooldownLeft = 0;")
        add("   }")
        add("   if(newSignalBar && posType == POSITION_TYPE_SELL && longSignal)")
        add("   {")
        add("      eaClosing = true;")
        add("      SQX_Close(posTicket, 5);")
        add("      cooldownLeft = 0;")
        add("   }")
    add("   if((posType == POSITION_TYPE_BUY && exitLongSignal)")
    add("      || (posType == POSITION_TYPE_SELL && exitShortSignal))")
    add("   {")
    add("      eaClosing = true;")
    add("      SQX_Close(posTicket, 4);")
    add("      cooldownLeft = InpCooldownBars;")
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
                 indicator_dir: str = "") -> str:
    """Render one strategy as a namespaced module (prefixed identifiers,
    suffixed OnInit/OnTick/...) so several of them can be combined into a
    single master Expert Advisor."""
    code = build_ea(spec, strategy_id, indicator_dir=indicator_dir)
    # Suffix the lifecycle entry points so they do not collide across
    # strategies.
    code = code.replace("int OnInit()", f"int s{index}_OnInit()")
    code = code.replace("void OnDeinit(const int reason)",
                        f"void s{index}_OnDeinit(const int reason)")
    code = code.replace("void OnTick()", f"void s{index}_OnTick()")
    code = code.replace("double OnTester()", f"double s{index}_OnTester()")
    # Prefix the top-level identifiers (inputs, handles, buffers, helpers)
    # that must be unique per strategy.
    for token in ("trade", "SYM", "InpSymbol", "InpTimeframe", "InpLots",
                  "InpMagic", "InpDeviation", "InpPipSize", "InpContractSize",
                  "InpDigits", "InpSpreadPips", "InpSizing", "InpRiskPercent",
                  "InpLotsPer10K", "InpServerOffsetHours",
                  "InpSlippagePips", "InpCommissionPerLot", "InpCooldownBars",
                  "InpJournal", "InpTradesFile", "SQX_JournalName",
                  "SQX_WriteJournalFromHistory", "SQX_PosTicket", "SQX_Lots",
                  "SQX_PipValue", "SQX_Close", "SQX_SetReason", "SQX_Track",
                  "SQX_Lag", "SQX_ExitReason", "g_rsn_id", "g_rsn_code", "g_rsn_n",
                  "g_trk_id", "g_trk_sl0", "g_trk_sl", "g_trk_tp", "g_trk_n"):
        code = re.sub(r"\b" + token + r"\b", f"s{index}_{token}", code)
    code = re.sub(r"\bh_(\d+)\b", rf"s{index}_h_\1", code)
    code = re.sub(r"\bh_atr_(\d+)\b", rf"s{index}_h_atr_\1", code)
    code = re.sub(r"\bbuf_(\d+)_(\d+)\b", rf"s{index}_buf_\1_\2", code)
    return code


def build_portfolio_ea(specs: list[dict[str, Any]],
                       strategy_ids: list[str],
                       indicator_dir: str = "") -> str:
    """Combine several strategy specs into one master EA.

    Each strategy keeps its own inputs, indicators, magic number, symbol and
    timeframe; the master OnInit/OnTick simply call each module in turn, so a
    single compiled expert can drive a whole portfolio in the MT5 tester.
    """
    items = list(zip(specs, strategy_ids))
    modules = [_module_code(spec or {}, sid, i, indicator_dir)
               for i, (spec, sid) in enumerate(items)]

    L: list[str] = []
    L.append("//+------------------------------------------------------------------+")
    L.append("//| SQX portfolio master Expert Advisor")
    L.append(f"//| combines {len(items)} strategies")
    L.append("//+------------------------------------------------------------------+")
    for m in modules:
        L.append(m)
        L.append("")
    L.append("int OnInit()")
    L.append("{")
    for i in range(len(items)):
        L.append(f"   if(!s{i}_OnInit()) return INIT_FAILED;")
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
