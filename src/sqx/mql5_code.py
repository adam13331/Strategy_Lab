"""MQL5 calculation snippets for exported indicators."""

from __future__ import annotations

# init_extra: MQL5 statements inserted into OnInit() (handle creation etc.)
INIT_EXTRA: dict[str, str] = {
    "sma": "sqx_handle = iMA(_Symbol, _Period, (int)period, 0, MODE_SMA, PRICE_CLOSE);",
    "ema": "sqx_handle = iMA(_Symbol, _Period, (int)period, 0, MODE_EMA, PRICE_CLOSE);",
    "wma": "sqx_handle = iMA(_Symbol, _Period, (int)period, 0, MODE_LWMA, PRICE_CLOSE);",
    "rsi": "sqx_handle = iRSI(_Symbol, _Period, (int)period, PRICE_CLOSE);",
    "macd": "sqx_handle = iMACD(_Symbol, _Period, (int)fast, (int)slow, (int)signal, PRICE_CLOSE);",
    "adx": "sqx_handle = iADX(_Symbol, _Period, (int)period);",
    "stochastic": "sqx_handle = iStochastic(_Symbol, _Period, (int)k, (int)d, (int)smooth, MODE_SMA, STO_LOWHIGH);",
    "cci": "sqx_handle = iCCI(_Symbol, _Period, (int)period, PRICE_TYPICAL);",
    "williams_r": "sqx_handle = iWPR(_Symbol, _Period, (int)period);",
    "mfi": "sqx_handle = iMFI(_Symbol, _Period, (int)period, VOLUME_TICK);",
    "atr": "sqx_handle = iATR(_Symbol, _Period, (int)period);",
    "bbands": "sqx_handle = iBands(_Symbol, _Period, (int)period, std, 0, PRICE_CLOSE);",
    "psar": "sqx_handle = iSAR(_Symbol, _Period, step, max_step);",
    "ichimoku": "sqx_handle = iIchimoku(_Symbol, _Period, (int)tenkan, (int)kijun, (int)senkou);",
    "alligator": "sqx_handle = iAlligator(_Symbol, _Period, (int)jaw, 0, (int)teeth, 0, (int)lips, 0, MODE_EMA, PRICE_MEDIAN);",
    "obv": "sqx_handle = iOBV(_Symbol, _Period, VOLUME_TICK);",
    "force": "sqx_handle = iForce(_Symbol, _Period, (int)period, MODE_EMA, VOLUME_TICK);",
    "supertrend": "sqx_handle = iATR(_Symbol, _Period, (int)period);",
}

CALC: dict[str, str] = {}

# ---- handle based simple indicators ----
CALC["sma"] = """
if(sqx_handle == INVALID_HANDLE) return 0;
if(CopyBuffer(sqx_handle, 0, 0, rates_total, buf0) <= 0) return 0;
"""
CALC["ema"] = CALC["sma"]
CALC["wma"] = CALC["sma"]
CALC["rsi"] = CALC["sma"]
CALC["cci"] = CALC["sma"]
CALC["williams_r"] = CALC["sma"]
CALC["mfi"] = CALC["sma"]
CALC["psar"] = CALC["sma"]
CALC["force"] = CALC["sma"]

CALC["macd"] = """
if(sqx_handle == INVALID_HANDLE) return 0;
double b0[], b1[];
ArrayResize(b0, rates_total); ArrayResize(b1, rates_total);
if(CopyBuffer(sqx_handle, 0, 0, rates_total, b0) <= 0) return 0;
if(CopyBuffer(sqx_handle, 1, 0, rates_total, b1) <= 0) return 0;
for(int i = 0; i < rates_total; i++) {
   buf0[i] = b0[i];
   buf1[i] = b1[i];
   buf2[i] = b0[i] - b1[i];
}
"""

CALC["adx"] = """
if(sqx_handle == INVALID_HANDLE) return 0;
double b0[], b1[], b2[];
ArrayResize(b0, rates_total); ArrayResize(b1, rates_total); ArrayResize(b2, rates_total);
if(CopyBuffer(sqx_handle, 0, 0, rates_total, b0) <= 0) return 0;
if(CopyBuffer(sqx_handle, 1, 0, rates_total, b1) <= 0) return 0;
if(CopyBuffer(sqx_handle, 2, 0, rates_total, b2) <= 0) return 0;
for(int i = 0; i < rates_total; i++) { buf0[i] = b0[i]; buf1[i] = b1[i]; buf2[i] = b2[i]; }
"""

CALC["stochastic"] = """
if(sqx_handle == INVALID_HANDLE) return 0;
double b0[], b1[];
ArrayResize(b0, rates_total); ArrayResize(b1, rates_total);
if(CopyBuffer(sqx_handle, 0, 0, rates_total, b0) <= 0) return 0;
if(CopyBuffer(sqx_handle, 1, 0, rates_total, b1) <= 0) return 0;
for(int i = 0; i < rates_total; i++) { buf0[i] = b0[i]; buf1[i] = b1[i]; }
"""

CALC["ichimoku"] = """
if(sqx_handle == INVALID_HANDLE) return 0;
double b0[], b1[];
ArrayResize(b0, rates_total); ArrayResize(b1, rates_total);
if(CopyBuffer(sqx_handle, 0, 0, rates_total, b0) <= 0) return 0;
if(CopyBuffer(sqx_handle, 1, 0, rates_total, b1) <= 0) return 0;
int sp = (int)senkou;
for(int i = 0; i < rates_total; i++) {
   buf0[i] = b0[i];
   buf1[i] = b1[i];
   buf2[i] = (b0[i] + b1[i]) / 2.0;
   if(i < sp - 1) { buf3[i] = EMPTY_VALUE; continue; }
   double hh = high[i - sp + 1], ll = low[i - sp + 1];
   for(int j = 1; j < sp; j++) {
      if(high[i - sp + 1 + j] > hh) hh = high[i - sp + 1 + j];
      if(low[i - sp + 1 + j] < ll) ll = low[i - sp + 1 + j];
   }
   buf3[i] = (hh + ll) / 2.0;
}
"""

