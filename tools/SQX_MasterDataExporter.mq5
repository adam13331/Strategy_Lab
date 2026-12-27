//+------------------------------------------------------------------+
//|                                        SQX_MasterDataExporter.mq5|
//|  Master M1 data exporter: OHLCV + spread + slippage estimate.    |
//+------------------------------------------------------------------+
//  CSV format:
//    Date,Time,Open,High,Low,Close,Volume,
//    SpreadPoints,SlippagePoints,Spread,Slippage
//
//  SpreadPoints is the bar spread in MT5 points (MqlRates.spread).
//  Spread is that spread in price units: SpreadPoints * _Point.
//  SlippagePoints is an estimate in points. Choose the estimate with
//  InpSlippageMode:
//    0 = half of bar spread (default model)
//    1 = zero
//    2 = absolute open gap vs previous close
//  Slippage is SlippagePoints * _Point.
//
//  MT5 history does not store real order-fill slippage, so Slippage is
//  an estimate. Use it as a cost model, not as broker execution data.
//
//  The first seven columns match the project CSV format. The project
//  importer reads Spread and Slippage as optional M1 columns.
//
//  Mode 1: Full history export
//    Attach to a PERIOD_M1 chart. The indicator reads available M1
//    history with CopyRates() in chunks. Set "Max bars in chart" to
//    Unlimited in MT5 options first.
//
//  Mode 2: Visual tester stream
//    Attach to a PERIOD_M1 chart and run the Strategy Tester in
//    visual mode over the date range you want. The indicator writes
//    each closed M1 bar as the test moves forward.
//
//  Save the file with a name that starts with SYMBOL-, for example
//  XAUUSD-M1-master.csv. Copy it to the project data\raw folder.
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

enum ENUM_SQX_SLIPPAGE_MODE
  {
   SQX_SLIPPAGE_HALF_SPREAD = 0, // Half of bar spread
   SQX_SLIPPAGE_ZERO        = 1, // Zero
   SQX_SLIPPAGE_OPEN_GAP    = 2  // Absolute open gap vs previous close
  };

input ENUM_SQX_EXPORT_MODE   InpMode               = SQX_EXPORT_FULL_HISTORY; // Export mode
input ENUM_SQX_SLIPPAGE_MODE InpSlippageMode       = SQX_SLIPPAGE_HALF_SPREAD; // Slippage estimate
input int                    InpDefaultSpreadPoints = 0;                       // Fallback spread if bar spread is 0
input string                 InpFileName           = "";                      // CSV name (empty = SYMBOL-M1-master.csv)
input string                 InpFileSymbol         = "";                      // Symbol in file name (empty = chart symbol)
input string                 InpFrom               = "";                      // From (YYYY.MM.DD or empty)
input string                 InpTo                 = "";                      // To (YYYY.MM.DD or empty)
input bool                   InpCommonFolder       = true;                    // Save in Common\Files
input int                    InpChunkBars          = 50000;                   // Bars per CopyRates chunk

string   g_fileName      = "";
string   g_filePath      = "";
datetime g_from          = 0;
datetime g_to            = 0;
bool     g_done          = false;
bool     g_streamStarted = false;
int      g_streamHandle  = INVALID_HANDLE;
datetime g_lastWrittenTs = 0;
long     g_streamCount   = 0;
datetime g_curTs         = 0;
double   g_curOpen       = 0.0;
double   g_curHigh       = 0.0;
double   g_curLow        = 0.0;
double   g_curClose      = 0.0;
long     g_curVol        = 0;
int      g_curSpread     = 0;
double   g_curPrevClose  = 0.0;
double   g_prevClose     = 0.0;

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
      PrintFormat("SQX master export: cannot open %s (error %d)", g_fileName, GetLastError());
      return INVALID_HANDLE;
     }
   if(InpCommonFolder)
      g_filePath = TerminalInfoString(TERMINAL_COMMONDATA_PATH) + "\\Files\\" + g_fileName;
   else
      g_filePath = TerminalInfoString(TERMINAL_DATA_PATH) + "\\MQL5\\Files\\" + g_fileName;
   PrintFormat("SQX master export: writing %s", g_filePath);
   return handle;
  }

//+------------------------------------------------------------------+
void WriteHeader(int handle)
  {
   FileWriteString(handle, "Date,Time,Open,High,Low,Close,Volume,SpreadPoints,SlippagePoints,Spread,Slippage\r\n");
  }

