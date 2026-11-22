//+------------------------------------------------------------------+
//|                                                        SqCOT.mq5 |
//|                                Copyright 2026, StrategyQuant      |
//|                            https://www.strategyquant.com           |
//+------------------------------------------------------------------+
//| COT (Commitment of Traders) indicator v2.0                        |
//| Reads the COT CSV files from MQL5\Files\SqCOT (or                 |
//| Common\Files\SqCOT) via SqCOTReader API.                          |
//| Use SqCOTDownloader EA to download data.                          |
//|                                                                    |
//| For Strategy Tester: the tester reads Common\Files\SqCOT, which   |
//| every successful download of SqCOTDownloader fills.               |
//+------------------------------------------------------------------+
#property copyright "StrategyQuant"
#property link      "https://www.strategyquant.com"
#property version   "2.00"
#property description "COT (Commitment of Traders) indicator"
#property description "Reads the COT CSV files from MQL5\\Files\\SqCOT (or Common\\Files\\SqCOT)."
#property description "Use SqCOTDownloader EA to download data."
#property description "COT data provided by SpreadCharts.com"
#property indicator_separate_window
#property indicator_buffers 5
#property indicator_plots   5

//--- plot properties
#property indicator_label1  "cpihedg"
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrDodgerBlue
#property indicator_style1  STYLE_SOLID
#property indicator_width1  1

#property indicator_label2  "ctihedg"
#property indicator_type2   DRAW_LINE
#property indicator_color2  clrOrangeRed
#property indicator_style2  STYLE_SOLID
#property indicator_width2  1

#property indicator_label3  "cpispec"
#property indicator_type3   DRAW_LINE
#property indicator_color3  clrLimeGreen
#property indicator_style3  STYLE_SOLID
#property indicator_width3  1

#property indicator_label4  "ctispec"
#property indicator_type4   DRAW_LINE
#property indicator_color4  clrGold
#property indicator_style4  STYLE_SOLID
#property indicator_width4  1

#property indicator_label5  "cpismall"
#property indicator_type5   DRAW_LINE
#property indicator_color5  clrMagenta
#property indicator_style5  STYLE_SOLID
#property indicator_width5  1

//--- levels
#property indicator_minimum   -0.05
#property indicator_maximum    1.05
#property indicator_level1     0.20
#property indicator_level2     0.80
#property indicator_levelcolor clrGray
#property indicator_levelstyle STYLE_DOT
#property indicator_levelwidth 1

//--- include COT reader API
#include <SqCOTReader.mqh>

//--- input parameters
input string CotIdentifier = "6E_52W";    // COT identifier (e.g. 6E_52, ES_156)
input int    ValueIndex    = 0;           // Value to highlight (0=cpihedg,1=ctihedg,2=cpispec,3=ctispec,4=cpismall)

//--- indicator buffers
double CpihedgBuffer[];
double CtihedgBuffer[];
double CpispecBuffer[];
double CtispecBuffer[];
double CpismallBuffer[];

//--- state
bool      DataLoaded = false;
string    LoadedVersion = "";
uint      LastLoadAttempt = 0;
uint      LastReloadCheck = 0;