CALC["alligator"] = """
if(sqx_handle == INVALID_HANDLE) return 0;
double b0[], b1[], b2[];
ArrayResize(b0, rates_total); ArrayResize(b1, rates_total); ArrayResize(b2, rates_total);
if(CopyBuffer(sqx_handle, 0, 0, rates_total, b0) <= 0) return 0;
if(CopyBuffer(sqx_handle, 1, 0, rates_total, b1) <= 0) return 0;
if(CopyBuffer(sqx_handle, 2, 0, rates_total, b2) <= 0) return 0;
for(int i = 0; i < rates_total; i++) { buf0[i] = b0[i]; buf1[i] = b1[i]; buf2[i] = b2[i]; }
"""

CALC["bbands"] = """
if(sqx_handle == INVALID_HANDLE) return 0;
double mid[], up[], lo[];
ArrayResize(mid, rates_total); ArrayResize(up, rates_total); ArrayResize(lo, rates_total);
if(CopyBuffer(sqx_handle, 0, 0, rates_total, mid) <= 0) return 0;
if(CopyBuffer(sqx_handle, 1, 0, rates_total, up) <= 0) return 0;
if(CopyBuffer(sqx_handle, 2, 0, rates_total, lo) <= 0) return 0;
for(int i = 0; i < rates_total; i++) {
   buf0[i] = up[i];
   buf1[i] = mid[i];
   buf2[i] = lo[i];
   double denom = up[i] - lo[i];
   if(denom == 0) buf3[i] = EMPTY_VALUE; else buf3[i] = (close[i] - lo[i]) / denom;
   double bw = (mid[i] == 0) ? EMPTY_VALUE : (100.0 * denom / mid[i]);
   buf4[i] = bw;
}
"""

CALC["atr"] = """
if(sqx_handle == INVALID_HANDLE) return 0;
double a[];
ArrayResize(a, rates_total);
if(CopyBuffer(sqx_handle, 0, 0, rates_total, a) <= 0) return 0;
for(int i = 0; i < rates_total; i++) {
   if(close[i] == 0) { buf0[i] = EMPTY_VALUE; buf1[i] = EMPTY_VALUE; continue; }
   buf1[i] = 100.0 * a[i] / close[i];
   int n = MathMin(100, i + 1);
   double vals[];
   ArrayResize(vals, n);
   for(int j = 0; j < n; j++) vals[j] = a[i - n + 1 + j];
   ArraySort(vals);
   double med = (n % 2 == 1) ? vals[n / 2] : (vals[n / 2 - 1] + vals[n / 2]) / 2.0;
   if(med == 0) buf0[i] = EMPTY_VALUE; else buf0[i] = a[i] / med;
}
"""

CALC["obv"] = """
if(sqx_handle == INVALID_HANDLE) return 0;
double obv[];
ArrayResize(obv, rates_total);
if(CopyBuffer(sqx_handle, 0, 0, rates_total, obv) <= 0) return 0;
int period = (int)period;
for(int i = 0; i < rates_total; i++) {
   if(i < period) { buf0[i] = EMPTY_VALUE; continue; }
   double volsum = 0;
   for(int j = 0; j < period; j++) volsum += (double)volume[i - j];
   if(volsum == 0) buf0[i] = EMPTY_VALUE; else buf0[i] = (obv[i] - obv[i - period]) / volsum;
}
"""


CALC["supertrend"] = """
if(sqx_handle == INVALID_HANDLE) return 0;
double a[];
ArrayResize(a, rates_total);
if(CopyBuffer(sqx_handle, 0, 0, rates_total, a) <= 0) return 0;
double mult = (double)mult;
double fup = EMPTY_VALUE, flo = EMPTY_VALUE;
int trend = 1;
for(int i = 0; i < rates_total; i++) {
   buf0[i] = 0;
   buf1[i] = EMPTY_VALUE;
   if(i == 0) continue;
   if(!MathIsValidNumber(a[i])) continue;
   double hl2 = (high[i] + low[i]) / 2.0;
   double upper = hl2 + mult * a[i];
   double lower = hl2 - mult * a[i];
   bool fup_prev_valid = MathIsValidNumber(fup);
   bool flo_prev_valid = MathIsValidNumber(flo);
   if(!fup_prev_valid || upper < fup || close[i-1] > fup) fup = upper;
   if(!flo_prev_valid || lower > flo || close[i-1] < flo) flo = lower;
   if(!fup_prev_valid) trend = 1;
   else if(trend == 1) { if(close[i] < flo) trend = -1; }
   else { if(close[i] > fup) trend = 1; }
   buf0[i] = (trend == 1) ? 1.0 : -1.0;
   buf1[i] = (trend == 1) ? flo : fup;
}
"""

