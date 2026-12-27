//+------------------------------------------------------------------+
//| NAS100.TICK_M30_da172fc55f53_0001 - SQX exported Expert Advisor (MQL5)
//| sampled on NAS100.TICK M30
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property version   "1.10"
#include <Trade\Trade.mqh>

CTrade trade;

input string          InpSymbol    = "";              // Symbol (empty = chart symbol)
input ENUM_TIMEFRAMES InpTimeframe = PERIOD_M30;  // Signal timeframe (generated on M30)
enum ENUM_SQX_SIZING { SQX_FIXED_LOT=0, SQX_RISK_PERCENT=1, SQX_LOT_PER_10K=2, SQX_FIXED_RISK=3 };

input double          InpLots      = 0.1;      // Fixed lot size
input ENUM_SQX_SIZING InpSizing    = SQX_FIXED_LOT;  // Position sizing
input double          InpRiskPercent = 1;    // Risk % per trade (needs a stop loss)
input double          InpLotsPer10K  = 0.1;    // Lots per 10k balance (no stop loss)
input double          InpFixedRiskMoney = 100;  // Fixed money risked per trade (needs a stop loss)
input int             InpServerOffsetHours = 0;      // Broker time minus data time (hours)
input int             InpMagic     = 11515594;  // Magic number
input ulong           InpDeviation = 30;               // Max deviation (points)
input double          InpPipSize        = 0.1;  // Pip size (instrument)
input double          InpContractSize   = 10;  // Contract size (units/price point)
input int             InpDigits        = 2;         // Price digits (instrument)
input double          InpSpreadPips     = 0;    // Spread (pips)
input double          InpSlippagePips  = 0;     // Slippage (pips)
input double          InpCommissionPerLot = 7;  // Commission per lot
input int             InpCooldownBars   = 96;      // Cooldown (signal bars)
input bool            InpJournal   = true;             // Write a trade journal
input string          InpTradesFile = "";             // Journal name (empty = sqx_<magic>_trades.csv)

string SYM() { return (InpSymbol == "" ? _Symbol : InpSymbol); }

