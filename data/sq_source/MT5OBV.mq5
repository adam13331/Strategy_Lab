//+------------------------------------------------------------------+
//|                                                      MT5OBV.mq5  |
//|               MetaTrader 5 built-in OBV with slope for SQX Lab   |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "MetaTrader 5 built-in On Balance Volume and normalized slope"
#property indicator_separate_window
#property indicator_buffers 2
#property indicator_plots   1
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrDodgerBlue
#property indicator_label1  "OBV"

input int InpOBVPeriod=20;  // Slope period

double ExtOBV[];
double ExtSlope[];

int OnInit()
  {
   SetIndexBuffer(0,ExtOBV,INDICATOR_DATA);
   SetIndexBuffer(1,ExtSlope,INDICATOR_DATA);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 OBV");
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
   int period=(InpOBVPeriod>0?InpOBVPeriod:20);
   int start=(prev_calculated>0 && prev_calculated<=rates_total)?prev_calculated-1:0;
   for(int i=start;i<rates_total && !IsStopped();i++)
     {
      double v=(double)(volume[i]!=0?volume[i]:tick_volume[i]);
      if(i==0)
        {
         ExtOBV[0]=v;
         ExtSlope[0]=EMPTY_VALUE;
         continue;
        }
      if(close[i]>close[i-1])
         ExtOBV[i]=ExtOBV[i-1]+v;
      else if(close[i]<close[i-1])
         ExtOBV[i]=ExtOBV[i-1]-v;
      else
         ExtOBV[i]=ExtOBV[i-1];
      if(i<period)
        {
         ExtSlope[i]=EMPTY_VALUE;
         continue;
        }
      double sumv=0.0;
      for(int k=i-period+1;k<=i;k++)
        {
         double vk=(double)(volume[k]!=0?volume[k]:tick_volume[k]);
         sumv+=vk;
        }
      ExtSlope[i]=(sumv!=0.0?(ExtOBV[i]-ExtOBV[i-period])/sumv:EMPTY_VALUE);
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
