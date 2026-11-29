//+------------------------------------------------------------------+
//| XAUUSD_M30_98ab8e805d94_0030 - SQX exported Expert Advisor (MQL5)
//| sampled on XAUUSD M30
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property version   "1.10"
#include <Trade\Trade.mqh>

CTrade trade;

input string          InpSymbol    = "";              // Symbol (empty = chart symbol)
input ENUM_TIMEFRAMES InpTimeframe = PERIOD_M30;  // Signal timeframe (generated on M30)
enum ENUM_SQX_SIZING { SQX_FIXED_LOT=0, SQX_RISK_PERCENT=1, SQX_LOT_PER_10K=2 };

input double          InpLots      = 0.1;      // Fixed lot size
input ENUM_SQX_SIZING InpSizing    = SQX_FIXED_LOT;  // Position sizing
input double          InpRiskPercent = 1;    // Risk % per trade (needs a stop loss)
input double          InpLotsPer10K  = 0.1;    // Lots per 10k balance (no stop loss)
input int             InpServerOffsetHours = 0;      // Broker time minus data time (hours)
input int             InpMagic     = 1649901;  // Magic number
input ulong           InpDeviation = 30;               // Max deviation (points)
input double          InpPipSize        = 0.01;  // Pip size (instrument)
input double          InpContractSize   = 100;  // Contract size (units/price point)
input int             InpDigits        = 2;         // Price digits (instrument)
input double          InpSpreadPips     = 1;    // Spread (pips)
input double          InpSlippagePips  = 0.4;     // Slippage (pips)
input double          InpCommissionPerLot = 7;  // Commission per lot
input int             InpCooldownBars   = 0;      // Cooldown (signal bars)
input bool            InpJournal   = true;             // Write a trade journal
input string          InpTradesFile = "";             // Journal name (empty = sqx_<magic>_trades.csv)

string SYM() { return (InpSymbol == "" ? _Symbol : InpSymbol); }

//--- How many bars behind the indicator buffers are ------------------
// At the first tick of a new bar a custom indicator has not recalculated
// for it yet, so buffer index 0 still holds the bar that just closed and
// every fixed index would be read one bar too old. The lag is measured
// against the chart's own bar count and folded into the indices below.
int SQX_Lag(int handle)
{
   int calc = BarsCalculated(handle);
   int all = Bars(SYM(), InpTimeframe);
   if(calc <= 0 || all <= 0 || calc >= all) return 0;
   int lag = all - calc;
   return (lag > 2 ? 2 : lag);
}

//--- Open position of *this* expert only --------------------------
// A portfolio EA runs several strategies on the same chart, so a
// position is only ours when its magic number matches; selecting by
// symbol alone would let one strategy manage or close another's trade.
ulong SQX_PosTicket()
{
   int total = PositionsTotal();
   for(int i = 0; i < total; i++)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      if(PositionGetString(POSITION_SYMBOL) != SYM()) continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
      return ticket;
   }
   return 0;
}

//--- Position sizing ---------------------------------------------
double SQX_PipValue()
{
   double ts = SymbolInfoDouble(SYM(), SYMBOL_TRADE_TICK_SIZE);
   double tv = SymbolInfoDouble(SYM(), SYMBOL_TRADE_TICK_VALUE);
   if(ts > 0.0 && tv > 0.0 && InpPipSize > 0.0) return tv * (InpPipSize / ts);
   return InpPipSize * InpContractSize;
}

double SQX_Lots(double slDist)
{
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   double lots = InpLots;
   if(InpSizing == SQX_RISK_PERCENT)
   {
      double pipv = SQX_PipValue();
      double slPips = (InpPipSize > 0.0 ? slDist / InpPipSize : 0.0);
      if(balance > 0.0 && slPips > 0.0 && pipv > 0.0)
         lots = balance * InpRiskPercent / 100.0 / (slPips * pipv);
      else if(balance > 0.0 && InpLotsPer10K > 0.0)
         lots = InpLotsPer10K * balance / 10000.0;
   }
   else if(InpSizing == SQX_LOT_PER_10K)
   {
      if(balance > 0.0) lots = InpLotsPer10K * balance / 10000.0;
   }
   double step = SymbolInfoDouble(SYM(), SYMBOL_VOLUME_STEP);
   if(step <= 0.0) step = 0.01;
   double vmin = SymbolInfoDouble(SYM(), SYMBOL_VOLUME_MIN);
   double vmax = SymbolInfoDouble(SYM(), SYMBOL_VOLUME_MAX);
   lots = MathFloor(lots / step + 0.0000001) * step;
   if(vmin > 0.0 && lots < vmin) lots = vmin;
   if(vmax > 0.0 && lots > vmax) lots = vmax;
   return NormalizeDouble(lots, 2);
}

