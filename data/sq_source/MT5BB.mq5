//+------------------------------------------------------------------+
//|                                                       MT5BB.mq5  |
//|               MetaTrader 5 built-in Bollinger Bands for SQX Lab  |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "MetaTrader 5 built-in Bollinger Bands with %B and width ratio"
#property indicator_chart_window
#property indicator_buffers 5
#property indicator_plots   3
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrLightSeaGreen
#property indicator_type2   DRAW_LINE
#property indicator_color2  clrLightSeaGreen
#property indicator_type3   DRAW_LINE
#property indicator_color3  clrLightSeaGreen
#property indicator_label1  "Middle"
#property indicator_label2  "Upper"
#property indicator_label3  "Lower"

input int    InpBandsPeriod=20;       // Period
input double InpBandsDeviations=2.0;  // Deviations
input int    InpPrice=1;              // Applied price (1 close, 2 open, 3 high, 4 low, 5 median, 6 typical, 7 weighted)

double ExtMid[];
double ExtUpper[];
double ExtLower[];
double ExtPctB[];
double ExtWidth[];

double AppliedPrice(const int mode,const double o,const double h,const double l,const double c)
  {
   if(mode==2) return(o);
   if(mode==3) return(h);
   if(mode==4) return(l);
   if(mode==5) return((h+l)/2.0);
   if(mode==6) return((h+l+c)/3.0);
   if(mode==7) return((h+l+2.0*c)/4.0);
   return(c);
  }

int OnInit()
  {
   SetIndexBuffer(0,ExtMid,INDICATOR_DATA);
   SetIndexBuffer(1,ExtUpper,INDICATOR_DATA);
   SetIndexBuffer(2,ExtLower,INDICATOR_DATA);
   SetIndexBuffer(3,ExtPctB,INDICATOR_DATA);
   SetIndexBuffer(4,ExtWidth,INDICATOR_DATA);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 Bollinger Bands");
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
   int period=(InpBandsPeriod>1?InpBandsPeriod:20);
   if(period<2)
      period=2;
   double dev=InpBandsDeviations;
   int start=(prev_calculated>0 && prev_calculated<=rates_total)?prev_calculated-1:0;
   for(int i=start;i<rates_total && !IsStopped();i++)
     {
      if(i<period-1)
        {
         ExtMid[i]=EMPTY_VALUE;
         ExtUpper[i]=EMPTY_VALUE;
         ExtLower[i]=EMPTY_VALUE;
         ExtPctB[i]=EMPTY_VALUE;
         ExtWidth[i]=EMPTY_VALUE;
         continue;
        }
      double sum=0.0;
      for(int k=0;k<period;k++)
         sum+=AppliedPrice(InpPrice,open[i-k],high[i-k],low[i-k],close[i-k]);
      double mid=sum/period;
      double var=0.0;
      for(int k=0;k<period;k++)
        {
         double diff=AppliedPrice(InpPrice,open[i-k],high[i-k],low[i-k],close[i-k])-mid;
         var+=diff*diff;
        }
      double sd=MathSqrt(var/period);
      double up=mid+dev*sd;
      double lo=mid-dev*sd;
      double cur=AppliedPrice(InpPrice,open[i],high[i],low[i],close[i]);
      double span=up-lo;
      ExtMid[i]=mid;
      ExtUpper[i]=up;
      ExtLower[i]=lo;
      ExtPctB[i]=(span!=0.0?(cur-lo)/span:EMPTY_VALUE);
      ExtWidth[i]=(mid!=0.0?span/mid:EMPTY_VALUE);
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
