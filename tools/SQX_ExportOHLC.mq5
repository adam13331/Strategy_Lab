//+------------------------------------------------------------------+
//|                                             SQX_ExportOHLC.mq5   |
//|  Export MetaTrader 5 M1 OHLC bars to a Strategy Lab CSV file.    |
//+------------------------------------------------------------------+
//  CSV format:  Date,Time,Open,High,Low,Close,Volume
//  Date = YYYYMMDD, Time = HH:MM:SS. Save the file with a name that
//  starts with SYMBOL-, for example XAUUSD-M1-history.csv, then copy
//  it to the project data\raw folder and import it on the Data page.
//
//  Mode 1: Full history export
//    Attach to a PERIOD_M1 chart. The indicator reads available M1
//    history with CopyRates() in chunks and writes one CSV file.
//    Set "Max bars in chart" to Unlimited in MT5 options first.
//
//  Mode 2: Visual tester stream
//    Attach to a PERIOD_M1 chart and run the Strategy Tester in
//    visual mode over the date range you want. The indicator writes
//    each closed M1 bar as the test moves forward. This avoids the
//    chart max-bars limit.
//
//  Inputs InpFrom and InpTo accept YYYY.MM.DD or YYYY.MM.DD HH:MM.
//  Leave empty to use the whole available range.
//+------------------------------------------------------------------+
#property copyright "Strategy Lab"
#property version   "1.00"
#property indicator_chart_window
#property indicator_buffers 0
#property indicator_plots   0

enum ENUM_SQX_EXPORT_MODE
  {
   SQX_EXPORT_FULL_HISTORY  = 0, // Full history export
   SQX_EXPORT_VISUAL_STREAM = 1  // Visual tester bar stream
  };

input ENUM_SQX_EXPORT_MODE InpMode         = SQX_EXPORT_FULL_HISTORY; // Export mode
input string               InpFileName     = "";                       // CSV name (empty = SYMBOL-M1-history.csv)
input string               InpFileSymbol   = "";                       // Symbol in file name (empty = chart symbol)
input string               InpFrom         = "";                       // From (YYYY.MM.DD or empty)
input string               InpTo           = "";                       // To (YYYY.MM.DD or empty)
input bool                 InpCommonFolder = true;                     // Save in Common\Files
input int                  InpChunkBars    = 50000;                    // Bars per CopyRates chunk

string   g_fileName        = "";
string   g_filePath        = "";
datetime g_from            = 0;
datetime g_to              = 0;
bool     g_done            = false;
bool     g_streamStarted   = false;
int      g_streamHandle    = INVALID_HANDLE;
datetime g_lastWrittenTs   = 0;
long     g_streamCount     = 0;
datetime g_curTs           = 0;
double   g_curOpen         = 0.0;
double   g_curHigh         = 0.0;
double   g_curLow          = 0.0;
double   g_curClose        = 0.0;
long     g_curVol          = 0;

//+------------------------------------------------------------------+
string SanitizeName(string value)
  {
   string out = "";
   int n = StringLen(value);
   for(int i = 0; i < n; i++)
     {
      ushort c = StringGetCharacter(value, i);
      bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')
                || (c >= '0' && c <= '9') || c == '.' || c == '_';
      out += (ok ? ShortToString(c) : "_");
     }
   if(out == "")
      out = "SYMBOL";
   if(StringLen(out) > 20)
      out = StringSubstr(out, 0, 20);
   return out;
  }

//+------------------------------------------------------------------+
datetime ParseTime(string value)
  {
   StringTrimLeft(value);
   StringTrimRight(value);
   if(value == "")
      return 0;
   StringReplace(value, "-", ".");
   StringReplace(value, "/", ".");
   return StringToTime(value);
  }