//--- Exit reasons ------------------------------------------------
ulong  g_rsn_id[];   int g_rsn_code[];   int g_rsn_n = 0;
ulong  g_trk_id[];   double g_trk_sl0[]; double g_trk_sl[]; double g_trk_tp[]; int g_trk_n = 0;

void SQX_SetReason(ulong ticket, int reason)
{
   for(int i = 0; i < g_rsn_n; i++)
      if(g_rsn_id[i] == ticket) { g_rsn_code[i] = reason; return; }
   ArrayResize(g_rsn_id, g_rsn_n + 1); ArrayResize(g_rsn_code, g_rsn_n + 1);
   g_rsn_id[g_rsn_n] = ticket; g_rsn_code[g_rsn_n] = reason; g_rsn_n++;
}

void SQX_Close(ulong ticket, int reason)
{
   SQX_SetReason(ticket, reason);
   trade.PositionClose(ticket);
}

// The stop levels of the open position, kept per tick, so a broker-side
// stop or target hit can be labelled in the journal after the fact.
void SQX_Track(ulong ticket)
{
   double sl = PositionGetDouble(POSITION_SL);
   double tp = PositionGetDouble(POSITION_TP);
   for(int i = 0; i < g_trk_n; i++)
      if(g_trk_id[i] == ticket)
      {
         if(g_trk_sl0[i] == 0.0) g_trk_sl0[i] = sl;
         g_trk_sl[i] = sl; g_trk_tp[i] = tp;
         return;
      }
   ArrayResize(g_trk_id, g_trk_n + 1); ArrayResize(g_trk_sl0, g_trk_n + 1);
   ArrayResize(g_trk_sl, g_trk_n + 1); ArrayResize(g_trk_tp, g_trk_n + 1);
   g_trk_id[g_trk_n] = ticket; g_trk_sl0[g_trk_n] = sl;
   g_trk_sl[g_trk_n] = sl; g_trk_tp[g_trk_n] = tp; g_trk_n++;
}

int SQX_ExitReason(long posId, double exitPx, bool trailing)
{
   for(int i = 0; i < g_rsn_n; i++)
      if((long)g_rsn_id[i] == posId) return g_rsn_code[i];
   double tol = InpPipSize * 0.5;
   for(int i = 0; i < g_trk_n; i++)
   {
      if((long)g_trk_id[i] != posId) continue;
      if(g_trk_tp[i] > 0.0 && MathAbs(exitPx - g_trk_tp[i]) <= tol) return 2;
      if(g_trk_sl[i] > 0.0 && MathAbs(exitPx - g_trk_sl[i]) <= tol)
         return (trailing && g_trk_sl0[i] != g_trk_sl[i]) ? 3 : 1;
   }
   return -1;
}

//--- Trade journal ------------------------------------------------
string SQX_JournalName()
{
   if(InpTradesFile != "") return InpTradesFile;
   return "sqx_" + (string)InpMagic + "_trades.csv";
}