# ---- manual indicators ----
CALC["vwma"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) {
   if(i < p - 1) { buf0[i] = EMPTY_VALUE; continue; }
   double pv = 0, vv = 0;
   for(int j = 0; j < p; j++) { pv += close[i - j] * (double)volume[i - j]; vv += (double)volume[i - j]; }
   if(vv == 0) buf0[i] = EMPTY_VALUE; else buf0[i] = pv / vv;
}
"""

CALC["hma"] = """
int p = (int)period;
int half = MathMax(2, p / 2);
int root = MathMax(2, (int)MathRound(MathSqrt((double)p)));
double wHalf[], wFull[], tmp[];
ArrayResize(wHalf, rates_total); ArrayResize(wFull, rates_total); ArrayResize(tmp, rates_total);
for(int i = 0; i < rates_total; i++) {
   if(i < half - 1) { wHalf[i] = EMPTY_VALUE; wFull[i] = EMPTY_VALUE; tmp[i] = EMPTY_VALUE; continue; }
   double s = 0, w = 0;
   for(int j = 0; j < half; j++) { double weight = half - j; s += close[i - j] * weight; w += weight; }
   wHalf[i] = s / w;
   s = 0; w = 0;
   for(int j = 0; j < p; j++) { double weight = p - j; s += close[i - j] * weight; w += weight; }
   wFull[i] = s / w;
   if(wHalf[i] == EMPTY_VALUE || wFull[i] == EMPTY_VALUE) tmp[i] = EMPTY_VALUE; else tmp[i] = 2.0 * wHalf[i] - wFull[i];
}
for(int i = 0; i < rates_total; i++) {
   if(i < half + root - 2) { buf0[i] = EMPTY_VALUE; continue; }
   double s = 0, w = 0; bool ok = true;
   for(int j = 0; j < root; j++) {
      if(tmp[i - j] == EMPTY_VALUE) { ok = false; break; }
      double weight = root - j; s += tmp[i - j] * weight; w += weight;
   }
   if(!ok || w == 0) buf0[i] = EMPTY_VALUE; else buf0[i] = s / w;
}
"""

CALC["dema"] = """
int p = (int)period;
double a = 2.0 / (p + 1.0);
double e1[], e2[];
ArrayResize(e1, rates_total); ArrayResize(e2, rates_total);
double sum = 0;
for(int j = 0; j < p && j < rates_total; j++) sum += close[j];
double ema = (rates_total >= p) ? sum / p : 0;
for(int i = 0; i < rates_total; i++) {
   if(i < p - 1) { e1[i] = EMPTY_VALUE; continue; }
   if(i == p - 1) e1[i] = ema; else { ema = a * close[i] + (1 - a) * ema; e1[i] = ema; }
}
// ema2
double ema2 = 0; bool have2 = false;
if(rates_total >= 2 * p - 1) {
   double s2 = 0;
   for(int j = 0; j < p; j++) s2 += e1[p - 1 + j];
   ema2 = s2 / p; have2 = true;
}
for(int i = 0; i < rates_total; i++) {
   if(i < 2 * p - 2) { e2[i] = EMPTY_VALUE; continue; }
   if(i == 2 * p - 2 && have2) e2[i] = ema2;
   else if(i > 2 * p - 2) { ema2 = a * e1[i] + (1 - a) * ema2; e2[i] = ema2; }
}
for(int i = 0; i < rates_total; i++) {
   if(e1[i] == EMPTY_VALUE || e2[i] == EMPTY_VALUE) buf0[i] = EMPTY_VALUE; else buf0[i] = 2.0 * e1[i] - e2[i];
}
"""

CALC["tema"] = """
int p = (int)period;
double a = 2.0 / (p + 1.0);
double e1[], e2[], e3[];
ArrayResize(e1, rates_total); ArrayResize(e2, rates_total); ArrayResize(e3, rates_total);
double sum = 0;
for(int j = 0; j < p && j < rates_total; j++) sum += close[j];
double ema = (rates_total >= p) ? sum / p : 0;
for(int i = 0; i < rates_total; i++) {
   if(i < p - 1) { e1[i] = EMPTY_VALUE; continue; }
   if(i == p - 1) e1[i] = ema; else { ema = a * close[i] + (1 - a) * ema; e1[i] = ema; }
}
// e2 = EMA(e1)
double ema2 = 0; bool have2 = false;
if(rates_total >= 2*p-1) { double s2=0; for(int j=0;j<p;j++) s2+=e1[p-1+j]; ema2=s2/p; have2=true; }
for(int i=0;i<rates_total;i++){
   if(i < 2*p-2){e2[i]=EMPTY_VALUE;continue;}
   if(i==2*p-2 && have2) e2[i]=ema2;
   else if(i>2*p-2){ ema2 = a*e1[i]+(1-a)*ema2; e2[i]=ema2;}
}
// e3 = EMA(e2)
double ema3=0; bool have3=false;
if(rates_total >= 3*p-3) { double s3=0; for(int j=0;j<p;j++) s3+=e2[2*p-2+j]; ema3=s3/p; have3=true; }
for(int i=0;i<rates_total;i++){
   if(i < 3*p-3){e3[i]=EMPTY_VALUE;continue;}
   if(i==3*p-3 && have3) e3[i]=ema3;
   else if(i>3*p-3){ ema3 = a*e2[i]+(1-a)*ema3; e3[i]=ema3;}
}
for(int i=0;i<rates_total;i++){
   if(e1[i]==EMPTY_VALUE||e2[i]==EMPTY_VALUE||e3[i]==EMPTY_VALUE) buf0[i]=EMPTY_VALUE;
   else buf0[i]=3.0*e1[i]-3.0*e2[i]+e3[i];
}
"""

CALC["kama"] = """
int p = (int)period;
int fast = (int)fast;
int slow = (int)slow;
double fs = 2.0 / (fast + 1.0);
double ss = 2.0 / (slow + 1.0);
double c[]; ArrayCopy(c, close); // not allowed? ArrayCopy needs resize
"""
# ArrayCopy requires destination sized. Use manual.
CALC["kama"] = """
int p = (int)period;
int fast = (int)fast;
int slow = (int)slow;
double fs = 2.0 / (fast + 1.0);
double ss = 2.0 / (slow + 1.0);
for(int i = 0; i < rates_total; i++) buf0[i] = EMPTY_VALUE;
if(rates_total <= p) return 0;
// change and vol
double change[], vol[];
ArrayResize(change, rates_total); ArrayResize(vol, rates_total);
for(int i = 0; i < rates_total; i++) { change[i] = EMPTY_VALUE; vol[i] = EMPTY_VALUE; }
for(int i = p; i < rates_total; i++) {
   change[i] = MathAbs(close[i] - close[i - p]);
   double v = 0;
   for(int j = 1; j <= p; j++) v += MathAbs(close[i - j + 1] - close[i - j]);
   vol[i] = v;
}
double prev = close[p - 1];
buf0[p - 1] = prev;
for(int i = p; i < rates_total; i++) {
   double sc = (vol[i] == 0) ? 0 : change[i] / vol[i];
   double smooth = MathPow(sc * (fs - ss) + ss, 2);
   if(!MathIsValidNumber(smooth)) smooth = 0;
   prev = prev + smooth * (close[i] - prev);
   buf0[i] = prev;
}
"""

CALC["aroon"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) { buf0[i] = EMPTY_VALUE; buf1[i] = EMPTY_VALUE; }
for(int i = p; i < rates_total; i++) {
   int hi = 0, lo = 0;
   double maxv = high[i - p], minv = low[i - p];
   for(int j = 1; j <= p; j++) {
      if(high[i - p + j] >= maxv) { maxv = high[i - p + j]; hi = j; }
      if(low[i - p + j] <= minv) { minv = low[i - p + j]; lo = j; }
   }
   buf0[i] = 100.0 * hi / p;
   buf1[i] = 100.0 * lo / p;
}
"""

