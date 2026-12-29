//+------------------------------------------------------------------+
//|                                                 MT5DeMarker.mq5  |
//|                MetaTrader 5 built-in DeMarker for SQX Lab        |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "MetaTrader 5 built-in DeMarker oscillator"
#property indicator_separate_window
#property indicator_buffers 1
#property indicator_plots   1
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrDodgerBlue
#property indicator_level1  0.3
#property indicator_level2  0.7
#property indicator_label1  "DeMarker"

input int InpDeMarkerPeriod=14;  // Period

double ExtDeMarker[];

int OnInit()
  {
   SetIndexBuffer(0,ExtDeMarker,INDICATOR_DATA);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 DeMarker");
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
   int period=(InpDeMarkerPeriod>0?InpDeMarkerPeriod:14);
   int start=(prev_calculated>0 && prev_calculated<=rates_total)?prev_calculated-1:0;
   for(int i=start;i<rates_total && !IsStopped();i++)
     {
      if(i<period-1)
        {
         ExtDeMarker[i]=EMPTY_VALUE;
         continue;
        }
      double sum_max=0.0;
      double sum_min=0.0;
      for(int k=0;k<period;k++)
        {
         int j=i-k;
         if(j<=0)
            continue;
         if(high[j]>high[j-1])
            sum_max+=high[j]-high[j-1];
         if(low[j-1]>low[j])
            sum_min+=low[j-1]-low[j];
        }
      double denom=sum_max+sum_min;
      ExtDeMarker[i]=(denom!=0.0?sum_max/denom:0.0);
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