void SQX_WriteJournalFromHistory()
{
   if(!InpJournal) return;
   string name = SQX_JournalName();
   int h = FileOpen(name, FILE_COMMON|FILE_WRITE|FILE_CSV|FILE_ANSI, ';');
   if(h == INVALID_HANDLE)
   {
      Print("SQX: cannot write trade journal ", name, " err=", GetLastError());
      return;
   }
   FileWrite(h, "position_id", "entry_epoch", "exit_epoch", "side",
             "entry_price", "exit_price", "lots", "commission", "swap",
             "profit", "reason", "symbol", "magic");

   if(!HistorySelect(0, TimeCurrent()))
   {
      FileClose(h);
      return;
   }

   long   pos_ids[]; long   in_time[]; double in_price[];
   long   in_type[]; double in_lots[]; double in_comm[];  int    n = 0;
   int total = HistoryDealsTotal();
   for(int i = 0; i < total; i++)
   {
      ulong ticket = HistoryDealGetTicket(i);
      if(ticket == 0) continue;
      long dtype = HistoryDealGetInteger(ticket, DEAL_TYPE);
      if(dtype != DEAL_TYPE_BUY && dtype != DEAL_TYPE_SELL) continue;
      // Only this expert's deals: a portfolio runs many magics in one account.
      if(HistoryDealGetInteger(ticket, DEAL_MAGIC) != InpMagic) continue;
      long posid = HistoryDealGetInteger(ticket, DEAL_POSITION_ID);
      if(posid == 0) continue;
      long entry = HistoryDealGetInteger(ticket, DEAL_ENTRY);
      long t     = HistoryDealGetInteger(ticket, DEAL_TIME);
      double px  = HistoryDealGetDouble(ticket, DEAL_PRICE);
      double vol = HistoryDealGetDouble(ticket, DEAL_VOLUME);
      double com = HistoryDealGetDouble(ticket, DEAL_COMMISSION);

      if(entry == DEAL_ENTRY_IN)
      {
         ArrayResize(pos_ids, n + 1); ArrayResize(in_time, n + 1);
         ArrayResize(in_price, n + 1); ArrayResize(in_type, n + 1);
         ArrayResize(in_lots, n + 1); ArrayResize(in_comm, n + 1);
         pos_ids[n] = posid; in_time[n] = t; in_price[n] = px;
         in_type[n] = dtype; in_lots[n] = vol; in_comm[n] = com; n++;
         continue;
      }

      for(int k = 0; k < n; k++)
      {
         if(pos_ids[k] != posid) continue;
         string side = (in_type[k] == DEAL_TYPE_BUY ? "long" : "short");
         double _com = in_comm[k] + HistoryDealGetDouble(ticket, DEAL_COMMISSION);
         double _swap = HistoryDealGetDouble(ticket, DEAL_SWAP);
         double _profit = HistoryDealGetDouble(ticket, DEAL_PROFIT) + _com + _swap;
         int rsn = SQX_ExitReason((long)posid, px, false);
         FileWrite(h, (string)posid, (string)in_time[k], (string)t, side,
                   DoubleToString(in_price[k], _Digits),
                   DoubleToString(px, _Digits),
                   DoubleToString(in_lots[k], 2),
                   DoubleToString(_com, 2), DoubleToString(_swap, 2),
                   DoubleToString(_profit, 2), IntegerToString(rsn), SYM(),
                   (string)InpMagic);
         pos_ids[k] = 0;
         break;
      }
   }
   FileFlush(h);
   FileClose(h);
}

int h_0 = INVALID_HANDLE;  // SqSchaffTrendCycle
int h_1 = INVALID_HANDLE;  // SqHighest
int h_2 = INVALID_HANDLE;  // SqAvgVolume
int h_3 = INVALID_HANDLE;  // SqEfficiencyRatio
int h_4 = INVALID_HANDLE;  // SqLowestInRange
int h_5 = INVALID_HANDLE;  // SqHighest
int h_6 = INVALID_HANDLE;  // SqParabolicSAR
int h_atr_14 = INVALID_HANDLE;
int h_atr_17 = INVALID_HANDLE;

double buf_0_0[3];
double buf_1_0[3];
double buf_2_1[3];
double buf_3_0[3];
double buf_4_0[3];
double buf_5_0[3];
double buf_6_0[3];

