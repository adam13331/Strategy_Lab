"""Export a strategy spec as an MQL5 Expert Advisor.

The generated EA reads its symbol and timeframe from inputs (``InpSymbol``,
``InpTimeframe``) instead of baking them in, so the same compiled file can be
attached to any chart or driven by the strategy tester.
"""

from __future__ import annotations

import hashlib
import re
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


def _params_list(cond: dict[str, Any]) -> str:
    ind = INDICATORS[cond["indicator"]]
    vals = []
    for p in ind.params:
        v = cond["params"].get(p.name, p.default)
        if p.choices or p.text:
            vals.append(f'"{v}"')
        elif p.integer:
            vals.append(str(int(round(float(v)))))
        else:
            vals.append(_num(v))
    return ", ".join(vals)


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
        op = c["operator"]
        if op == "is_true":
            return f"({arr}[1] > 0.5)"
        if c["operand"]["kind"] not in ("price", "level"):
            return "false"
        if op == "gt":
            return f"({arr}[1] > {_rhs(c, 1)})"
        if op in ("ge", "gte"):
            return f"({arr}[1] >= {_rhs(c, 1)})"
        if op == "lt":
            return f"({arr}[1] < {_rhs(c, 1)})"
        if op in ("le", "lte"):
            return f"({arr}[1] <= {_rhs(c, 1)})"
        if op == "cross_above":
            return f"({arr}[1] > {_rhs(c, 1)} && {arr}[2] <= {_rhs(c, 2)})"
        if op == "cross_below":
            return f"({arr}[1] < {_rhs(c, 1)} && {arr}[2] >= {_rhs(c, 2)})"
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
    add(f"input double          InpLots      = {fixed_lot};      // Fixed lot size")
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
    cooldown_val = int(ex.get("cooldown_bars", 0) or 0)
    add(f"input double          InpPipSize        = {_num(pip_size_val)};  // Pip size (instrument)")
    add(f"input double          InpContractSize   = {_num(contract_val)};  // Contract size (units/price point)")
    add(f"input int             InpDigits        = {digits_val};         // Price digits (instrument)")
    add(f"input double          InpSpreadPips     = {_num(spread_val)};    // Spread (pips)")
    add(f"input double          InpSlippagePips  = {_num(slip_val)};     // Slippage (pips)")
    add(f"input double          InpCommissionPerLot = {_num(comm_val)};  // Commission per lot")
    add(f"input int             InpCooldownBars   = {cooldown_val};      // Cooldown (bars)")
    add("input bool            InpJournal   = true;             // Write a trade journal")
    add('input string          InpTradesFile = "";             // Journal name (empty = sqx_<magic>_trades.csv)')
    add("")
    add('string SYM() { return (InpSymbol == "" ? _Symbol : InpSymbol); }')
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
    add('         FileWrite(h, (string)posid, (string)in_time[k], (string)t, side,')
    add("                   DoubleToString(in_price[k], _Digits),")
    add("                   DoubleToString(px, _Digits),")
    add("                   DoubleToString(in_lots[k], 2),")
    add("                   DoubleToString(_com, 2), DoubleToString(_swap, 2),")
    add("                   DoubleToString(_profit, 2), \"-1\", SYM(),")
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
    add("   static bool longSignal = false;")
    add("   static bool shortSignal = false;")
    add("   static bool exitLongSignal = false;")
    add("   static bool exitShortSignal = false;")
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
    add("      if(cooldownLeft > 0) cooldownLeft--;")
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
    for ui, bi in buffer_keys:
        add(f"      if(CopyBuffer(h_{ui}, {bi}, 0, 3, buf_{ui}_{bi}) <= 0) return;")
    add("")
    for period in sorted(atr_periods):
        add(f"      if(h_atr_{period} != INVALID_HANDLE)")
        add("      {")
        add(f"         double ab_{period}[];")
        add(f"         if(CopyBuffer(h_atr_{period}, 0, 1, 1, ab_{period}) > 0) atr_{period} = ab_{period}[0];")
        add("      }")
    add("")
    add("      MqlDateTime dt;")
    add("      TimeToStruct(TimeGMT(), dt);")
    add("      int hour = dt.hour;")
    add("      int minute = dt.min;")
    add(f"      bool sessionOk = {session_check};")
    add(f"      bool dayOk = {day_check};")
    add("")
    add(f"      longSignal = sessionOk && dayOk && ({long_expr});")
    add(f"      shortSignal = sessionOk && dayOk && ({short_expr});")
    add(f"      exitLongSignal = ({exit_long_expr});")
    add(f"      exitShortSignal = ({exit_short_expr});")
    add("   }")
    add("")
    add("   ulong posTicket = SQX_PosTicket();")
    add("")
    # Flat: the only possible action is an entry. Leave before touching the
    # position, session or trailing code.
    add("   if(posTicket == 0)")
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
    add('         trade.Buy(InpLots, SYM(), ask, sl, tp, "SQX");')
    add("         longSignal = false;")
    add("      }")
    add(f"      else if({allow_short} && shortSignal)")
    add("      {")
    add("         double bid = SymbolInfoDouble(SYM(), SYMBOL_BID);")
    add("         double sl = (slDist > 0.0 ? bid + slDist : 0.0);")
    add("         double tp = (tpDist > 0.0 ? bid - tpDist : 0.0);")
    add('         trade.Sell(InpLots, SYM(), bid, sl, tp, "SQX");')
    add("         shortSignal = false;")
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
    add("      trade.PositionClose(posTicket);")
    add("      cooldownLeft = InpCooldownBars;")
    add("      return;")
    add("   }")
    if close_session:
        add("   MqlDateTime dt2;")
        add("   TimeToStruct(TimeGMT(), dt2);")
        add(f"   if(dt2.hour == {end_hour} && dt2.min == 0)")
        add("   {")
        add("      trade.PositionClose(posTicket);")
        add("      cooldownLeft = InpCooldownBars;")
        add("      return;")
        add("   }")
    if reverse:
        add("   if(newSignalBar && posType == POSITION_TYPE_BUY && shortSignal)")
        add("   {")
        add("      trade.PositionClose(posTicket);")
        add("      cooldownLeft = 0;")
        add("   }")
        add("   if(newSignalBar && posType == POSITION_TYPE_SELL && longSignal)")
        add("   {")
        add("      trade.PositionClose(posTicket);")
        add("      cooldownLeft = 0;")
        add("   }")
    add("   if((posType == POSITION_TYPE_BUY && exitLongSignal)")
    add("      || (posType == POSITION_TYPE_SELL && exitShortSignal))")
    add("   {")
    add("      trade.PositionClose(posTicket);")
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
                  "InpDigits", "InpSpreadPips",
                  "InpSlippagePips", "InpCommissionPerLot", "InpCooldownBars",
                  "InpJournal", "InpTradesFile", "SQX_JournalName",
                  "SQX_WriteJournalFromHistory", "SQX_PosTicket"):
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
