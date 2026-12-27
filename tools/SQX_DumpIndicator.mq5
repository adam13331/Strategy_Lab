//------------------------------------------------------------------+
// SQX indicator buffer dump EA.
//
// Run this expert on a chart (or in the Strategy Tester) to write all
// buffers of one custom indicator to a semicolon CSV in Common\Files:
//
//   epoch;time;buffer;value
//
// tools/indicator_parity.py rewrites the iCustom call below for the
// chosen indicator and parameters, installs this source under
// MQL5\Experts\SQX and compiles it.  To run it by hand, edit that call
// and compile it in MetaEditor.
//------------------------------------------------------------------+
#property version "1.00"
#property description "Dump custom indicator buffers to a CSV in Common\\Files."

input string InpFrom    = "2024.01.01";             // Start date (YYYY.MM.DD)
input string InpTo      = "2024.12.31";             // End date (YYYY.MM.DD, inclusive)
input string InpOutFile = "sqx_indicator_dump.csv"; // Output file (Common\\Files)
input string InpBufferShifts = ""; // Per-buffer PLOT_SHIFT "buf:shift,..." (set by the parity tool)

int  g_handle  = INVALID_HANDLE;
bool g_written = false;
bool g_failed  = false;

datetime ParseDate(const string text, const bool end_of_day)
{
   string s = text;
   StringTrimLeft(s);
   StringTrimRight(s);
   StringReplace(s, "-", ".");
   if(StringFind(s, " ") < 0 && StringFind(s, ":") < 0)
   {
      datetime t = StringToTime(s);
      if(t <= 0) return(0);
      if(end_of_day) t += 86399;
      return(t);
   }
   return(StringToTime(s));
}

int OnInit()
{
   // SQX_DUMP_CALL
   g_handle = iCustom(_Symbol, _Period, "SqSRPercentRank", 2, 120, 12);
   if(g_handle == INVALID_HANDLE)
   {
      Print("SQX indicator dump: could not attach indicator, err=", GetLastError());
      return(INIT_FAILED);
   }
   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason)
{
   if(g_handle != INVALID_HANDLE) IndicatorRelease(g_handle);
}

void OnTick()
{
   if(MQLInfoInteger(MQL_TESTER) != 0) return;
   if(!g_written && !g_failed) DumpBuffers();
}

double OnTester()
{
   if(!g_written && !g_failed) DumpBuffers();
   return(0.0);
}

bool DumpBuffers()
{
   if(g_written) return(true);
   int total = Bars(_Symbol, _Period);
   if(total <= 0) return(false);

   datetime from = ParseDate(InpFrom, false);
   datetime to = ParseDate(InpTo, true);
   if(from <= 0 || to <= 0 || from > to)
   {
      Print("SQX indicator dump: invalid date window");
      g_failed = true;
      return(false);
   }

   int toShift = iBarShift(_Symbol, _Period, to, false);
   int fromShift = iBarShift(_Symbol, _Period, from, false);
   // A start date before the first available bar makes iBarShift return -1.
   // Clamp it to the oldest bar instead of rejecting the whole window.
   if(toShift < 0 || toShift >= total) toShift = 0;
   if(fromShift < 0 || fromShift >= total) fromShift = total - 1;
   if(fromShift < toShift)
   {
      Print("SQX indicator dump: no bars in date window");
      g_failed = true;
      return(false);
   }

   double probe[];
   int tries = 0;
   while(tries < 200)
   {
      if(BarsCalculated(g_handle) > fromShift)
      {
         ArraySetAsSeries(probe, true);
         if(CopyBuffer(g_handle, 0, toShift, 1, probe) > 0) break;
      }
      if(MQLInfoInteger(MQL_TESTER) == 0 && tries >= 2) break;
      Sleep(25);
      tries++;
   }
   ArraySetAsSeries(probe, true);
   if(CopyBuffer(g_handle, 0, toShift, 1, probe) <= 0)
   {
      Print("SQX indicator dump: indicator is not calculated yet");
      return(false);
   }

   int nbuf = 0;
   for(int b = 0; b < 64; b++)
   {
      ArraySetAsSeries(probe, true);
      if(CopyBuffer(g_handle, b, 0, 1, probe) <= 0) break;
      nbuf++;
   }
   if(nbuf == 0)
   {
      Print("SQX indicator dump: no accessible buffers");
      g_failed = true;
      return(false);
   }

   int count = fromShift - toShift + 1;
   datetime times[];
   ArraySetAsSeries(times, true);
   if(CopyTime(_Symbol, _Period, toShift, count, times) != count)
   {
      Print("SQX indicator dump: could not copy bar times");
      g_failed = true;
      return(false);
   }

   int h = FileOpen(InpOutFile, FILE_COMMON | FILE_WRITE | FILE_CSV | FILE_ANSI, ';');
   if(h == INVALID_HANDLE)
   {
      Print("SQX indicator dump: cannot open ", InpOutFile, " err=", GetLastError());
      g_failed = true;
      return(false);
   }
   FileWrite(h, "epoch", "time", "buffer", "value");

   int shifts[64];
   for(int k = 0; k < 64; k++) shifts[k] = 0;
   string shiftParts[];
   int nShifts = StringSplit(InpBufferShifts, ',', shiftParts);
   for(int k = 0; k < nShifts; k++)
   {
      string kv[];
      if(StringSplit(shiftParts[k], ':', kv) == 2)
      {
         int bb = (int)StringToInteger(kv[0]);
         int ss = (int)StringToInteger(kv[1]);
         if(bb >= 0 && bb < 64) shifts[bb] = ss;
      }
   }

   double values[];
   ArraySetAsSeries(values, true);
   int rows = 0;
   for(int b = 0; b < nbuf; b++)
   {
      // Buffers drawn with PLOT_SHIFT are shifted relative to CopyBuffer's
      // logical bar index; undo the shift so values line up with bar times.
      if(CopyBuffer(g_handle, b, toShift - shifts[b], count, values) != count)
      {
         Print("SQX indicator dump: buffer ", b, " not fully copied");
         continue;
      }
      for(int k = 0; k < count; k++)
      {
         datetime t = times[k];
         if(t < from || t > to) continue;
         double v = values[k];
         string text = (MathIsValidNumber(v) && v != EMPTY_VALUE)
                       ? DoubleToString(v, 12) : "nan";
         FileWrite(h, IntegerToString((long)t),
                   TimeToString(t, TIME_DATE | TIME_SECONDS),
                   IntegerToString(b), text);
         rows++;
      }
   }
   FileFlush(h);
   FileClose(h);

   // Sidecar with the broker symbol specification used by the parity tool
   // (e.g. SYMBOL_TRADE_TICK_SIZE for the volume profile fixed-bin mode).
   int sh = FileOpen("sqx_symbol_info.txt", FILE_COMMON | FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(sh != INVALID_HANDLE)
   {
      FileWriteString(sh, "symbol=" + _Symbol + "\r\n");
      FileWriteString(sh, "tick_size=" + DoubleToString(SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE), 12) + "\r\n");
      FileWriteString(sh, "point=" + DoubleToString(_Point, 12) + "\r\n");
      FileWriteString(sh, "digits=" + IntegerToString(_Digits) + "\r\n");
      FileClose(sh);
   }
   g_written = true;
   Print("SQX indicator dump: wrote ", rows, " rows for ", nbuf,
         " buffers to ", InpOutFile);
   return(true);
}