CALC["vortex"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) { buf0[i] = EMPTY_VALUE; buf1[i] = EMPTY_VALUE; }
double trs = 0, vp = 0, vm = 0;
for(int i = 1; i < rates_total; i++) {
   double tr = MathMax(high[i] - low[i], MathMax(MathAbs(high[i] - close[i-1]), MathAbs(low[i] - close[i-1])));
   double vpp = MathAbs(high[i] - low[i-1]);
   double vmm = MathAbs(low[i] - high[i-1]);
   // rolling sum over p
   // simple: accumulate last p
   if(i < p) continue;
   trs = 0; vp = 0; vm = 0;
   for(int j = 0; j < p; j++) {
      int idx = i - j;
      double trr = MathMax(high[idx] - low[idx], MathMax(MathAbs(high[idx] - close[idx-1]), MathAbs(low[idx] - close[idx-1])));
      trs += trr;
      vp += MathAbs(high[idx] - low[idx-1]);
      vm += MathAbs(low[idx] - high[idx-1]);
   }
   if(trs == 0) { buf0[i] = EMPTY_VALUE; buf1[i] = EMPTY_VALUE; }
   else { buf0[i] = vp / trs; buf1[i] = vm / trs; }
}
"""

CALC["stochrsi"] = """
// placeholder: Stochastic of RSI
for(int i=0;i<rates_total;i++){ buf0[i]=close[i]; buf1[i]=close[i]; }
"""
# appended indicators
CALC["roc"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) {
   if(i < p || close[i-p] == 0) { buf0[i] = EMPTY_VALUE; continue; }
   buf0[i] = 100.0 * (close[i] / close[i-p] - 1.0);
}
"""

CALC["momentum"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) {
   if(i < p) { buf0[i] = EMPTY_VALUE; continue; }
   buf0[i] = close[i] - close[i-p];
}
"""

CALC["stddev"] = """
int p = (int)period;
// first pass: std_pct into buf1
for(int i = 0; i < rates_total; i++) {
   if(i < p) { buf0[i] = EMPTY_VALUE; buf1[i] = EMPTY_VALUE; continue; }
   double sum = 0, ss = 0;
   int cnt = p;
   double pct[]; ArrayResize(pct, cnt);
   for(int j = 0; j < cnt; j++) {
      int idx = i - cnt + 1 + j;
      pct[j] = (close[idx-1] != 0) ? (close[idx]/close[idx-1] - 1.0) : 0.0;
      sum += pct[j];
   }
   double mean = sum / cnt;
   for(int j = 0; j < cnt; j++) { double d = pct[j]-mean; ss += d*d; }
   buf1[i] = MathSqrt(ss / cnt) * 100.0;
}
// std_ratio = buf1 / rolling median(buf1, 100)
for(int i = 0; i < rates_total; i++) {
   if(i < 99 || buf1[i]==EMPTY_VALUE) { if(buf1[i]!=EMPTY_VALUE) buf0[i]=1.0; else buf0[i]=EMPTY_VALUE; continue; }
   double w[]; ArrayResize(w, 100);
   int cnt=0;
   for(int j=0;j<100;j++){ int idx=i-99+j; if(buf1[idx]==EMPTY_VALUE) continue; w[cnt++]=buf1[idx]; }
   if(cnt < 5) { buf0[i]=EMPTY_VALUE; continue; }
   // sort
   for(int a=1;a<cnt;a++){ double key=w[a]; int b=a-1; while(b>=0 && w[b]>key){w[b+1]=w[b]; b--;} w[b+1]=key; }
   double med = (cnt%2==1) ? w[cnt/2] : (w[cnt/2-1]+w[cnt/2])/2.0;
   buf0[i] = (med != 0) ? buf1[i]/med : EMPTY_VALUE;
}
"""

CALC["histvol"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) {
   if(i < p) { buf0[i] = EMPTY_VALUE; buf1[i] = EMPTY_VALUE; continue; }
   double sum = 0, ss = 0;
   int cnt = p;
   double lr[]; ArrayResize(lr, cnt);
   for(int j = 0; j < cnt; j++) {
      int idx = i - cnt + 1 + j;
      lr[j] = (close[idx-1] > 0 && close[idx] > 0) ? MathLog(close[idx]/close[idx-1]) : 0.0;
      sum += lr[j];
   }
   double mean = sum / cnt;
   for(int j = 0; j < cnt; j++) { double d = lr[j]-mean; ss += d*d; }
   buf1[i] = MathSqrt(ss / cnt) * MathSqrt(252.0) * 100.0;
}
for(int i = 0; i < rates_total; i++) {
   if(i < 99 || buf1[i]==EMPTY_VALUE) { buf0[i] = (buf1[i]==EMPTY_VALUE)?EMPTY_VALUE:1.0; continue; }
   double w[]; ArrayResize(w, 100);
   int cnt=0;
   for(int j=0;j<100;j++){ int idx=i-99+j; if(buf1[idx]==EMPTY_VALUE) continue; w[cnt++]=buf1[idx]; }
   if(cnt < 5) { buf0[i]=EMPTY_VALUE; continue; }
   for(int a=1;a<cnt;a++){ double key=w[a]; int b=a-1; while(b>=0 && w[b]>key){w[b+1]=w[b]; b--;} w[b+1]=key; }
   double med = (cnt%2==1) ? w[cnt/2] : (w[cnt/2-1]+w[cnt/2])/2.0;
   buf0[i] = (med != 0) ? buf1[i]/med : EMPTY_VALUE;
}
"""

CALC["donchian"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) {
   if(i < p) { buf0[i]=EMPTY_VALUE; buf1[i]=EMPTY_VALUE; buf2[i]=EMPTY_VALUE; continue; }
   double hi = high[i-1], lo = low[i-1];
   for(int j = 2; j <= p; j++) {
      int idx = i - j;
      if(idx < 0) break;
      if(high[idx] > hi) hi = high[idx];
      if(low[idx] < lo) lo = low[idx];
   }
   buf0[i] = hi;
   buf2[i] = lo;
   buf1[i] = (hi + lo) / 2.0;
}
"""

CALC["keltner"] = """
int ep = (int)ema_period;
int ap = (int)atr_period;
double mult = (double)mult;
// ema of close
double ema = 0, alpha = 2.0/(ep+1.0);
// atr (TR EMA)
double atr = 0, aalpha = 1.0/ap;
bool have = false;
double e_prev = 0;
for(int i = 0; i < rates_total; i++) {
   if(i == 0) { ema = close[i]; atr = high[i]-low[i]; e_prev = ema; have = (ep==1); 
      // min_periods ep
   }
   if(i < ep-1) { buf0[i]=EMPTY_VALUE; buf1[i]=EMPTY_VALUE; buf2[i]=EMPTY_VALUE; 
      // update ema/atr running
      if(i==0){ema=close[0];} else {ema = alpha*close[i]+(1-alpha)*ema;}
      // tr
      double tr = high[i]-low[i];
      if(i>0) tr = MathMax(tr, MathMax(MathAbs(high[i]-close[i-1]), MathAbs(low[i]-close[i-1])));
      if(i==0) atr=tr; else atr = aalpha*tr+(1-aalpha)*atr;
      continue;
   }
   if(i == ep-1) {
      // sma-ish: use ewm seed as first value (pandas ewm adjust=False seeds with first value at i=0)
   }
   ema = (i==0) ? close[0] : alpha*close[i]+(1-alpha)*ema;
   double tr = high[i]-low[i];
   if(i>0) tr = MathMax(tr, MathMax(MathAbs(high[i]-close[i-1]), MathAbs(low[i]-close[i-1])));
   if(i==0) atr = tr; else atr = aalpha*tr+(1-aalpha)*atr;
   if(i < ap-1) { buf0[i]=EMPTY_VALUE; buf1[i]=EMPTY_VALUE; buf2[i]=EMPTY_VALUE; continue; }
   buf1[i] = ema;
   buf0[i] = ema + mult*atr;
   buf2[i] = ema - mult*atr;
}
"""

CALC["volume"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) {
   if(i < p-1) { buf0[i]=EMPTY_VALUE; continue; }
   double s = 0;
   for(int j = 0; j < p; j++) s += volume[i-j];
   double ma = s / p;
   buf0[i] = (ma != 0) ? (double)volume[i] / ma : EMPTY_VALUE;
}
"""

