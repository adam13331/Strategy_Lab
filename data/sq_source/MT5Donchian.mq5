//+------------------------------------------------------------------+
//|                                                 MT5Donchian.mq5  |
//|           Donchian Channel of the previous N bars for SQX Lab    |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "Donchian channel of the previous N bars (causal breakout levels)"
#property indicator_chart_window
#property indicator_buffers 3
#property indicator_plots   3
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrBlue
#property indicator_type2   DRAW_LINE
#property indicator_color2  clrGray
#property indicator_type3   DRAW_LINE
#property indicator_color3  clrRed
#property indicator_label1  "Upper"
#property indicator_label2  "Middle"
#property indicator_label3  "Lower"

input int InpDonchianPeriod=20;  // Period

double ExtUpper[];
double ExtMid[];
double ExtLower[];

int OnInit()
  {
   SetIndexBuffer(0,ExtUpper,INDICATOR_DATA);
   SetIndexBuffer(1,ExtMid,INDICATOR_DATA);
   SetIndexBuffer(2,ExtLower,INDICATOR_DATA);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 Donchian Channel");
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
   int period=(InpDonchianPeriod>0?InpDonchianPeriod:20);
   int start=(prev_calculated>0 && prev_calculated<=rates_total)?prev_calculated-1:0;
   for(int i=start;i<rates_total && !IsStopped();i++)
     {
      if(i<period)
        {
         ExtUpper[i]=EMPTY_VALUE;
         ExtMid[i]=EMPTY_VALUE;
         ExtLower[i]=EMPTY_VALUE;
         continue;
        }
      double hi=high[i-period];
      double lo=low[i-period];
      for(int k=i-period+1;k<=i-1;k++)
        {
         if(high[k]>hi)
            hi=high[k];
         if(low[k]<lo)
            lo=low[k];
        }
      ExtUpper[i]=hi;
      ExtLower[i]=lo;
      ExtMid[i]=(hi+lo)/2.0;
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
