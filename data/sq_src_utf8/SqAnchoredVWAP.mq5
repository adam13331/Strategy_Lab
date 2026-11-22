//+------------------------------------------------------------------+
//|                                              SqAnchoredVWAP.mq5  |
//|                           Copyright © 2026, StrategyQuant s.r.o. |
//|                                     http://www.strategyquant.com |
//+------------------------------------------------------------------+
#property copyright   "Copyright © 2024, StrategyQuant s.r.o."
#property link        "http://www.strategyquant.com"
#property description "Anchored VWAP with standard deviation bands"
#property version     "1.00"

#property indicator_chart_window
#property indicator_buffers 3
#property indicator_plots   3
#property indicator_type1   DRAW_LINE
#property indicator_type2   DRAW_LINE
#property indicator_type3   DRAW_LINE
#property indicator_color1  clrYellow
#property indicator_color2  clrGreen
#property indicator_color3  clrRed
#property indicator_width1  2
#property indicator_width2  1
#property indicator_width3  1
#property indicator_style1  STYLE_SOLID
#property indicator_style2  STYLE_DOT
#property indicator_style3  STYLE_DOT
#property indicator_label1  "VWAP"
#property indicator_label2  "Upper"
#property indicator_label3  "Lower"

//--- input parameters
//+------------------------------------------------------------------+
//|  SessionType options:                                            |
//|  1  - Daily                                                      |
//|  2  - Weekly                                                     |
//|  3  - Monthly                                                    |
//+------------------------------------------------------------------+
input int    SessionType = 1;     // Session Type (1=Daily,2=Weekly,3=Monthly)
input double StdDevMult  = 1.0;   // Standard Deviation Multiplier

//---- output buffers
double ExtVWAPBuffer[];
double ExtUpperBuffer[];
double ExtLowerBuffer[];

//--- session tracking variables
uint currentSessionEnd = 0;

//--- cumulative values for current session (stored as running totals)
double cumPV = 0;        // Cumulative (Price * Volume)
double cumVolume = 0;    // Cumulative Volume  
double cumPV2 = 0;       // Cumulative (Price^2 * Volume) for variance

//+------------------------------------------------------------------+
//| Custom indicator initialization function                         |
//+------------------------------------------------------------------+
int OnInit()
{

   
   // Indicator buffers mapping
   SetIndexBuffer(0, ExtVWAPBuffer, INDICATOR_DATA);
   SetIndexBuffer(1, ExtUpperBuffer, INDICATOR_DATA);
   SetIndexBuffer(2, ExtLowerBuffer, INDICATOR_DATA);
   
   // Use series indexing (shift 0 = newest bar)
   ArraySetAsSeries(ExtVWAPBuffer, true);
   ArraySetAsSeries(ExtUpperBuffer, true);
   ArraySetAsSeries(ExtLowerBuffer, true);
   
   // Indicator short name
   string sessionName = "";
   switch(SessionType)
   {
      case 1: sessionName = "D"; break;
      case 2: sessionName = "W"; break;
      case 3: sessionName = "M"; break;
   }
   string short_name = "AVWAP(" + sessionName + "," + DoubleToString(StdDevMult, 1) + ")";
   IndicatorSetString(INDICATOR_SHORTNAME, short_name);
   
   return(INIT_SUCCEEDED);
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
   // Use series indexing (matches Java's get(0) = current bar)
   ArraySetAsSeries(time, true);
   ArraySetAsSeries(open, true);
   ArraySetAsSeries(high, true);
   ArraySetAsSeries(low, true);
   ArraySetAsSeries(close, true);
   ArraySetAsSeries(tick_volume, true);
   ArraySetAsSeries(volume, true);
   
   // Reset on first calculation
   if(prev_calculated == 0)
   {
      currentSessionEnd = 0;
      cumPV = 0;
      cumVolume = 0;
      cumPV2 = 0;
   }
   
   // Calculate limit - how far back to recalculate
   int limit = rates_total - (prev_calculated > 0 ? prev_calculated : 1);
   
   // Process bars from oldest to newest (limit down to 1)
   // With series indexing: higher index = older bar
   for(int i = limit; i > 0; i--)
   {
      datetime curTime = time[i];
      
      // Check if new session started
      if(isNewSessionStart(curTime))
      {
         // Reset cumulative values for new session
         cumPV = 0;
         cumVolume = 0;
         cumPV2 = 0;
      }
      
      // Typical price: (H + L + C) / 3 - standard VWAP calculation
      double typicalPrice = (high[i] + low[i] + close[i]) / 3.0;
      
      // Get volume (use tick_volume, fall back to 1 if zero)
      double vol = (double)tick_volume[i];
      if(vol <= 0)
         vol = 1;
      
      // Accumulate values
      cumPV += typicalPrice * vol;
      cumVolume += vol;
      cumPV2 += typicalPrice * typicalPrice * vol;
      
      // Calculate VWAP
      double vwap = cumPV / cumVolume;
      
      // Calculate volume-weighted standard deviation
      // Variance = E[X^2] - E[X]^2 = (Sum(P^2*V)/Sum(V)) - VWAP^2
      double variance = (cumPV2 / cumVolume) - (vwap * vwap);
      
      // Handle numerical precision issues
      if(variance < 0)
         variance = 0;
      
      double stdDev = MathSqrt(variance);
      
      // Set outputs
      ExtVWAPBuffer[i] = vwap;
      ExtUpperBuffer[i] = vwap + StdDevMult * stdDev;
      ExtLowerBuffer[i] = vwap - StdDevMult * stdDev;
   }
   
   // Handle bar 0 (current/newest bar)
   {
      datetime curTime = time[0];
      
      // Temporary cumulative values for bar 0
      double tempCumPV = cumPV;
      double tempCumVolume = cumVolume;
      double tempCumPV2 = cumPV2;
      
      // Check if new session started at bar 0
      if(currentSessionEnd == 0 || currentSessionEnd <= (uint)curTime)
      {
         // New session at bar 0 - reset temp values
         tempCumPV = 0;
         tempCumVolume = 0;
         tempCumPV2 = 0;
      }
      
      // Typical price for bar 0
      double typicalPrice = (high[0] + low[0] + close[0]) / 3.0;
      
      // Get volume
      double vol = (double)tick_volume[0];
      if(vol <= 0)
         vol = 1;
      
      // Add bar 0 to temp cumulative values
      tempCumPV += typicalPrice * vol;
      tempCumVolume += vol;
      tempCumPV2 += typicalPrice * typicalPrice * vol;
      
      // Calculate VWAP for bar 0
      double vwap = tempCumPV / tempCumVolume;
      
      // Calculate variance and stddev
      double variance = (tempCumPV2 / tempCumVolume) - (vwap * vwap);
      if(variance < 0)
         variance = 0;
      double stdDev = MathSqrt(variance);
      
      // Set outputs for bar 0
      ExtVWAPBuffer[0] = vwap;
      ExtUpperBuffer[0] = vwap + StdDevMult * stdDev;
      ExtLowerBuffer[0] = vwap - StdDevMult * stdDev;
   }
   
   return(rates_total);
}