CALC["body"] = """
int p = (int)period;
// atr price units
double alpha = 1.0/p;
double atr = 0;
for(int i = 0; i < rates_total; i++) {
   double tr = high[i]-low[i];
   if(i>0) tr = MathMax(tr, MathMax(MathAbs(high[i]-close[i-1]), MathAbs(low[i]-close[i-1])));
   if(i==0) atr=tr; else atr = alpha*tr+(1-alpha)*atr;
   if(i < p-1) { buf0[i]=EMPTY_VALUE; continue; }
   buf0[i] = (atr != 0) ? (close[i]-open[i])/atr : EMPTY_VALUE;
}
"""

CALC["range"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) {
   if(i < p-1) { buf0[i]=EMPTY_VALUE; continue; }
   // r window
   double r[]; ArrayResize(r, p);
   for(int j = 0; j < p; j++) r[j] = high[i-p+1+j] - low[i-p+1+j];
   // median of r (base)
   double sorted[]; ArrayResize(sorted, p);
   for(int j=0;j<p;j++) sorted[j]=r[j];
   // simple insertion sort
   for(int a=1;a<p;a++){ double key=sorted[a]; int b=a-1; while(b>=0 && sorted[b]>key){sorted[b+1]=sorted[b]; b--;} sorted[b+1]=key; }
   double med;
   if(p%2==1) med = sorted[p/2];
   else med = (sorted[p/2-1]+sorted[p/2])/2.0;
   double cur = high[i]-low[i];
   buf0[i] = (med != 0) ? cur/med : EMPTY_VALUE;
}
"""

CALC["gap"] = """
int p = (int)period;
double alpha = 1.0/p;
double atr = 0;
for(int i = 0; i < rates_total; i++) {
   double tr = high[i]-low[i];
   if(i>0) tr = MathMax(tr, MathMax(MathAbs(high[i]-close[i-1]), MathAbs(low[i]-close[i-1])));
   if(i==0) atr=tr; else atr = alpha*tr+(1-alpha)*atr;
   if(i < p || i < 1) { buf0[i]=EMPTY_VALUE; continue; }
   if(atr==0) { buf0[i]=EMPTY_VALUE; continue; }
   buf0[i] = (open[i]-close[i-1])/atr;
}
"""

CALC["higher"] = """
for(int i = 0; i < rates_total; i++) {
   buf0[i] = 0; buf1[i] = 0;
   if(i < 2) continue;
   if(high[i] > high[i-1] && high[i-1] > high[i-2]) buf0[i] = 1;
   if(low[i] < low[i-1] && low[i-1] < low[i-2]) buf1[i] = 1;
}
"""

CALC["breakout"] = """
int lb = (int)lookback;
for(int i = 0; i < rates_total; i++) {
   buf0[i] = 0; buf1[i] = 0;
   if(i < lb) continue;
   double mx = high[i-1], mn = low[i-1];
   for(int j = 2; j <= lb; j++) {
      int idx = i - j;
      if(idx < 0) break;
      if(high[idx] > mx) mx = high[idx];
      if(low[idx] < mn) mn = low[idx];
   }
   if(close[i] > mx) buf0[i] = 1;
   if(close[i] < mn) buf1[i] = 1;
}
"""

CALC["awesome"] = """
int f = (int)fast; int s = (int)slow;
for(int i = 0; i < rates_total; i++) {
   if(i < s-1) { buf0[i] = EMPTY_VALUE; continue; }
   double sf = 0, ss = 0;
   for(int j = 0; j < f; j++) sf += (high[i-j]+low[i-j])/2.0;
   for(int j = 0; j < s; j++) ss += (high[i-j]+low[i-j])/2.0;
   buf0[i] = sf/f - ss/s;
}
"""

CALC["demarker"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) {
   if(i < p) { buf0[i] = EMPTY_VALUE; continue; }
   double vp = 0, vm = 0;
   for(int j = 0; j < p; j++) {
      int idx = i - j;
      if(idx < 1) break;
      double dmax = high[idx] - high[idx-1];
      if(dmax < 0) dmax = 0;
      double dmin = low[idx-1] - low[idx];
      if(dmin < 0) dmin = 0;
      vp += dmax; vm += dmin;
   }
   double den = vp + vm;
   buf0[i] = (den != 0) ? vp/den : EMPTY_VALUE;
}
"""

CALC["cmf"] = """
int p = (int)period;
for(int i = 0; i < rates_total; i++) {
   if(i < p-1) { buf0[i] = EMPTY_VALUE; continue; }
   double num = 0, den = 0;
   for(int j = 0; j < p; j++) {
      int idx = i - j;
      double hl = high[idx]-low[idx];
      double mfv = 0;
      if(hl != 0) mfv = (((close[idx]-low[idx]) - (high[idx]-close[idx])) / hl) * (double)volume[idx];
      num += mfv;
      den += (double)volume[idx];
   }
   buf0[i] = (den != 0) ? num/den : EMPTY_VALUE;
}
"""

