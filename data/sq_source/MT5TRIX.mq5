//+------------------------------------------------------------------+
//|                                                     MT5TRIX.mq5  |
//|                    MetaTrader 5 built-in TRIX for SQX Lab        |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "MetaTrader 5 built-in TRIX with signal SMA"
#property indicator_separate_window
#property indicator_buffers 5
#property indicator_plots   2
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrRed
#property indicator_type2   DRAW_LINE
#property indicator_color2  clrDodgerBlue
#property indicator_label1  "TRIX"
#property indicator_label2  "Signal"

input int InpPeriodEMA=14;     // EMA period
input int InpSignalPeriod=9;   // Signal period
input int InpPrice=1;          // Applied price (1 close, 2 open, 3 high, 4 low, 5 median, 6 typical, 7 weighted)

double ExtTrix[];
double ExtSignal[];
double ExtE1[];
double ExtE2[];
double ExtE3[];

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
   SetIndexBuffer(0,ExtTrix,INDICATOR_DATA);
   SetIndexBuffer(1,ExtSignal,INDICATOR_DATA);
   SetIndexBuffer(2,ExtE1,INDICATOR_CALCULATIONS);
   SetIndexBuffer(3,ExtE2,INDICATOR_CALCULATIONS);
   SetIndexBuffer(4,ExtE3,INDICATOR_CALCULATIONS);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 TRIX");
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
   int period=(InpPeriodEMA>0?InpPeriodEMA:14);
   int sn=(InpSignalPeriod>0?InpSignalPeriod:9);
   double alpha=2.0/(period+1);
   int e1_start=period-1;
   int e2_start=2*period-2;
   int e3_start=3*period-3;
   int trix_start=e3_start+1;
   int sig_start=trix_start+sn-1;
   int start=(prev_calculated>0 && prev_calculated<=rates_total)?prev_calculated-1:0;
   for(int i=start;i<rates_total && !IsStopped();i++)
     {
      double pr=AppliedPrice(InpPrice,open[i],high[i],low[i],close[i]);
      if(i==0)
         ExtE1[0]=pr;
      else
         ExtE1[i]=ExtE1[i-1]+alpha*(pr-ExtE1[i-1]);
      if(i<e1_start)
         ExtE2[i]=0.0;
      else if(i==e1_start)
         ExtE2[i]=ExtE1[i];
      else
         ExtE2[i]=ExtE2[i-1]+alpha*(ExtE1[i]-ExtE2[i-1]);
      if(i<e2_start)
         ExtE3[i]=0.0;
      else if(i==e2_start)
         ExtE3[i]=ExtE2[i];
      else
         ExtE3[i]=ExtE3[i-1]+alpha*(ExtE2[i]-ExtE3[i-1]);
      if(i<trix_start)
        {
         ExtTrix[i]=EMPTY_VALUE;
        }
      else
        {
         double prev=ExtE3[i-1];
         ExtTrix[i]=(prev!=0.0?100.0*(ExtE3[i]-prev)/prev:EMPTY_VALUE);
        }
      if(i<sig_start)
        {
         ExtSignal[i]=EMPTY_VALUE;
        }
      else
        {
         double sum=0.0;
         for(int k=0;k<sn;k++)
            sum+=ExtTrix[i-k];
         ExtSignal[i]=sum/sn;
        }
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
