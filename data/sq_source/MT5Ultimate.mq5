//+------------------------------------------------------------------+
//|                                                MT5Ultimate.mq5   |
//|        MetaTrader 5 built-in Ultimate Oscillator for SQX Lab     |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "MetaTrader 5 built-in Ultimate Oscillator"
#property indicator_separate_window
#property indicator_minimum 0
#property indicator_maximum 100
#property indicator_level1 30
#property indicator_level2 70
#property indicator_buffers 1
#property indicator_plots   1
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrDodgerBlue
#property indicator_label1  "Ultimate"

input int InpFastPeriod=7;     // Fast period
input int InpMiddlePeriod=14;  // Middle period
input int InpSlowPeriod=28;    // Slow period

double ExtUO[];

int OnInit()
  {
   SetIndexBuffer(0,ExtUO,INDICATOR_DATA);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 Ultimate Oscillator");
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
   int p1=(InpFastPeriod>0?InpFastPeriod:7);
   int p2=(InpMiddlePeriod>0?InpMiddlePeriod:14);
   int p3=(InpSlowPeriod>0?InpSlowPeriod:28);
   int periods[3];
   periods[0]=p1;
   periods[1]=p2;
   periods[2]=p3;
   int maxp=MathMax(p1,MathMax(p2,p3));
   int start=(prev_calculated>0 && prev_calculated<=rates_total)?prev_calculated-1:0;
   for(int i=start;i<rates_total && !IsStopped();i++)
     {
      if(i<maxp)
        {
         ExtUO[i]=EMPTY_VALUE;
         continue;
        }
      double ratios[3];
      bool ok=true;
      for(int q=0;q<3;q++)
        {
         double sb=0.0;
         double st=0.0;
         for(int k=0;k<periods[q];k++)
           {
            int idx=i-k;
            if(idx<1)
              {
               ok=false;
               break;
              }
            double pc=close[idx-1];
            double lm=MathMin(low[idx],pc);
            double hm=MathMax(high[idx],pc);
            sb+=close[idx]-lm;
            st+=hm-lm;
           }
         if(!ok || st==0.0)
           {
            ok=false;
            break;
           }
         ratios[q]=sb/st;
        }
      if(ok)
         ExtUO[i]=100.0*(4.0*ratios[0]+2.0*ratios[1]+ratios[2])/7.0;
      else
         ExtUO[i]=EMPTY_VALUE;
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
