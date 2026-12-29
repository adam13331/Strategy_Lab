//+------------------------------------------------------------------+
//|                                                       MT5AO.mq5  |
//|         MetaTrader 5 built-in Awesome Oscillator for SQX Lab     |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "MetaTrader 5 built-in Awesome Oscillator"
#property indicator_separate_window
#property indicator_buffers 1
#property indicator_plots   1
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrDodgerBlue
#property indicator_label1  "AO"

input int InpFastPeriod=5;   // Fast period
input int InpSlowPeriod=34;  // Slow period

double ExtAO[];

int OnInit()
  {
   SetIndexBuffer(0,ExtAO,INDICATOR_DATA);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 Awesome Oscillator");
   return(INIT_SUCCEEDED);
  }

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
   if(rates_total<=0)
      return(0);
   int fast=(InpFastPeriod>0?InpFastPeriod:5);
   int slow=(InpSlowPeriod>0?InpSlowPeriod:34);
   int need=MathMax(fast,slow)-1;
   int start=(prev_calculated>0 && prev_calculated<=rates_total)?prev_calculated-1:0;
   for(int i=start;i<rates_total && !IsStopped();i++)
     {
      if(i<need)
        {
         ExtAO[i]=EMPTY_VALUE;
         continue;
        }
      double sf=0.0;
      for(int k=0;k<fast;k++)
         sf+=(high[i-k]+low[i-k])/2.0;
      double ss=0.0;
      for(int k=0;k<slow;k++)
         ss+=(high[i-k]+low[i-k])/2.0;
      ExtAO[i]=sf/fast-ss/slow;
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