int OnInit()
{
   h_0 = iCustom(SYM(), InpTimeframe, "SqSchaffTrendCycle", 34, 60, 150);
   if(h_0 == INVALID_HANDLE) Print("SQX: could not attach SqSchaffTrendCycle");
   h_1 = iCustom(SYM(), InpTimeframe, "SqHighest", 194, 1);
   if(h_1 == INVALID_HANDLE) Print("SQX: could not attach SqHighest");
   h_2 = iCustom(SYM(), InpTimeframe, "SqAvgVolume", 34);
   if(h_2 == INVALID_HANDLE) Print("SQX: could not attach SqAvgVolume");
   h_3 = iCustom(SYM(), InpTimeframe, "SqEfficiencyRatio", 98);
   if(h_3 == INVALID_HANDLE) Print("SQX: could not attach SqEfficiencyRatio");
   h_4 = iCustom(SYM(), InpTimeframe, "SqLowestInRange", "00:00", "00:00");
   if(h_4 == INVALID_HANDLE) Print("SQX: could not attach SqLowestInRange");
   h_5 = iCustom(SYM(), InpTimeframe, "SqHighest", 130, 1);
   if(h_5 == INVALID_HANDLE) Print("SQX: could not attach SqHighest");
   h_6 = iCustom(SYM(), InpTimeframe, "SqParabolicSAR", 0.03, 0.1);
   if(h_6 == INVALID_HANDLE) Print("SQX: could not attach SqParabolicSAR");
   h_atr_14 = iATR(SYM(), InpTimeframe, 14);
   h_atr_17 = iATR(SYM(), InpTimeframe, 17);
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpDeviation);
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
}

