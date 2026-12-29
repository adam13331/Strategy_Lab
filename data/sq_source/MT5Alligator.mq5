//+------------------------------------------------------------------+
//|                                                MT5Alligator.mq5  |
//|              MetaTrader 5 built-in Alligator for SQX Lab         |
//+------------------------------------------------------------------+
#property copyright "SQX Strategy Lab"
#property description "MetaTrader 5 built-in Alligator (jaw, teeth, lips, unshifted)"
#property indicator_chart_window
#property indicator_buffers 6
#property indicator_plots   3
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrBlue
#property indicator_type2   DRAW_LINE
#property indicator_color2  clrRed
#property indicator_type3   DRAW_LINE
#property indicator_color3  clrLime
#property indicator_label1  "Jaw"
#property indicator_label2  "Teeth"
#property indicator_label3  "Lips"

input int InpJawsPeriod=13;   // Jaw period
input int InpTeethPeriod=8;   // Teeth period
input int InpLipsPeriod=5;    // Lips period
input int InpPrice=5;         // Applied price (1 close, 2 open, 3 high, 4 low, 5 median, 6 typical, 7 weighted)

double ExtJaw[];
double ExtTeeth[];
double ExtLips[];
double ExtJawCalc[];
double ExtTeethCalc[];
double ExtLipsCalc[];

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
   SetIndexBuffer(0,ExtJaw,INDICATOR_DATA);
   SetIndexBuffer(1,ExtTeeth,INDICATOR_DATA);
   SetIndexBuffer(2,ExtLips,INDICATOR_DATA);
   SetIndexBuffer(3,ExtJawCalc,INDICATOR_CALCULATIONS);
   SetIndexBuffer(4,ExtTeethCalc,INDICATOR_CALCULATIONS);
   SetIndexBuffer(5,ExtLipsCalc,INDICATOR_CALCULATIONS);
   IndicatorSetString(INDICATOR_SHORTNAME,"MT5 Alligator");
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
   int jn=(InpJawsPeriod>0?InpJawsPeriod:13);
   int tn=(InpTeethPeriod>0?InpTeethPeriod:8);
   int ln=(InpLipsPeriod>0?InpLipsPeriod:5);
   int start=(prev_calculated>0 && prev_calculated<=rates_total)?prev_calculated-1:0;
   for(int i=start;i<rates_total && !IsStopped();i++)
     {
      double pr=AppliedPrice(InpPrice,open[i],high[i],low[i],close[i]);
      if(i==0)
        {
         ExtJawCalc[0]=pr;
         ExtTeethCalc[0]=pr;
         ExtLipsCalc[0]=pr;
        }
      else
        {
         ExtJawCalc[i]=ExtJawCalc[i-1]+(pr-ExtJawCalc[i-1])/jn;
         ExtTeethCalc[i]=ExtTeethCalc[i-1]+(pr-ExtTeethCalc[i-1])/tn;
         ExtLipsCalc[i]=ExtLipsCalc[i-1]+(pr-ExtLipsCalc[i-1])/ln;
        }
      ExtJaw[i]=(i>=jn-1?ExtJawCalc[i]:EMPTY_VALUE);
      ExtTeeth[i]=(i>=tn-1?ExtTeethCalc[i]:EMPTY_VALUE);
      ExtLips[i]=(i>=ln-1?ExtLipsCalc[i]:EMPTY_VALUE);
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
