//+------------------------------------------------------------------+
//|                                                     MT5MACD.mq5  |
//|                       MetaTrader 5 built-in MACD for SQX Lab     |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "MetaTrader 5 built-in MACD (EMA line, SMA signal, histogram)"
#property indicator_separate_window
#property indicator_buffers 6
#property indicator_plots   2
#property indicator_type1   DRAW_HISTOGRAM
#property indicator_color1  clrSilver
#property indicator_width1  2
#property indicator_type2   DRAW_LINE
#property indicator_color2  clrRed
#property indicator_label1  "MACD"
#property indicator_label2  "Signal"

input int InpFastEMA=12;    // Fast EMA period
input int InpSlowEMA=26;    // Slow EMA period
input int InpSignalSMA=9;   // Signal SMA period
input int InpPrice=1;       // Applied price (1 close, 2 open, 3 high, 4 low, 5 median, 6 typical, 7 weighted)

double ExtMacd[];
double ExtSignal[];
double ExtHist[];
double ExtFast[];
double ExtSlow[];
double ExtLine[];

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
   SetIndexBuffer(0,ExtMacd,INDICATOR_DATA);
   SetIndexBuffer(1,ExtSignal,INDICATOR_DATA);
   SetIndexBuffer(2,ExtHist,INDICATOR_DATA);
   SetIndexBuffer(3,ExtFast,INDICATOR_CALCULATIONS);
   SetIndexBuffer(4,ExtSlow,INDICATOR_CALCULATIONS);
   SetIndexBuffer(5,ExtLine,INDICATOR_CALCULATIONS);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 MACD");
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
   int fast=(InpFastEMA>0?InpFastEMA:12);
   int slow=(InpSlowEMA>0?InpSlowEMA:26);
   int sig=(InpSignalSMA>0?InpSignalSMA:9);
   double af=2.0/(fast+1);
   double as=2.0/(slow+1);
   int line_start=MathMax(fast,slow)-1;
   int sig_start=line_start+sig-1;
   int start=(prev_calculated>0 && prev_calculated<=rates_total)?prev_calculated-1:0;
   for(int i=start;i<rates_total && !IsStopped();i++)
     {
      double p=AppliedPrice(InpPrice,open[i],high[i],low[i],close[i]);
      if(i==0)
        {
         ExtFast[0]=p;
         ExtSlow[0]=p;
        }
      else
        {
         ExtFast[i]=ExtFast[i-1]+af*(p-ExtFast[i-1]);
         ExtSlow[i]=ExtSlow[i-1]+as*(p-ExtSlow[i-1]);
        }
      ExtLine[i]=ExtFast[i]-ExtSlow[i];
      if(i<line_start)
         ExtMacd[i]=EMPTY_VALUE;
      else
         ExtMacd[i]=ExtLine[i];
      if(i<sig_start)
        {
         ExtSignal[i]=EMPTY_VALUE;
         ExtHist[i]=EMPTY_VALUE;
        }
      else
        {
         double sum=0.0;
         for(int k=0;k<sig;k++)
            sum+=ExtLine[i-k];
         double s=sum/sig;
         ExtSignal[i]=s;
         ExtHist[i]=ExtLine[i]-s;
        }
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