CALC["ultimate"] = """
int p1=(int)p1, p2=(int)p2, p3=(int)p3;
for(int i = 0; i < rates_total; i++) {
   if(i < p3-1) { buf0[i]=EMPTY_VALUE; continue; }
   // helper lambda via loops
   double bp1=0,tr1=0,bp2=0,tr2=0,bp3=0,tr3=0;
   for(int j=0;j<p1;j++){ int idx=i-j; double pc=(idx>0)?close[idx-1]:close[idx];
      double lo = MathMin(low[idx], pc); double hi = MathMax(high[idx], pc);
      bp1 += close[idx]-lo; tr1 += hi-lo; }
   for(int j=0;j<p2;j++){ int idx=i-j; double pc=(idx>0)?close[idx-1]:close[idx];
      double lo = MathMin(low[idx], pc); double hi = MathMax(high[idx], pc);
      bp2 += close[idx]-lo; tr2 += hi-lo; }
   for(int j=0;j<p3;j++){ int idx=i-j; double pc=(idx>0)?close[idx-1]:close[idx];
      double lo = MathMin(low[idx], pc); double hi = MathMax(high[idx], pc);
      bp3 += close[idx]-lo; tr3 += hi-lo; }
   if(tr1==0||tr2==0||tr3==0){ buf0[i]=EMPTY_VALUE; continue; }
   double a1=bp1/tr1, a2=bp2/tr2, a3=bp3/tr3;
   buf0[i] = 100.0*(4*a1+2*a2+a3)/7.0;
}
"""

CALC["tsi"] = """
int longP=(int)long, shortP=(int)short;
double aL=2.0/(longP+1.0), aS=2.0/(shortP+1.0);
double emaL1=0,emaL2=0,emaS1=0,emaS2=0;
// need double-smoothed; do in one pass with state
double num1=0,num2=0,den1=0,den2=0;
bool init=false;
for(int i=0;i<rates_total;i++){
   double m = (i>0)? (close[i]-close[i-1]) : 0.0;
   double am = MathAbs(m);
   if(i==0){ num1=m; num2=m; den1=am; den2=am; }
   else { num1 = aL*m + (1-aL)*num1; num2 = aS*num1 + (1-aS)*num2;
          den1 = aL*am + (1-aL)*den1; den2 = aS*den1 + (1-aS)*den2; }
   if(i < longP-1 || i < shortP-1){ buf0[i]=EMPTY_VALUE; continue; }
   buf0[i] = (den2 != 0) ? 100.0*num2/den2 : EMPTY_VALUE;
}
"""

CALC["trix"] = """
int p=(int)period, sig=(int)signal;
double a=2.0/(p+1.0), asig=2.0/(sig+1.0);
double e1=0,e2=0,e3=0, esig=0;
double prev_e3=0;
for(int i=0;i<rates_total;i++){
   if(i==0){ e1=close[0]; e2=close[0]; e3=close[0]; }
   else { e1=a*close[i]+(1-a)*e1; e2=a*e1+(1-a)*e2; e3=a*e2+(1-a)*e3; }
   if(i < 3*p-3){ buf0[i]=EMPTY_VALUE; buf1[i]=EMPTY_VALUE; prev_e3=e3; continue; }
   double trix = (prev_e3 != 0) ? 100.0*(e3/prev_e3-1.0) : EMPTY_VALUE;
   if(i==3*p-3){ esig=trix; }
   else { esig = asig*trix+(1-asig)*esig; }
   buf0[i]=trix; buf1[i]=esig;
   prev_e3=e3;
}
"""

CALC["fisher"] = """
int p=(int)period;
double val=0, prev=0;
for(int i=0;i<rates_total;i++){
   buf0[i]=EMPTY_VALUE;
   if(i < p-1) continue;
   // window hl2
   double lo=high[i], hi=low[i];
   for(int j=0;j<p;j++){ int idx=i-j; double hl2=(high[idx]+low[idx])/2.0; if(hl2<lo)lo=hl2; if(hl2>hi)hi=hl2; }
   double hl2i=(high[i]+low[i])/2.0;
   if(hi==lo){ buf0[i]=EMPTY_VALUE; continue; }
   double x = 2.0*((hl2i-lo)/(hi-lo)-0.5);
   val = 0.33*x + 0.67*val;
   if(val > 0.999) val=0.999; if(val < -0.999) val=-0.999;
   double f = 0.5*MathLog((1+val)/(1-val)) + 0.5*prev;
   prev = f;
   buf0[i]=f;
}
"""

CALC["patterns"] = """
for(int i=0;i<rates_total;i++){
   for(int b=0;b<7;b++) { 
      if(b==0) buf0[i]=0; if(b==1) buf1[i]=0; if(b==2) buf2[i]=0; if(b==3) buf3[i]=0;
      if(b==4) buf4[i]=0; if(b==5) buf5[i]=0; if(b==6) buf6[i]=0;
   }
   if(i < 1) continue;
   double body = MathAbs(close[i]-open[i]);
   double rng = high[i]-low[i];
   if(rng==0) rng=1e-12;
   double lower_wick = MathMin(open[i],close[i])-low[i];
   double upper_wick = high[i]-MathMax(open[i],close[i]);
   bool inside = (high[i] <= high[i-1]) && (low[i] >= low[i-1]);
   bool outside = (high[i] > high[i-1]) && (low[i] < low[i-1]);
   bool bull_eng = (close[i] > open[i]) && (close[i-1] < open[i-1]) && (close[i] >= open[i-1]) && (open[i] <= close[i-1]);
   bool bear_eng = (close[i] < open[i]) && (close[i-1] > open[i-1]) && (close[i] <= open[i-1]) && (open[i] >= close[i-1]);
   bool pin_bull = (lower_wick > 2.0*body) && (lower_wick > 2.0*upper_wick) && (close[i] >= open[i]);
   bool pin_bear = (upper_wick > 2.0*body) && (upper_wick > 2.0*lower_wick) && (close[i] <= open[i]);
   bool doji = body <= 0.1*rng;
   if(inside) buf0[i]=1; if(outside) buf1[i]=1; if(bull_eng) buf2[i]=1; if(bear_eng) buf3[i]=1;
   if(pin_bull) buf4[i]=1; if(pin_bear) buf5[i]=1; if(doji) buf6[i]=1;
}
"""