//--- Signal-bar timestamp, in the spec's own calendars -----------
// The engine reads hour/day-of-week/month straight off the bar
// timestamp; weekday 0 = Monday there and 0 = Sunday in MqlDateTime.
int SQX_Hour(datetime t)
{
   MqlDateTime d; TimeToStruct(t, d); return d.hour;
}
int SQX_Weekday(datetime t)
{
   MqlDateTime d; TimeToStruct(t, d); return (d.day_of_week + 6) % 7;
}
int SQX_Month(datetime t)
{
   MqlDateTime d; TimeToStruct(t, d); return d.mon;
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
   else if(InpSizing == SQX_FIXED_RISK)
   {
      double pipv = SQX_PipValue();
      double slPips = (InpPipSize > 0.0 ? slDist / InpPipSize : 0.0);
      if(slPips > 0.0 && pipv > 0.0)
         lots = InpFixedRiskMoney / (slPips * pipv);
      else if(balance > 0.0 && InpLotsPer10K > 0.0)
         lots = InpLotsPer10K * balance / 10000.0;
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
         int rsn = SQX_ExitReason((long)posid, px, true);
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

int h_0 = INVALID_HANDLE;  // SqQQE
int h_1 = INVALID_HANDLE;  // SqMTKeltnerChannel
int h_2 = INVALID_HANDLE;  // SqHullMovingAverage
int h_3 = INVALID_HANDLE;  // SqWaveTrend
int h_4 = INVALID_HANDLE;  // SqMTKeltnerChannel
int h_5 = INVALID_HANDLE;  // SqFractal
int h_6 = INVALID_HANDLE;  // SqVolumeProfileCustomHours
int h_7 = INVALID_HANDLE;  // SqBearsPower
int h_8 = INVALID_HANDLE;  // SqFractal
int h_9 = INVALID_HANDLE;  // SqQQE
int h_10 = INVALID_HANDLE;  // SqUlcerIndex
int h_11 = INVALID_HANDLE;  // SqPivots
int h_12 = INVALID_HANDLE;  // SqIchimoku
int h_atr_13 = INVALID_HANDLE;
int h_atr_15 = INVALID_HANDLE;

double buf_0_2[3];
double buf_1_0[3];
double buf_2_0[3];
double buf_3_1[3];
double buf_4_0[3];
double buf_5_0[4];
double buf_6_2[3];
double buf_7_0[4];
double buf_8_0[3];
double buf_9_1[3];
double buf_10_0[3];
double buf_11_1[3];
double buf_12_4[3];

int OnInit()
{
   h_0 = iCustom(SYM(), InpTimeframe, "SqQQE", 60, 6, 1);
   if(h_0 == INVALID_HANDLE) Print("SQX: could not attach SqQQE");
   h_1 = iCustom(SYM(), InpTimeframe, "SqMTKeltnerChannel", 77, 5);
   if(h_1 == INVALID_HANDLE) Print("SQX: could not attach SqMTKeltnerChannel");
   h_2 = iCustom(SYM(), InpTimeframe, "SqHullMovingAverage", 69, 2.5, 2);
   if(h_2 == INVALID_HANDLE) Print("SQX: could not attach SqHullMovingAverage");
   h_3 = iCustom(SYM(), InpTimeframe, "SqWaveTrend", 26, 62);
   if(h_3 == INVALID_HANDLE) Print("SQX: could not attach SqWaveTrend");
   h_4 = iCustom(SYM(), InpTimeframe, "SqMTKeltnerChannel", 5, 2);
   if(h_4 == INVALID_HANDLE) Print("SQX: could not attach SqMTKeltnerChannel");
   h_5 = iCustom(SYM(), InpTimeframe, "SqFractal", 3);
   if(h_5 == INVALID_HANDLE) Print("SQX: could not attach SqFractal");
   h_6 = iCustom(SYM(), InpTimeframe, "SqVolumeProfileCustomHours", 22, 59, 22, 42, 2, 10, 2, 66, 74, 6, 80, 10, 0, 0, 9.5, 8, 34, 666.66668, 0, 0, 0, 0, 0, 26);
   if(h_6 == INVALID_HANDLE) Print("SQX: could not attach SqVolumeProfileCustomHours");
   h_7 = iCustom(SYM(), InpTimeframe, "SqBearsPower", 3, 6);
   if(h_7 == INVALID_HANDLE) Print("SQX: could not attach SqBearsPower");
   h_8 = iCustom(SYM(), InpTimeframe, "SqFractal", 11);
   if(h_8 == INVALID_HANDLE) Print("SQX: could not attach SqFractal");
   h_9 = iCustom(SYM(), InpTimeframe, "SqQQE", 33, 6, 4);
   if(h_9 == INVALID_HANDLE) Print("SQX: could not attach SqQQE");
   h_10 = iCustom(SYM(), InpTimeframe, "SqUlcerIndex", 2, 102);
   if(h_10 == INVALID_HANDLE) Print("SQX: could not attach SqUlcerIndex");
   h_11 = iCustom(SYM(), InpTimeframe, "SqPivots", 6, 22, 120, 2, 194, 2, 62, 34);
   if(h_11 == INVALID_HANDLE) Print("SQX: could not attach SqPivots");
   h_12 = iCustom(SYM(), InpTimeframe, "SqIchimoku", 18, 5, 28);
   if(h_12 == INVALID_HANDLE) Print("SQX: could not attach SqIchimoku");
   h_atr_13 = iCustom(SYM(), InpTimeframe, "SqATR", 13);
   if(h_atr_13 == INVALID_HANDLE) Print("SQX: could not attach SqATR");
   h_atr_15 = iCustom(SYM(), InpTimeframe, "SqATR", 15);
   if(h_atr_15 == INVALID_HANDLE) Print("SQX: could not attach SqATR");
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
   static long barIndex = 0;
   static long cooldownUntil = -1000000;
   static ulong lastTicket = 0;
   static long entryBar = 0;
   static bool eaClosing = false;
   static bool longSignal = false;
   static bool shortSignal = false;
   static bool exitLongSignal = false;
   static bool exitShortSignal = false;
   static double slLevel = 0.0;
   static double trailLevel = 0.0;
   static double atr_13 = 0.0;
   static double atr_15 = 0.0;

   datetime curM1 = iTime(SYM(), PERIOD_M1, 0);
   if(curM1 == 0) return;
   bool newM1Bar = (curM1 != lastM1Bar);
   long prevBar = barIndex;
   if(newM1Bar)
   {
      lastM1Bar = curM1;
      barIndex++;
   }

   datetime curSignal = iTime(SYM(), InpTimeframe, 0);
   bool newSignalBar = false;
   if(curSignal != 0 && curSignal != lastSignalBar)
   {
      lastSignalBar = curSignal;
      newSignalBar = true;
   }

   ulong posTicket = SQX_PosTicket();
   if(posTicket == 0 && lastTicket != 0)
   {
      if(!eaClosing) cooldownUntil = (newM1Bar ? prevBar : barIndex) + InpCooldownBars;
      eaClosing = false;
      lastTicket = 0;
   }
   if(posTicket != 0) SQX_Track(posTicket);

   if(newM1Bar && posTicket != 0 && true)
   {
      double trailDist = (4 * atr_13);
      double prevClose = iClose(SYM(), PERIOD_M1, 1);
      if(trailDist > 0.0 && prevClose > 0.0)
      {
         long posType = (long)PositionGetInteger(POSITION_TYPE);
         if(posType == POSITION_TYPE_BUY)
         {
            double cand = prevClose - trailDist;
            if(cand > trailLevel) trailLevel = cand;
            if(false && trailLevel < slLevel) trailLevel = slLevel;
         }
         else
         {
            double cand = prevClose + trailDist;
            if(trailLevel == 0.0 || cand < trailLevel) trailLevel = cand;
            if(false && trailLevel > slLevel) trailLevel = slLevel;
         }
         if(trailLevel > 0.0)
         {
            double posSL = PositionGetDouble(POSITION_SL);
            double posTP = PositionGetDouble(POSITION_TP);
            double bid = SymbolInfoDouble(SYM(), SYMBOL_BID);
            double ask = SymbolInfoDouble(SYM(), SYMBOL_ASK);
            if(posType == POSITION_TYPE_BUY && trailLevel < bid && trailLevel != posSL)
               trade.PositionModify(posTicket, trailLevel, posTP);
            else if(posType == POSITION_TYPE_SELL && trailLevel > ask && trailLevel != posSL)
               trade.PositionModify(posTicket, trailLevel, posTP);
         }
      }
   }

   if(newSignalBar)
   {
      if(CopyBuffer(h_0, 2, 1, 3, buf_0_2) <= 0) return;
      if(CopyBuffer(h_1, 0, 1, 3, buf_1_0) <= 0) return;
      if(CopyBuffer(h_2, 0, 1, 3, buf_2_0) <= 0) return;
      if(CopyBuffer(h_3, 1, 1, 3, buf_3_1) <= 0) return;
      if(CopyBuffer(h_4, 0, 1, 3, buf_4_0) <= 0) return;
      if(CopyBuffer(h_5, 0, 1, 4, buf_5_0) <= 0) return;
      if(CopyBuffer(h_6, 2, 1, 3, buf_6_2) <= 0) return;
      if(CopyBuffer(h_7, 0, 1, 4, buf_7_0) <= 0) return;
      if(CopyBuffer(h_8, 0, 1, 3, buf_8_0) <= 0) return;
      if(CopyBuffer(h_9, 1, 1, 3, buf_9_1) <= 0) return;
      if(CopyBuffer(h_10, 0, 1, 3, buf_10_0) <= 0) return;
      if(CopyBuffer(h_11, 1, 1, 3, buf_11_1) <= 0) return;
      if(CopyBuffer(h_12, 4, 1, 3, buf_12_4) <= 0) return;

      if(h_atr_13 != INVALID_HANDLE)
      {
         double ab_13[];
         if(CopyBuffer(h_atr_13, 0, 1, 1, ab_13) > 0) atr_13 = ab_13[0];
      }
      if(h_atr_15 != INVALID_HANDLE)
      {
         double ab_15[];
         if(CopyBuffer(h_atr_15, 0, 1, 1, ab_15) > 0) atr_15 = ab_15[0];
      }

      longSignal = ((buf_0_2[2] > 50) && (buf_1_0[2] < iClose(SYM(), InpTimeframe, 1)) && (buf_2_0[2] < iClose(SYM(), InpTimeframe, 1)));
      shortSignal = ((buf_3_1[2] > buf_4_0[2] && buf_3_1[1] <= buf_4_0[1]) && (buf_5_0[2] >= buf_6_2[2]));
      exitLongSignal = ((buf_7_0[2] > buf_8_0[2] && buf_7_0[1] <= buf_8_0[1]) && (buf_9_1[2] > 70 && buf_9_1[1] <= 70));
      exitShortSignal = ((buf_10_0[2] < 3) && (buf_11_1[2] > buf_12_4[2] && buf_11_1[1] <= buf_12_4[1]));
   }

   if(!newM1Bar) return;

   MqlDateTime dt;
   TimeToStruct((datetime)(curM1 - InpServerOffsetHours * 3600), dt);
   int hour = dt.hour;
   int minute = dt.min;
   bool sessionOk = (hour >= 0 && hour < 22);
   bool dayOk = (dt.day_of_week == 1 || dt.day_of_week == 2 || dt.day_of_week == 3 || dt.day_of_week == 4 || dt.day_of_week == 5);
   bool entryOk = sessionOk && dayOk;

   if(posTicket != 0)
   {
      long posType = (long)PositionGetInteger(POSITION_TYPE);
      if((480) > 0 && (barIndex - entryBar) >= 480)
      {
         eaClosing = true;
         SQX_Close(posTicket, 7);
         cooldownUntil = barIndex + InpCooldownBars;
         posTicket = 0;
      }
      if(posTicket != 0 && newSignalBar)
      {
         if((posType == POSITION_TYPE_BUY && exitLongSignal)
            || (posType == POSITION_TYPE_SELL && exitShortSignal))
         {
            eaClosing = true;
            SQX_Close(posTicket, 4);
            cooldownUntil = barIndex + InpCooldownBars;
            posTicket = 0;
         }
      }
   }

   if(posTicket == 0 && newSignalBar && entryOk && barIndex > cooldownUntil)
   {
      if(!longSignal && !shortSignal) return;
      double slDist = 0;
      double tpDist = (2.5 * atr_15);
      double trailDist = (4 * atr_13);
      if(false && slDist <= 0.0) return;
      if(true && tpDist <= 0.0) return;
      if(true && trailDist <= 0.0) return;
      if(true && longSignal)
      {
         double ask = SymbolInfoDouble(SYM(), SYMBOL_ASK);
         double sl = (false ? ask - slDist : 0.0);
         double tp = (true ? ask + tpDist : 0.0);
         if(trade.Buy(SQX_Lots(slDist), SYM(), ask, sl, tp, "SQX"))
         {
            lastTicket = SQX_PosTicket();
            entryBar = barIndex;
            slLevel = sl;
            trailLevel = (true ? ask - trailDist : 0.0);
            eaClosing = false;
         }
      }
      else if(true && shortSignal)
      {
         double bid = SymbolInfoDouble(SYM(), SYMBOL_BID);
         double sl = (false ? bid + slDist : 0.0);
         double tp = (true ? bid - tpDist : 0.0);
         if(trade.Sell(SQX_Lots(slDist), SYM(), bid, sl, tp, "SQX"))
         {
            lastTicket = SQX_PosTicket();
            entryBar = barIndex;
            slLevel = sl;
            trailLevel = (true ? bid + trailDist : 0.0);
            eaClosing = false;
         }
      }
   }
}

double OnTester()
{
   SQX_WriteJournalFromHistory();
   return 0.0;
}