//+------------------------------------------------------------------+
//| Custom indicator initialization function                         |
//+------------------------------------------------------------------+
int OnInit()
{
   //--- indicator buffers mapping
   SetIndexBuffer(0, CpihedgBuffer, INDICATOR_DATA);
   SetIndexBuffer(1, CtihedgBuffer, INDICATOR_DATA);
   SetIndexBuffer(2, CpispecBuffer, INDICATOR_DATA);
   SetIndexBuffer(3, CtispecBuffer, INDICATOR_DATA);
   SetIndexBuffer(4, CpismallBuffer, INDICATOR_DATA);

   //--- set empty value
   PlotIndexSetDouble(0, PLOT_EMPTY_VALUE, EMPTY_VALUE);
   PlotIndexSetDouble(1, PLOT_EMPTY_VALUE, EMPTY_VALUE);
   PlotIndexSetDouble(2, PLOT_EMPTY_VALUE, EMPTY_VALUE);
   PlotIndexSetDouble(3, PLOT_EMPTY_VALUE, EMPTY_VALUE);
   PlotIndexSetDouble(4, PLOT_EMPTY_VALUE, EMPTY_VALUE);

   //--- highlight the selected value with thicker line
   for(int i = 0; i < 5; i++)
   {
      if(i == ValueIndex)
         PlotIndexSetInteger(i, PLOT_LINE_WIDTH, 2);
      else
         PlotIndexSetInteger(i, PLOT_LINE_WIDTH, 1);
   }

   //--- short name
   string shortName = "SqCOT(" + CotIdentifier + ")";
   IndicatorSetString(INDICATOR_SHORTNAME, shortName);
   IndicatorSetInteger(INDICATOR_DIGITS, 3);

   //--- initialize COT reader and load data
   if(!COT_Initialize())
   {
      Print("SqCOT: ", COT_GetLastError());
      Print("SqCOT: Run SqCOTDownloader EA to download the COT data.");
      DataLoaded = false;
   }
   else
   {
      DataLoaded = COT_Load(CotIdentifier);
      if(!DataLoaded)
      {
         Print("SqCOT: ", COT_GetLastError());
         Print("SqCOT: Available identifiers may not include '", CotIdentifier, "'.");
      }
      else
      {
         LoadedVersion = COT_GetDatasetVersion();
         Print("SqCOT: Loaded COT data for ", CotIdentifier,
               ". Version: ", LoadedVersion,
               ", Stale: ", (COT_IsStale() ? "Yes" : "No"));
      }
   }

   return(INIT_SUCCEEDED);
}

//+------------------------------------------------------------------+
//| Custom indicator deinitialization                                 |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   COT_Deinitialize();
}

//+------------------------------------------------------------------+
//| Custom indicator iteration function                              |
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
   //--- calculate only new bars or all if first call
   int start = (prev_calculated > 0) ? prev_calculated - 1 : 0;

   if(!DataLoaded)
   {
      // the data may arrive later from SqCOTDownloader, try again every 5 s
      if(GetTickCount() - LastLoadAttempt < 5000)
         return 0;
      LastLoadAttempt = GetTickCount();
      if(COT_Initialize())
         DataLoaded = COT_Load(CotIdentifier);
      // nothing calculated: CopyBuffer of the strategy fails and it opens no position
      if(!DataLoaded)
         return 0;
      LoadedVersion = COT_GetDatasetVersion();
      Print("SqCOT: Data now available for ", CotIdentifier, ". Version: ", LoadedVersion);
      start = 0;
   }
   else if(!MQLInfoInteger(MQL_TESTER) && GetTickCount() - LastReloadCheck > 60000)
   {
      // a new download writes a new version
      LastReloadCheck = GetTickCount();
      if(COT_ReloadIfVersionChanged())
      {
         DataLoaded = COT_Load(CotIdentifier);
         if(!DataLoaded)
            return 0;
         LoadedVersion = COT_GetDatasetVersion();
         Print("SqCOT: Reloaded data after a COT data update. Version: ", LoadedVersion);
         start = 0;
      }
   }

   // never return rates_total without having filled the buffers
   for(int i = start; i < rates_total; i++)
   {
      CpihedgBuffer[i]  = COT_GetValue(CotIdentifier, COT_FIELD_CPIHEDG,  time[i]);
      CtihedgBuffer[i]  = COT_GetValue(CotIdentifier, COT_FIELD_CTIHEDG,  time[i]);
      CpispecBuffer[i]  = COT_GetValue(CotIdentifier, COT_FIELD_CPISPEC,  time[i]);
      CtispecBuffer[i]  = COT_GetValue(CotIdentifier, COT_FIELD_CTISPEC,  time[i]);
      CpismallBuffer[i] = COT_GetValue(CotIdentifier, COT_FIELD_CPISMALL, time[i]);
   }

   return(rates_total);
}
//+------------------------------------------------------------------+
