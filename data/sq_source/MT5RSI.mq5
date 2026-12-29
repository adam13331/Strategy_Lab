//+------------------------------------------------------------------+
//|                                                      MT5RSI.mq5  |
//|                       MetaTrader 5 built-in RSI for SQX Lab      |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "MetaTrader 5 built-in Relative Strength Index"
#property indicator_separate_window
#property indicator_minimum 0
#property indicator_maximum 100
#property indicator_level1 30
#property indicator_level2 70
#property indicator_buffers 3
#property indicator_plots   1
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrDodgerBlue
#property indicator_label1  "RSI"

input int InpPeriodRSI=14;  // Period
input int InpPrice=1;       // Applied price (1 close, 2 open, 3 high, 4 low, 5 median, 6 typical, 7 weighted)

double ExtRSI[];
double ExtPos[];
double ExtNeg[];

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

double RSIValue(const double pos,const double neg)
  {
   if(neg!=0.0)
      return(100.0-100.0/(1.0+pos/neg));
   if(pos!=0.0)
      return(100.0);
   return(50.0);
  }

int OnInit()
  {
   SetIndexBuffer(0,ExtRSI,INDICATOR_DATA);
   SetIndexBuffer(1,ExtPos,INDICATOR_CALCULATIONS);
   SetIndexBuffer(2,ExtNeg,INDICATOR_CALCULATIONS);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 RSI");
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
   int period=(InpPeriodRSI>0?InpPeriodRSI:14);
   if(prev_calculated>period+1 && prev_calculated<=rates_total)
     {
      int start=prev_calculated-1;
      for(int i=start;i<rates_total && !IsStopped();i++)
        {
         double cur=AppliedPrice(InpPrice,open[i],high[i],low[i],close[i]);
         double prv=AppliedPrice(InpPrice,open[i-1],high[i-1],low[i-1],close[i-1]);
         double diff=cur-prv;
         double up=(diff>0.0?diff:0.0);
         double dn=(diff<0.0?-diff:0.0);
         ExtPos[i]=(ExtPos[i-1]*(period-1)+up)/period;
         ExtNeg[i]=(ExtNeg[i-1]*(period-1)+dn)/period;
         ExtRSI[i]=RSIValue(ExtPos[i],ExtNeg[i]);
        }
      return(rates_total);
     }
   for(int i=0;i<rates_total;i++)
     {
      ExtRSI[i]=EMPTY_VALUE;
      ExtPos[i]=0.0;
      ExtNeg[i]=0.0;
     }
   if(rates_total<=period)
      return(rates_total);
   double sum_pos=0.0;
   double sum_neg=0.0;
   for(int i=1;i<=period;i++)
     {
      double cur=AppliedPrice(InpPrice,open[i],high[i],low[i],close[i]);
      double prv=AppliedPrice(InpPrice,open[i-1],high[i-1],low[i-1],close[i-1]);
      double diff=cur-prv;
      if(diff>0.0)
         sum_pos+=diff;
      else if(diff<0.0)
         sum_neg-=diff;
     }
   ExtPos[period]=sum_pos/period;
   ExtNeg[period]=sum_neg/period;
   ExtRSI[period]=RSIValue(ExtPos[period],ExtNeg[period]);
   for(int i=period+1;i<rates_total && !IsStopped();i++)
     {
      double cur=AppliedPrice(InpPrice,open[i],high[i],low[i],close[i]);
      double prv=AppliedPrice(InpPrice,open[i-1],high[i-1],low[i-1],close[i-1]);
      double diff=cur-prv;
      double up=(diff>0.0?diff:0.0);
      double dn=(diff<0.0?-diff:0.0);
      ExtPos[i]=(ExtPos[i-1]*(period-1)+up)/period;
      ExtNeg[i]=(ExtNeg[i-1]*(period-1)+dn)/period;
      ExtRSI[i]=RSIValue(ExtPos[i],ExtNeg[i]);
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
