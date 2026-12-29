//+------------------------------------------------------------------+
//|                                                      MT5MFI.mq5  |
//|            MetaTrader 5 built-in Money Flow Index for SQX Lab    |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "MetaTrader 5 built-in Money Flow Index"
#property indicator_separate_window
#property indicator_minimum 0
#property indicator_maximum 100
#property indicator_level1 20
#property indicator_level2 80
#property indicator_buffers 1
#property indicator_plots   1
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrDodgerBlue
#property indicator_label1  "MFI"

input int InpMFIPeriod=14;  // Period

double ExtMFI[];

int OnInit()
  {
   SetIndexBuffer(0,ExtMFI,INDICATOR_DATA);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 MFI");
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
   int period=(InpMFIPeriod>0?InpMFIPeriod:14);
   int start=(prev_calculated>0 && prev_calculated<=rates_total)?prev_calculated-1:0;
   for(int i=start;i<rates_total && !IsStopped();i++)
     {
      if(i<period)
        {
         ExtMFI[i]=EMPTY_VALUE;
         continue;
        }
      double positive=0.0;
      double negative=0.0;
      for(int j=1;j<=period;j++)
        {
         int idx=i-j;
         double cur_tp=(high[idx+1]+low[idx+1]+close[idx+1])/3.0;
         double prev_tp=(high[idx]+low[idx]+close[idx])/3.0;
         double vol=(double)(volume[idx+1]!=0?volume[idx+1]:tick_volume[idx+1]);
         if(cur_tp>prev_tp)
            positive+=vol*cur_tp;
         else if(cur_tp<prev_tp)
            negative+=vol*cur_tp;
        }
      if(negative!=0.0)
         ExtMFI[i]=100.0-100.0/(1.0+positive/negative);
      else
         ExtMFI[i]=100.0;
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