//+------------------------------------------------------------------+
double EstimateSlippagePoints(double spreadPoints, double open, double prevClose)
  {
   if(InpSlippageMode == SQX_SLIPPAGE_ZERO)
      return 0.0;
   if(InpSlippageMode == SQX_SLIPPAGE_OPEN_GAP)
      return (prevClose > 0.0 && _Point > 0.0) ? MathAbs(open - prevClose) / _Point : 0.0;
   return spreadPoints * 0.5;
  }

//+------------------------------------------------------------------+
void WriteBarValues(int handle, datetime barTime, double open, double high,
                    double low, double close, long volume, int spreadPoints,
                    double prevClose)
  {
   if(spreadPoints <= 0)
      spreadPoints = InpDefaultSpreadPoints;

   double spreadPts = (double)spreadPoints;
   double slipPts = EstimateSlippagePoints(spreadPts, open, prevClose);
   double spreadPrice = spreadPts * _Point;
   double slipPrice = slipPts * _Point;

   MqlDateTime dt;
   TimeToStruct(barTime, dt);
   int digits = PriceDigits();
   string line = StringFormat("%04d%02d%02d,%02d:%02d:%02d,%s,%s,%s,%s,%s,%d,%s,%s,%s\r\n",
                              dt.year, dt.mon, dt.day, dt.hour, dt.min, dt.sec,
                              DoubleToString(open, digits),
                              DoubleToString(high, digits),
                              DoubleToString(low, digits),
                              DoubleToString(close, digits),
                              IntegerToString(volume),
                              spreadPoints,
                              DoubleToString(slipPts, 2),
                              DoubleToString(spreadPrice, digits),
                              DoubleToString(slipPrice, digits));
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
      Print("SQX master export: no M1 bars available. Open an M1 chart and download history first.");
      FileClose(handle);
      return;
     }

   MqlRates first[];
   int firstCopied = CopyRates(_Symbol, PERIOD_M1, total - 1, 1, first);
   if(firstCopied != 1)
     {
      PrintFormat("SQX master export: cannot read the oldest M1 bar (error %d)", GetLastError());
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

   g_prevClose = 0.0;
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
                        rates[i].low, rates[i].close, rates[i].tick_volume,
                        rates[i].spread, g_prevClose);
         g_prevClose = rates[i].close;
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
         PrintFormat("SQX master export: %I64d bars written...", written);
        }
     }

   FileFlush(handle);
   FileClose(handle);
   PrintFormat("SQX master export finished: %I64d bars -> %s", written, g_filePath);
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
                  g_curLow, g_curClose, g_curVol, g_curSpread,
                  g_curPrevClose);
   g_lastWrittenTs = g_curTs;
   g_streamCount++;
  }

//+------------------------------------------------------------------+
void StreamOnCalculate(const int rates_total, const datetime &time[],
                       const double &open[], const double &high[],
                       const double &low[], const double &close[],
                       const long &tick_volume[], const int &spread[])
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
         g_prevClose = close[i];
         g_lastWrittenTs = time[i];
         continue;
        }
      if(g_to > 0 && time[i] > g_to)
         break;
      WriteBarValues(g_streamHandle, time[i], open[i], high[i],
                     low[i], close[i], tick_volume[i], spread[i],
                     g_prevClose);
      g_prevClose = close[i];
      g_lastWrittenTs = time[i];
      g_streamCount++;
     }

   g_curTs = time[last];
   g_curOpen = open[last];
   g_curHigh = high[last];
   g_curLow = low[last];
   g_curClose = close[last];
   g_curVol = tick_volume[last];
   g_curSpread = spread[last];
   g_curPrevClose = g_prevClose;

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
      Print("SQX master export: From time must be earlier than To time.");
      return INIT_FAILED;
     }
   if(InpDefaultSpreadPoints < 0)
     {
      Print("SQX master export: Fallback spread cannot be negative.");
      return INIT_FAILED;
     }

   string symbolPart = InpFileSymbol;
   if(symbolPart == "")
      symbolPart = _Symbol;
   g_fileName = InpFileName;
   if(g_fileName == "")
      g_fileName = SanitizeName(symbolPart) + "-M1-master.csv";
   else
     {
      string lower = g_fileName;
      StringToLower(lower);
      if(StringLen(lower) < 4 || StringSubstr(lower, StringLen(lower) - 4) != ".csv")
         g_fileName += ".csv";
     }

   IndicatorSetString(INDICATOR_SHORTNAME, "SQX Master Data Exporter");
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

   StreamOnCalculate(rates_total, time, open, high, low, close, tick_volume, spread);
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
   PrintFormat("SQX master stream finished: %I64d bars -> %s", g_streamCount, g_filePath);
  }
//+------------------------------------------------------------------+