void OnTick()
{
   static datetime lastSignalBar = 0;
   static datetime lastM1Bar = 0;
   static ulong lastTicket = 0;
   static int barsInTrade = 0;
   static int cooldownLeft = 0;
   static bool eaClosing = false;
   static bool longSignal = false;
   static bool shortSignal = false;
   static bool exitLongSignal = false;
   static bool exitShortSignal = false;
   static bool canEnter = false;
   static double atr_14 = 0.0;
   static double atr_17 = 0.0;

   datetime curM1 = iTime(SYM(), PERIOD_M1, 0);
   if(curM1 == 0) return;
   bool newM1Bar = (curM1 != lastM1Bar);
   if(newM1Bar)
   {
      lastM1Bar = curM1;
   }

   bool newSignalBar = false;
   datetime curSignal = iTime(SYM(), InpTimeframe, 0);
   if(curSignal != 0 && curSignal != lastSignalBar)
   {
      lastSignalBar = curSignal;
      newSignalBar = true;
   }

   if(newSignalBar)
   {
      if(cooldownLeft > 0) cooldownLeft--;
      if(CopyBuffer(h_0, 0, 0, 3, buf_0_0) <= 0) return;
      if(CopyBuffer(h_1, 0, 0, 3, buf_1_0) <= 0) return;
      if(CopyBuffer(h_2, 1, 0, 3, buf_2_1) <= 0) return;
      if(CopyBuffer(h_3, 0, 0, 3, buf_3_0) <= 0) return;
      if(CopyBuffer(h_4, 0, 0, 3, buf_4_0) <= 0) return;
      if(CopyBuffer(h_5, 0, 0, 3, buf_5_0) <= 0) return;
      if(CopyBuffer(h_6, 0, 0, 3, buf_6_0) <= 0) return;
      int lag_0 = SQX_Lag(h_0);
      int lag_1 = SQX_Lag(h_1);
      int lag_2 = SQX_Lag(h_2);
      int lag_3 = SQX_Lag(h_3);
      int lag_4 = SQX_Lag(h_4);
      int lag_5 = SQX_Lag(h_5);
      int lag_6 = SQX_Lag(h_6);

      if(h_atr_14 != INVALID_HANDLE)
      {
         double ab_14[];
         if(CopyBuffer(h_atr_14, 0, 1, 1, ab_14) > 0) atr_14 = ab_14[0];
      }
      if(h_atr_17 != INVALID_HANDLE)
      {
         double ab_17[];
         if(CopyBuffer(h_atr_17, 0, 1, 1, ab_17) > 0) atr_17 = ab_17[0];
      }

      MqlDateTime dt;
      TimeToStruct((datetime)(curSignal - InpServerOffsetHours * 3600), dt);
      int hour = dt.hour;
      int minute = dt.min;
      bool sessionOk = (hour >= 0 && hour < 21);
      bool dayOk = (dt.day_of_week == 1 || dt.day_of_week == 2 || dt.day_of_week == 3 || dt.day_of_week == 4 || dt.day_of_week == 5);

      longSignal = sessionOk && dayOk && ((buf_0_0[1-lag_0] > 80) && (buf_1_0[1-lag_1] <= iClose(SYM(), InpTimeframe, 1)));
      shortSignal = sessionOk && dayOk && ((buf_2_1[1-lag_2] <= 0) && (buf_3_0[1-lag_3] > 0.6 && buf_3_0[2-lag_3] <= 0.6));
      exitLongSignal = ((buf_4_0[1-lag_4] < iClose(SYM(), InpTimeframe, 1) && buf_4_0[2-lag_4] >= iClose(SYM(), InpTimeframe, 2)));
      exitShortSignal = ((buf_5_0[1-lag_5] < iClose(SYM(), InpTimeframe, 1) && buf_5_0[2-lag_5] >= iClose(SYM(), InpTimeframe, 2)) && (buf_6_0[1-lag_6] < iClose(SYM(), InpTimeframe, 1) && buf_6_0[2-lag_6] >= iClose(SYM(), InpTimeframe, 2)));
      canEnter = (SQX_PosTicket() == 0);
   }

   ulong posTicket = SQX_PosTicket();
   if(posTicket == 0 && lastTicket != 0)
   {
      if(!eaClosing) cooldownLeft = InpCooldownBars;
      eaClosing = false;
      lastTicket = 0;
   }
   if(posTicket != 0) SQX_Track(posTicket);

   if(posTicket == 0 && canEnter)
   {
      if(cooldownLeft > 0) return;
      if(!longSignal && !shortSignal) return;

      double slDist = (3.5 * atr_17);
      double tpDist = 0;
      if(true && longSignal)
      {
         double ask = SymbolInfoDouble(SYM(), SYMBOL_ASK);
         double sl = (slDist > 0.0 ? ask - slDist : 0.0);
         double tp = (tpDist > 0.0 ? ask + tpDist : 0.0);
         trade.Buy(SQX_Lots(slDist), SYM(), ask, sl, tp, "SQX");
         longSignal = false;
         canEnter = false;
      }
      else if(true && shortSignal)
      {
         double bid = SymbolInfoDouble(SYM(), SYMBOL_BID);
         double sl = (slDist > 0.0 ? bid + slDist : 0.0);
         double tp = (tpDist > 0.0 ? bid - tpDist : 0.0);
         trade.Sell(SQX_Lots(slDist), SYM(), bid, sl, tp, "SQX");
         shortSignal = false;
         canEnter = false;
      }
      return;
   }

   if(posTicket != lastTicket)
   {
      lastTicket = posTicket;
      barsInTrade = 0;
   }
   if(newM1Bar) barsInTrade++;

   long posType = (long)PositionGetInteger(POSITION_TYPE);

   if(false)
   {
      double trailDist = 1 * atr_14;
      if(trailDist > 0.0)
      {
         double posSL = PositionGetDouble(POSITION_SL);
         double posTP = PositionGetDouble(POSITION_TP);
         if(posType == POSITION_TYPE_BUY)
         {
            double bid = SymbolInfoDouble(SYM(), SYMBOL_BID);
            double newSL = bid - trailDist;
            if(newSL > posSL && newSL < bid) trade.PositionModify(posTicket, newSL, posTP);
         }
         else
         {
            double ask = SymbolInfoDouble(SYM(), SYMBOL_ASK);
            double newSL = ask + trailDist;
            if((posSL == 0.0 || newSL < posSL) && newSL > ask) trade.PositionModify(posTicket, newSL, posTP);
         }
      }
   }

   if(480 > 0 && barsInTrade >= 480)
   {
      eaClosing = true;
      SQX_Close(posTicket, 7);
      cooldownLeft = InpCooldownBars;
      return;
   }
   if((posType == POSITION_TYPE_BUY && exitLongSignal)
      || (posType == POSITION_TYPE_SELL && exitShortSignal))
   {
      eaClosing = true;
      SQX_Close(posTicket, 4);
      cooldownLeft = InpCooldownBars;
   }
}

double OnTester()
{
   SQX_WriteJournalFromHistory();
   return 0.0;
}