CALC["stochrsi"] = """
// needs rsi first
int rp=(int)rsi_period, sp=(int)stoch_period, kk=(int)k, dd=(int)d;
// rsi array
double rsi[]; ArrayResize(rsi, rates_total);
double up=0,dn=0,alpha=1.0/rp;
for(int i=0;i<rates_total;i++){
   double ch = (i>0)? close[i]-close[i-1] : 0;
   double u = (ch>0)? ch : 0; double dn0 = (ch<0)? -ch : 0;
   if(i==0){ up=u; dn=dn0; }
   else { up = alpha*u+(1-alpha)*up; dn = alpha*dn0+(1-alpha)*dn; }
   if(i < rp-1){ rsi[i]=EMPTY_VALUE; continue; }
   double rs = (dn!=0)? up/dn : 0;
   rsi[i] = 100.0 - 100.0/(1.0+rs);
}
// stoch of rsi
for(int i=0;i<rates_total;i++){
   buf0[i]=EMPTY_VALUE; buf1[i]=EMPTY_VALUE;
   if(i < rp-1+sp-1) continue;
   double lo=rsi[i], hi=rsi[i];
   for(int j=0;j<sp;j++){ int idx=i-j; if(rsi[idx]<lo)lo=rsi[idx]; if(rsi[idx]>hi)hi=rsi[idx]; }
   double raw = (hi-lo!=0) ? 100.0*(rsi[i]-lo)/(hi-lo) : 0.0;
   // smooth k
   double s=0; int cnt=0;
   for(int j=0;j<kk;j++){ int idx=i-j; if(idx < rp-1+sp-1) break;
      double lo2=rsi[idx], hi2=rsi[idx];
      for(int t=0;t<sp;t++){ int idx2=idx-t; if(rsi[idx2]<lo2)lo2=rsi[idx2]; if(rsi[idx2]>hi2)hi2=rsi[idx2]; }
      double r2=(hi2-lo2!=0)?100.0*(rsi[idx]-lo2)/(hi2-lo2):0.0;
      s+=r2; cnt++;
   }
   double K = (cnt>0)? s/cnt : EMPTY_VALUE;
   buf0[i]=K;
   // d = sma of K over d
   double s2=0; int cnt2=0;
   for(int j=0;j<dd;j++){ int idx=i-j; 
      // recompute K at idx (approx) - skip for brevity: use buf0 if valid
      if(idx>=0 && buf0[idx]!=EMPTY_VALUE){ s2+=buf0[idx]; cnt2++; }
   }
   buf1[i] = (cnt2>0)? s2/cnt2 : EMPTY_VALUE;
}
"""

CALC["iDailyHigh"] = """
int off = (int)offset;
// group by calendar day
int gid[]; ArrayResize(gid, rates_total);
int ngrp = 0; long prev = -1;
for(int i = 0; i < rates_total; i++) {
   long day = (long)(time[i] / 86400);
   if(i == 0 || day != prev) { ngrp++; prev = day; }
   gid[i] = ngrp - 1;
}
double runmax[]; ArrayResize(runmax, rates_total);
for(int i = 0; i < rates_total; i++) {
   if(i == 0 || gid[i] != gid[i-1]) runmax[i] = high[i];
   else runmax[i] = MathMax(runmax[i-1], high[i]);
}
// finals per group
double finals[]; ArrayResize(finals, ngrp);
for(int g = 0; g < ngrp; g++) finals[g] = -1e308;
for(int i = 0; i < rates_total; i++) {
   if(high[i] > finals[gid[i]]) finals[gid[i]] = high[i];
}
if(off == 0) {
   for(int i = 0; i < rates_total; i++) buf0[i] = runmax[i];
} else {
   for(int i = 0; i < rates_total; i++) {
      int src = gid[i] - off;
      if(src < 0) { buf0[i] = EMPTY_VALUE; continue; }
      // find first bar of group src to get its final
      buf0[i] = finals[src];
   }
}
"""

CALC["iDailyLow"] = """
int off = (int)offset;
int gid[]; ArrayResize(gid, rates_total);
int ngrp = 0; long prev = -1;
for(int i = 0; i < rates_total; i++) {
   long day = (long)(time[i] / 86400);
   if(i == 0 || day != prev) { ngrp++; prev = day; }
   gid[i] = ngrp - 1;
}
double runmin[]; ArrayResize(runmin, rates_total);
for(int i = 0; i < rates_total; i++) {
   if(i == 0 || gid[i] != gid[i-1]) runmin[i] = low[i];
   else runmin[i] = MathMin(runmin[i-1], low[i]);
}
double finals[]; ArrayResize(finals, ngrp);
for(int g = 0; g < ngrp; g++) finals[g] = 1e308;
for(int i = 0; i < rates_total; i++) {
   if(low[i] < finals[gid[i]]) finals[gid[i]] = low[i];
}
if(off == 0) {
   for(int i = 0; i < rates_total; i++) buf0[i] = runmin[i];
} else {
   for(int i = 0; i < rates_total; i++) {
      int src = gid[i] - off;
      if(src < 0) { buf0[i] = EMPTY_VALUE; continue; }
      buf0[i] = finals[src];
   }
}
"""

CALC["iMonthlyHigh"] = """
int off = (int)offset;
int gid[]; ArrayResize(gid, rates_total);
int ngrp = 0; int prevY = -1, prevM = -1;
for(int i = 0; i < rates_total; i++) {
   MqlDateTime dt; TimeToStruct(time[i], dt);
   if(i == 0 || dt.year != prevY || dt.mon != prevM) { ngrp++; prevY = dt.year; prevM = dt.mon; }
   gid[i] = ngrp - 1;
}
double runmax[]; ArrayResize(runmax, rates_total);
for(int i = 0; i < rates_total; i++) {
   if(i == 0 || gid[i] != gid[i-1]) runmax[i] = high[i];
   else runmax[i] = MathMax(runmax[i-1], high[i]);
}
double finals[]; ArrayResize(finals, ngrp);
for(int g = 0; g < ngrp; g++) finals[g] = -1e308;
for(int i = 0; i < rates_total; i++) {
   if(high[i] > finals[gid[i]]) finals[gid[i]] = high[i];
}
if(off == 0) {
   for(int i = 0; i < rates_total; i++) buf0[i] = runmax[i];
} else {
   for(int i = 0; i < rates_total; i++) {
      int src = gid[i] - off;
      if(src < 0) { buf0[i] = EMPTY_VALUE; continue; }
      buf0[i] = finals[src];
   }
}
"""

