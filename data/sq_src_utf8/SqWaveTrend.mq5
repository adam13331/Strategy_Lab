//+------------------------------------------------------------------+
//|                                                  SqWaveTrend.mq5 |
//|                           Copyright © 2017, StrategyQuant s.r.o. |
//|                                     http://www.strategyquant.com |
//+------------------------------------------------------------------+
#property copyright   "Copyright © 2017, StrategyQuant s.r.o."
#property link        "http://www.strategyquant.com"
#property description "WaveTrend Oscillator"

#property indicator_separate_window
#property indicator_buffers 6
#property indicator_plots   2
#property indicator_type1   DRAW_LINE
#property indicator_color1  Green
#property indicator_width1  1
#property indicator_type2   DRAW_LINE
#property indicator_color2  Red
#property indicator_width2  1
#property indicator_label1  "WT1"
#property indicator_label2  "WT2"
#property indicator_minimum -80
#property indicator_maximum 80

//--- input parameters
input int ChannelLength = 10;  // Channel Length
input int AverageLength = 21;  // Average Length

//--- indicator buffers
double WT1Buffer[];
double WT2Buffer[];
double AvgPriceBuffer[];
double ESABuffer[];
double DBuffer[];
double CIBuffer[];

//--- global variables
double esaMultiplier;
double dMultiplier;
double tciMultiplier;
double wt2Multiplier;

//+------------------------------------------------------------------+
//| Custom indicator initialization function                         |
//+------------------------------------------------------------------+
int OnInit()
{


   //--- indicator buffers mapping
   SetIndexBuffer(0, WT1Buffer, INDICATOR_DATA);
   SetIndexBuffer(1, WT2Buffer, INDICATOR_DATA);
   SetIndexBuffer(2, AvgPriceBuffer, INDICATOR_CALCULATIONS);
   SetIndexBuffer(3, ESABuffer, INDICATOR_CALCULATIONS);
   SetIndexBuffer(4, DBuffer, INDICATOR_CALCULATIONS);
   SetIndexBuffer(5, CIBuffer, INDICATOR_CALCULATIONS);

   //--- set array series
   ArraySetAsSeries(WT1Buffer, false);
   ArraySetAsSeries(WT2Buffer, false);
   ArraySetAsSeries(AvgPriceBuffer, false);
   ArraySetAsSeries(ESABuffer, false);
   ArraySetAsSeries(DBuffer, false);
   ArraySetAsSeries(CIBuffer, false);

   //--- indicator labels
   PlotIndexSetString(0, PLOT_LABEL, "WT1(" + IntegerToString(ChannelLength) + "," + IntegerToString(AverageLength) + ")");
   PlotIndexSetString(1, PLOT_LABEL, "WT2(" + IntegerToString(ChannelLength) + "," + IntegerToString(AverageLength) + ")");

   //--- calculate EMA multipliers
   esaMultiplier = 2.0 / (ChannelLength + 1.0);
   dMultiplier = 2.0 / (ChannelLength + 1.0);
   tciMultiplier = 2.0 / (AverageLength + 1.0);
   wt2Multiplier = 2.0 / (4.0 + 1.0); // SMA(4) approximated with EMA

   //--- indicator short name
   string short_name = "WaveTrend(" + IntegerToString(ChannelLength) + "," + IntegerToString(AverageLength) + ")";
   IndicatorSetString(INDICATOR_SHORTNAME, short_name);

   //--- set indicator digits
   IndicatorSetInteger(INDICATOR_DIGITS, 2);

   //--- initialization done
   return(INIT_SUCCEEDED);
}

//+------------------------------------------------------------------+
//| Custom indicator deinitialization function                      |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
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
   //--- set arrays as non-series
   ArraySetAsSeries(time, false);
   ArraySetAsSeries(open, false);
   ArraySetAsSeries(high, false);
   ArraySetAsSeries(low, false);
   ArraySetAsSeries(close, false);

   //--- check for minimum bars
   if(rates_total < MathMax(ChannelLength, AverageLength))
      return(0);

   //--- detect start position
   int start;
   if(prev_calculated > 1)
      start = prev_calculated - 1;
   else
   {
      start = 1;
      //--- initialize first values
      AvgPriceBuffer[0] = (high[0] + low[0] + close[0]) / 3.0;
      ESABuffer[0] = AvgPriceBuffer[0];
      DBuffer[0] = 0.0;
      CIBuffer[0] = 0.0;
      WT1Buffer[0] = 0.0;
      WT2Buffer[0] = 0.0;
   }

   //--- main loop
   for(int i = start; i < rates_total && !IsStopped(); i++)
   {
      //--- calculate average price (HLC3)
      double currentAvgPrice = (high[i] + low[i] + close[i]) / 3.0;
      AvgPriceBuffer[i] = currentAvgPrice;
      
      //--- calculate ESA (Exponential Smoothed Average)
      double currentEsa = esaMultiplier * currentAvgPrice + (1.0 - esaMultiplier) * ESABuffer[i - 1];
      ESABuffer[i] = currentEsa;
      
      //--- calculate D (smoothed absolute deviation)
      double absoluteDiff = MathAbs(currentAvgPrice - currentEsa);
      double currentD = dMultiplier * absoluteDiff + (1.0 - dMultiplier) * DBuffer[i - 1];
      DBuffer[i] = currentD;
      
      //--- calculate CI (similar to CCI)
      if(currentD != 0.0)
      {
         double currentCi = (currentAvgPrice - currentEsa) / (0.015 * currentD);
         CIBuffer[i] = currentCi;
         
         //--- calculate TCI (smoothed CI) - this becomes WT1
         double currentWT1 = tciMultiplier * currentCi + (1.0 - tciMultiplier) * WT1Buffer[i - 1];
         WT1Buffer[i] = currentWT1;
         
         //--- calculate WT2 (smoothed WT1)
         double currentWT2 = wt2Multiplier * currentWT1 + (1.0 - wt2Multiplier) * WT2Buffer[i - 1];
         WT2Buffer[i] = currentWT2;
      }
      else
      {
         CIBuffer[i] = 0.0;
         WT1Buffer[i] = i > 0 ? WT1Buffer[i - 1] : 0.0;
         WT2Buffer[i] = i > 0 ? WT2Buffer[i - 1] : 0.0;
      }
   }

   return(rates_total);
}
//+------------------------------------------------------------------+