//+------------------------------------------------------------------+
//| Check if new session starts at given time                        |
//+------------------------------------------------------------------+
bool isNewSessionStart(datetime time)
{
   if(currentSessionEnd == 0 || currentSessionEnd <= (uint)time)
   {
      setSessionEndTime(time);
      return true;
   }
   return false;
}

//+------------------------------------------------------------------+
//| Calculate and set session end time based on SessionType          |
//+------------------------------------------------------------------+
void setSessionEndTime(datetime time)
{
   uint curDayStart = (uint)time;
   curDayStart = curDayStart - (curDayStart % (24 * 3600)); // Remove hours, minutes, seconds
   
   MqlDateTime timeStruct;
   TimeToStruct(time, timeStruct);
   
   switch(SessionType)
   {
      case 1: // Daily
         currentSessionEnd = curDayStart + (24 * 3600);
         break;
         
      case 2: // Weekly
         curDayStart -= getWeekDayIndex(timeStruct) * 24 * 3600;
         currentSessionEnd = curDayStart + (7 * 24 * 3600);
         break;
         
      case 3: // Monthly
         curDayStart = curDayStart - ((timeStruct.day - 1) * 24 * 3600);
         currentSessionEnd = curDayStart + (getMonthDaysCount(curDayStart) * 24 * 3600);
         break;
         
      default:
         currentSessionEnd = curDayStart + (24 * 3600);
   }
}

//+------------------------------------------------------------------+
//| Get weekday index (Monday=0, Sunday=6)                           |
//+------------------------------------------------------------------+
int getWeekDayIndex(MqlDateTime &dateTime)
{
   int dayOfWeek = dateTime.day_of_week - 1;
   return dayOfWeek < 0 ? 6 : dayOfWeek;
}

//+------------------------------------------------------------------+
//| Get number of days in month                                      |
//+------------------------------------------------------------------+
int getMonthDaysCount(uint time)
{
   MqlDateTime timeStruct;
   TimeToStruct((datetime)time, timeStruct);
   int month = timeStruct.mon;
   int days = 0;
   
   while(timeStruct.day != 1 || timeStruct.mon == month)
   {
      time += 24 * 3600;
      TimeToStruct((datetime)time, timeStruct);
      days++;
   }
   
   return days;
}

//+------------------------------------------------------------------+