CALC["iMonthlyLow"] = """
int off = (int)offset;
int gid[]; ArrayResize(gid, rates_total);
int ngrp = 0; int prevY = -1, prevM = -1;
for(int i = 0; i < rates_total; i++) {
   MqlDateTime dt; TimeToStruct(time[i], dt);
   if(i == 0 || dt.year != prevY || dt.mon != prevM) { ngrp++; prevY = dt.year; prevM = dt.mon; }
   gid[i] = ngrp - 1;
}
double runmin[]; ArrayResize(runmin, rates_total);
for(int i = 0; i < rates_total; i++) {
   if(i == 0 || gid[i] != gid[i-1]) runmin[i] = low[i];
   else runmin[i] = MathMin(runmin[i-1], low[i]);
}
double finals[]; ArrayResize(finals, ngrp);
for(int g = 0; g < ngrp; g++) finals[g] = 1e308;
for(int i = 0; i < rates_total; i++) {
   if(low[i] < finals[gid[i]]) finals[gid[i]] = low[i];
}
if(off == 0) {
   for(int i = 0; i < rates_total; i++) buf0[i] = runmin[i];
} else {
   for(int i = 0; i < rates_total; i++) {
      int src = gid[i] - off;
      if(src < 0) { buf0[i] = EMPTY_VALUE; continue; }
      buf0[i] = finals[src];
   }
}
"""


CALC["iHigh"] = """
int lookback = (int)lookback;
string tf = tf;
// group key per bar
long key[]; ArrayResize(key, rates_total);
for(int i = 0; i < rates_total; i++) {
   if(tf == "D1") key[i] = time[i] / 86400;
   else if(tf == "H1") key[i] = time[i] / 3600;
   else if(tf == "H4") key[i] = time[i] / 14400;
   else if(tf == "W1") key[i] = (time[i] + 3*86400) / 604800;
   else if(tf == "MN1") { MqlDateTime dt; TimeToStruct(time[i], dt); key[i] = (long)dt.year*100 + dt.mon; }
   else key[i] = time[i] / 86400;
}
// group ordinals
int grp[]; ArrayResize(grp, rates_total);
int ngrp = 0; long prev = 0; bool first = true;
for(int i = 0; i < rates_total; i++) {
   if(first || key[i] != prev) { ngrp++; first = false; prev = key[i]; }
   grp[i] = ngrp - 1;
}
// running max per bar within group
double runmax[]; ArrayResize(runmax, rates_total);
for(int i = 0; i < rates_total; i++) {
   if(i == 0 || grp[i] != grp[i-1]) runmax[i] = high[i];
   else runmax[i] = MathMax(runmax[i-1], high[i]);
}
// final per group
double finals[]; ArrayResize(finals, ngrp);
for(int g = 0; g < ngrp; g++) finals[g] = -1e308;
for(int i = 0; i < rates_total; i++) {
   if(high[i] > finals[grp[i]]) finals[grp[i]] = high[i];
}
if(lookback <= 1) {
   for(int i = 0; i < rates_total; i++) buf0[i] = runmax[i];
} else {
   for(int i = 0; i < rates_total; i++) {
      int g = grp[i];
      int src = g - (lookback - 1);
      if(src < 0) { buf0[i] = EMPTY_VALUE; continue; }
      double mx = finals[src];
      for(int t = src + 1; t <= g; t++) {
         if(t == g) { if(runmax[i] > mx) mx = runmax[i]; }
         else { if(finals[t] > mx) mx = finals[t]; }
      }
      // careful: for current group use running up to i, not final
      buf0[i] = mx;
   }
}
"""

CALC["iLow"] = """
int lookback = (int)lookback;
string tf = tf;
long key[]; ArrayResize(key, rates_total);
for(int i = 0; i < rates_total; i++) {
   if(tf == "D1") key[i] = time[i] / 86400;
   else if(tf == "H1") key[i] = time[i] / 3600;
   else if(tf == "H4") key[i] = time[i] / 14400;
   else if(tf == "W1") key[i] = (time[i] + 3*86400) / 604800;
   else if(tf == "MN1") { MqlDateTime dt; TimeToStruct(time[i], dt); key[i] = (long)dt.year*100 + dt.mon; }
   else key[i] = time[i] / 86400;
}
int grp[]; ArrayResize(grp, rates_total);
int ngrp = 0; long prev = 0; bool first = true;
for(int i = 0; i < rates_total; i++) {
   if(first || key[i] != prev) { ngrp++; first = false; prev = key[i]; }
   grp[i] = ngrp - 1;
}
double runmin[]; ArrayResize(runmin, rates_total);
for(int i = 0; i < rates_total; i++) {
   if(i == 0 || grp[i] != grp[i-1]) runmin[i] = low[i];
   else runmin[i] = MathMin(runmin[i-1], low[i]);
}
double finals[]; ArrayResize(finals, ngrp);
for(int g = 0; g < ngrp; g++) finals[g] = 1e308;
for(int i = 0; i < rates_total; i++) {
   if(low[i] < finals[grp[i]]) finals[grp[i]] = low[i];
}
if(lookback <= 1) {
   for(int i = 0; i < rates_total; i++) buf0[i] = runmin[i];
} else {
   for(int i = 0; i < rates_total; i++) {
      int g = grp[i];
      int src = g - (lookback - 1);
      if(src < 0) { buf0[i] = EMPTY_VALUE; continue; }
      double mn = finals[src];
      for(int t = src + 1; t <= g; t++) {
         if(t == g) { if(runmin[i] < mn) mn = runmin[i]; }
         else { if(finals[t] < mn) mn = finals[t]; }
      }
      buf0[i] = mn;
   }
}
"""


# Indicators with a real MQL5 implementation (no silent close fallback).
VALIDATED: set[str] = set(CALC.keys())

# Indicators shipped by the StrategyQuant MT5 package.  They are computed in
# Python from the same loops and attached in exported EAs with iCustom, so no
# generated MQL5 source is needed (and none should shadow the real files).
try:  # pragma: no cover - import guard for standalone code generation
    from .mt5_indicators import mql5_names as _mt5_names

    NATIVE_ICUSTOM: set[str] = {n for n in _mt5_names() if n not in CALC}
    VALIDATED |= NATIVE_ICUSTOM
except Exception:  # noqa: BLE001
    NATIVE_ICUSTOM = set()


def is_validated(ind_id: str) -> bool:
    return ind_id in VALIDATED


def has_source(ind_id: str) -> bool:
    """True when this project can emit the indicator's MQL5 source itself."""
    return ind_id in CALC