//+------------------------------------------------------------------+
int PriceDigits()
  {
   return (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
  }

//+------------------------------------------------------------------+
int OpenCsvFile()
  {
   int flags = FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ;
   if(InpCommonFolder)
      flags |= FILE_COMMON;
   int handle = FileOpen(g_fileName, flags);
   if(handle == INVALID_HANDLE)
     {
      PrintFormat("SQX OHLC export: cannot open %s (error %d)", g_fileName, GetLastError());
      return INVALID_HANDLE;
     }
   if(InpCommonFolder)
      g_filePath = TerminalInfoString(TERMINAL_COMMONDATA_PATH) + "\\Files\\" + g_fileName;
   else
      g_filePath = TerminalInfoString(TERMINAL_DATA_PATH) + "\\MQL5\\Files\\" + g_fileName;
   PrintFormat("SQX OHLC export: writing %s", g_filePath);
   return handle;
  }

//+------------------------------------------------------------------+
void WriteHeader(int handle)
  {
   FileWriteString(handle, "Date,Time,Open,High,Low,Close,Volume\r\n");
  }

//+------------------------------------------------------------------+
void WriteBarValues(int handle, datetime barTime, double open, double high,
                    double low, double close, long volume)
  {
   MqlDateTime dt;
   TimeToStruct(barTime, dt);
   int digits = PriceDigits();
   string line = StringFormat("%04d%02d%02d,%02d:%02d:%02d,%s,%s,%s,%s,%s\r\n",
                              dt.year, dt.mon, dt.day, dt.hour, dt.min, dt.sec,
                              DoubleToString(open, digits),
                              DoubleToString(high, digits),
                              DoubleToString(low, digits),
                              DoubleToString(close, digits),
                              IntegerToString(volume));
   FileWriteString(handle, line);
  }

//+------------------------------------------------------------------+
void ExportFullHistory()
  {
   if(g_done)
      return;
   g_done = true;

   int handle = OpenCsvFile();
   if(handle == INVALID_HANDLE)
      return;
   WriteHeader(handle);

   int total = Bars(_Symbol, PERIOD_M1);
   if(total <= 0)
     {
      Print("SQX OHLC export: no M1 bars available. Open an M1 chart and download history first.");
      FileClose(handle);
      return;
     }

   MqlRates first[];
   int firstCopied = CopyRates(_Symbol, PERIOD_M1, total - 1, 1, first);
   if(firstCopied != 1)
     {
      PrintFormat("SQX OHLC export: cannot read the oldest M1 bar (error %d)", GetLastError());
      FileClose(handle);
      return;
     }

   datetime cursor = first[0].time;
   if(g_from > 0 && g_from > cursor)
      cursor = g_from;

   int chunk = InpChunkBars;
   if(chunk < 1)
      chunk = 1;
   if(chunk > 200000)
      chunk = 200000;

   long written = 0;
   while(true)
     {
      MqlRates rates[];
      int n = CopyRates(_Symbol, PERIOD_M1, cursor, chunk, rates);
      if(n <= 0)
         break;

      datetime lastTime = 0;
      bool stop = false;
      for(int i = 0; i < n; i++)
        {
         if(rates[i].time < cursor)
            continue;
         if(g_to > 0 && rates[i].time > g_to)
           {
            stop = true;
            break;
           }
         WriteBarValues(handle, rates[i].time, rates[i].open, rates[i].high,
                        rates[i].low, rates[i].close, rates[i].tick_volume);
         lastTime = rates[i].time;
         written++;
        }

      if(stop)
         break;
      if(lastTime == 0)
         break;
      datetime next = lastTime + PeriodSeconds(PERIOD_M1);
      if(next <= cursor)
         break;
      cursor = next;

      if(written > 0 && (written % 100000) == 0)
        {
         FileFlush(handle);
         PrintFormat("SQX OHLC export: %I64d bars written...", written);
        }
     }

   FileFlush(handle);
   FileClose(handle);
   PrintFormat("SQX OHLC export finished: %I64d bars -> %s", written, g_filePath);
  }

//+------------------------------------------------------------------+
void FlushCurrentBar()
  {
   if(g_streamHandle == INVALID_HANDLE || g_curTs == 0)
      return;
   if(g_curTs <= g_lastWrittenTs)
      return;
   if(g_from > 0 && g_curTs < g_from)
      return;
   if(g_to > 0 && g_curTs > g_to)
      return;
   WriteBarValues(g_streamHandle, g_curTs, g_curOpen, g_curHigh,
                  g_curLow, g_curClose, g_curVol);
   g_lastWrittenTs = g_curTs;
   g_streamCount++;
  }

//+------------------------------------------------------------------+
void StreamOnCalculate(const int rates_total, const datetime &time[],
                       const double &open[], const double &high[],
                       const double &low[], const double &close[],
                       const long &tick_volume[])
  {
   if(!g_streamStarted)
     {
      g_streamStarted = true;
      g_streamHandle = OpenCsvFile();
      if(g_streamHandle != INVALID_HANDLE)
         WriteHeader(g_streamHandle);
     }
   if(g_streamHandle == INVALID_HANDLE)
      return;

   int last = rates_total - 1;
   int start = last;
   while(start > 0 && time[start - 1] > g_lastWrittenTs)
      start--;

   for(int i = start; i < last; i++)
     {
      if(time[i] <= g_lastWrittenTs)
         continue;
      if(g_from > 0 && time[i] < g_from)
        {
         g_lastWrittenTs = time[i];
         continue;
        }
      if(g_to > 0 && time[i] > g_to)
         break;
      WriteBarValues(g_streamHandle, time[i], open[i], high[i],
                     low[i], close[i], tick_volume[i]);
      g_lastWrittenTs = time[i];
      g_streamCount++;
     }

   g_curTs = time[last];
   g_curOpen = open[last];
   g_curHigh = high[last];
   g_curLow = low[last];
   g_curClose = close[last];
   g_curVol = tick_volume[last];

   if(g_streamCount > 0 && (g_streamCount % 500) == 0)
      FileFlush(g_streamHandle);
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   g_from = ParseTime(InpFrom);
   g_to = ParseTime(InpTo);
   if(g_from > 0 && g_to > 0 && g_from >= g_to)
     {
      Print("SQX OHLC export: From time must be earlier than To time.");
      return INIT_FAILED;
     }

   string symbolPart = InpFileSymbol;
   if(symbolPart == "")
      symbolPart = _Symbol;
   g_fileName = InpFileName;
   if(g_fileName == "")
      g_fileName = SanitizeName(symbolPart) + "-M1-history.csv";
   else
     {
      string lower = g_fileName;
      StringToLower(lower);
      if(StringLen(lower) < 4 || StringSubstr(lower, StringLen(lower) - 4) != ".csv")
         g_fileName += ".csv";
     }

   IndicatorSetString(INDICATOR_SHORTNAME, "SQX Export OHLC");
   return INIT_SUCCEEDED;
  }

//+------------------------------------------------------------------+
int OnCalculate(const int rates_total,
                const int prev_calculated,
                const datetime &time[],
                const double &open[],
                const double &high[],
                const double &low[],
                const double &close[],
                const long &tick_volume[],
                const long &volume[],
                const int &spread[])
  {
   if(rates_total <= 0)
      return 0;

   if(InpMode == SQX_EXPORT_FULL_HISTORY)
     {
      if(!g_done)
         ExportFullHistory();
      return rates_total;
     }

   StreamOnCalculate(rates_total, time, open, high, low, close, tick_volume);
   return rates_total;
  }

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
   if(!g_streamStarted)
      return;
   if(g_streamHandle == INVALID_HANDLE)
      return;

   FlushCurrentBar();
   FileFlush(g_streamHandle);
   FileClose(g_streamHandle);
   g_streamHandle = INVALID_HANDLE;
   PrintFormat("SQX OHLC stream finished: %I64d bars -> %s", g_streamCount, g_filePath);
  }
//+------------------------------------------------------------------+
