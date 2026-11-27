"""Compiled kernels for the SQX indicator ports.

Every indicator in ``mt5_indicators`` used to walk the bars in Python with numpy
scalars inside the loop, or call ``rolling.apply`` with a Python lambda.  Those
two shapes accounted for ~90% of a generation attempt.  The maths lives here
instead, compiled once by numba; the indicator functions keep their MQL5 input
order and output names and simply call these kernels.

Rules kept from the MQL5 sources:
* MQL5 ``Highest``/``Lowest`` use a *partial* window for the first
  ``period-1`` bars (the window is clipped at index 0), so ``roll_max_partial``
  reproduces that instead of emitting NaN;
* seeded recursions (``EMA``/``SMMA``/``Wilder``) start at value 0 and run from
  bar 0, exactly like ``_ema_series`` and ``_atr_sqx`` did;
* triangular/weighted windows are exact sums, so only the summation order can
  differ from numpy's pairwise reduction (differences are ~1e-13 relative).
"""

from __future__ import annotations

import numpy as np
from numba import njit

F = np.float64


# ------------------------------------------------------------------ primitives
@njit(cache=True, nogil=True)
def ema_seed(values: np.ndarray, period: int) -> np.ndarray:
    """MQL5 ExponentialMA seeded with the first value (no warm-up window)."""
    n = values.shape[0]
    out = np.empty(n, dtype=F)
    if n == 0:
        return out
    alpha = 2.0 / (period + 1.0)
    out[0] = values[0]
    for i in range(1, n):
        out[i] = out[i - 1] + alpha * (values[i] - out[i - 1])
    return out


@njit(cache=True, nogil=True)
def sma_full(values: np.ndarray, period: int) -> np.ndarray:
    """Simple MA over a full window; NaN until ``period`` values exist."""
    n = values.shape[0]
    out = np.full(n, np.nan, dtype=F)
    if period <= 0 or n < period:
        return out
    acc = 0.0
    bad = 0
    for i in range(n):
        v = values[i]
        acc += v
        if not np.isfinite(v):
            bad += 1
        if i >= period:
            old = values[i - period]
            acc -= old
            if not np.isfinite(old):
                bad -= 1
        if i >= period - 1 and bad == 0:
            out[i] = acc / period
    return out


@njit(cache=True, nogil=True)
def roll_max_partial(values: np.ndarray, period: int) -> np.ndarray:
    """MQL5 Highest(): window ``[i-period+1, i]`` clipped at 0."""
    n = values.shape[0]
    out = np.zeros(n, dtype=F)
    for i in range(n):
        lo = i - period + 1
        if lo < 0:
            lo = 0
        best = values[i]
        for a in range(lo, i):
            v = values[a]
            if v > best:
                best = v
        out[i] = best
    return out


@njit(cache=True, nogil=True)
def extremum(values: np.ndarray, period: int, want_max: bool) -> np.ndarray:
    """``_extremum``: 0 before the window fills, then min/max of the window."""
    n = values.shape[0]
    out = np.zeros(n, dtype=F)
    if period <= 0:
        return out
    for i in range(period - 1, n):
        best = values[i]
        for a in range(i - period + 1, i):
            v = values[a]
            if (v > best) if want_max else (v < best):
                best = v
        out[i] = best
    return out


@njit(cache=True, nogil=True)
def extremum_index(values: np.ndarray, period: int, want_max: bool) -> np.ndarray:
    """``_extremum_index``: bars since the extreme, 1e-8 tolerance kept."""
    n = values.shape[0]
    out = np.zeros(n, dtype=F)
    if period <= 0:
        return out
    for i in range(period - 1, n):
        best_idx = 0
        best = -1.0 if want_max else 1e7
        for a in range(i - period + 1, i + 1):
            v = values[a]
            better = (v - best > 1e-8) if want_max else (best - v > 1e-8)
            if better:
                best_idx = i - a
                best = v
        out[i] = float(best_idx)
    return out


@njit(cache=True, nogil=True)
def aroon(h: np.ndarray, l: np.ndarray, period: int) -> tuple:
    """SqAroon: SQX counts back from the current bar with strict ``>``."""
    n = h.shape[0]
    bulls = np.full(n, np.nan, dtype=F)
    bears = np.full(n, np.nan, dtype=F)
    if period <= 0:
        return bulls, bears
    for i in range(period - 1, n):
        hi_idx = 0
        hi_val = -1.0
        for a in range(i - period + 1, i + 1):
            if h[a] > hi_val:
                hi_idx = i - a
                hi_val = h[a]
        lo_idx = 0
        lo_val = 1e7
        for a in range(i - period + 1, i + 1):
            if l[a] < lo_val:
                lo_idx = i - a
                lo_val = l[a]
        bulls[i] = 100.0 - hi_idx * 100.0 / period
        bears[i] = 100.0 - lo_idx * 100.0 / period
    return bulls, bears


@njit(cache=True, nogil=True)
def linreg(value: np.ndarray, period: int) -> np.ndarray:
    """SqLinReg: least-squares value at the current bar (x = 0 newest)."""
    n = value.shape[0]
    out = np.full(n, np.nan, dtype=F)
    if period <= 0:
        return out
    sum_bars = period * (period - 1) * 0.5
    sum_sqr = (period - 1) * period * (2 * period - 1) / 6.0
    for i in range(period - 1, n):
        ok = True
        for a in range(i - period + 1, i + 1):
            if not np.isfinite(value[a]):
                ok = False
                break
        if not ok:
            continue
        sum_y = 0.0
        sum_1 = 0.0
        # x = 0 at the current bar, increasing towards older bars (SQX order)
        for k in range(period):
            sum_y += value[i - period + 1 + k]
            sum_1 += k * value[i - k]
        num1 = period * sum_1 - sum_bars * sum_y
        num2 = sum_bars * sum_bars - period * sum_sqr
        slope = num1 / num2 if num2 != 0 else 0.0
        intercept = (sum_y - slope * sum_bars) / period
        out[i] = intercept + slope * (period - 1)
    return out


@njit(cache=True, nogil=True)
def cci(value: np.ndarray, period: int) -> np.ndarray:
    n = value.shape[0]
    out = np.full(n, np.nan, dtype=F)
    if period <= 0:
        return out
    mul = 0.015 / period
    for i in range(period - 1, n):
        total = 0.0
        for a in range(i - period + 1, i + 1):
            total += value[a]
        sma = total / period
        dev = 0.0
        for a in range(i - period + 1, i + 1):
            dev += abs(value[a] - sma)
        dev *= mul
        out[i] = 0.0 if dev < 1e-10 else (value[i] - sma) / dev
    return out


@njit(cache=True, nogil=True)
def bbwidth(value: np.ndarray, period: int, deviations: float) -> np.ndarray:
    n = value.shape[0]
    out = np.full(n, np.nan, dtype=F)
    if period <= 0:
        return out
    for i in range(period - 1, n):
        ok = True
        total = 0.0
        for a in range(i - period + 1, i + 1):
            v = value[a]
            if not np.isfinite(v):
                ok = False
                break
            total += v
        if not ok:
            continue
        mean = total / period
        var = 0.0
        for a in range(i - period + 1, i + 1):
            var += (value[a] - mean) ** 2
        std = np.sqrt(var / period)
        out[i] = 0.0 if mean == 0 else 2.0 * deviations * std / mean
    return out


@njit(cache=True, nogil=True)
def ulcer(close: np.ndarray, period: int, ui_mode: int) -> np.ndarray:
    """SqUlcerIndex: mean of the MA over a window, then sqrt of mean squared pct."""
    n = close.shape[0]
    out = np.full(n, np.nan, dtype=F)
    if period <= 0 or n == 0:
        return out
    ma = sma_full(close, period)
    pct = np.zeros(n, dtype=F)
    tiny = np.finfo(np.float64).tiny
    for i in range(period - 1, n):
        ok = True
        for a in range(i - period + 1, i + 1):
            if not np.isfinite(ma[a]):
                ok = False
                break
        if not ok:
            continue
        if ui_mode == 2:
            best = ma[i - period + 1]
            for a in range(i - period + 2, i + 1):
                if ma[a] < best:
                    best = ma[a]
            ref = 1.0 / best
            pr = 1.0 / ma[i]
        else:
            best = ma[i - period + 1]
            for a in range(i - period + 2, i + 1):
                if ma[a] > best:
                    best = ma[a]
            ref = best
            pr = ma[i]
        ref = ref if ref != 0 else tiny
        pct[i] = ((pr - ref) / ref) ** 2
    for i in range(2 * period - 2, n):
        total = 0.0
        for a in range(i - period + 1, i + 1):
            total += pct[a]
        out[i] = np.sqrt(total / period) * 100.0
    return out


@njit(cache=True, nogil=True)
def vortex(h: np.ndarray, l: np.ndarray, c: np.ndarray, period: int) -> tuple:
    n = c.shape[0]
    rng = np.zeros(n, dtype=F)
    vmp = np.zeros(n, dtype=F)
    vmm = np.zeros(n, dtype=F)
    for i in range(n):
        if i == 0:
            rng[i] = h[i] - l[i]
            vmp[i] = abs(h[i] - l[i])
            vmm[i] = abs(l[i] - h[i])
        else:
            hi = h[i] if h[i] > c[i - 1] else c[i - 1]
            lo = l[i] if l[i] < c[i - 1] else c[i - 1]
            rng[i] = hi - lo
            vmp[i] = abs(h[i] - l[i - 1])
            vmm[i] = abs(l[i] - h[i - 1])
    plus = np.full(n, np.nan, dtype=F)
    minus = np.full(n, np.nan, dtype=F)
    if period <= 0:
        return plus, minus
    for i in range(n):
        lo = i - period + 1
        if lo < 0:
            lo = 0
        r_sum = 0.0
        p_sum = 0.0
        m_sum = 0.0
        for a in range(lo, i + 1):
            r_sum += rng[a]
            p_sum += vmp[a]
            m_sum += vmm[a]
        if r_sum == 0:
            continue
        plus[i] = p_sum / r_sum
        minus[i] = m_sum / r_sum
    return plus, minus


@njit(cache=True, nogil=True)
def efficiency(close: np.ndarray, period: int) -> np.ndarray:
    n = close.shape[0]
    out = np.full(n, np.nan, dtype=F)
    if period <= 0:
        return out
    for i in range(period, n):
        direction = abs(close[i] - close[i - period])
        noise = 0.0
        for a in range(i - period + 1, i + 1):
            noise += abs(close[a] - close[a - 1])
        out[i] = direction / (noise if noise != 0 else 1e-9)
    return out


@njit(cache=True, nogil=True)
def roc(close: np.ndarray, period: int) -> np.ndarray:
    n = close.shape[0]
    out = np.zeros(n, dtype=F)
    if period <= 0:
        return out
    for i in range(1, n):
        prev = close[i - period] if i >= period else 0.0
        out[i] = 0.0 if prev == 0 else (close[i] - prev) / prev * 100.0
    return out


@njit(cache=True, nogil=True)
def true_range(h: np.ndarray, l: np.ndarray, c: np.ndarray) -> np.ndarray:
    n = c.shape[0]
    tr = np.zeros(n, dtype=F)
    if n:
        tr[0] = h[0] - l[0]
    for i in range(1, n):
        th = c[i - 1] if c[i - 1] > h[i] else h[i]
        tl = c[i - 1] if c[i - 1] < l[i] else l[i]
        tr[i] = th - tl
    return tr


@njit(cache=True, nogil=True)
def atr_sqx(h: np.ndarray, l: np.ndarray, c: np.ndarray, period: int) -> np.ndarray:
    """SqATR: progressive mean while i < period, then Wilder smoothing."""
    n = c.shape[0]
    out = np.full(n, np.nan, dtype=F)
    if n == 0:
        return out
    out[0] = h[0] - l[0]
    for i in range(1, n):
        d1 = abs(l[i] - c[i - 1])
        d2 = h[i] - l[i]
        d3 = abs(h[i] - c[i - 1])
        tr = d1 if d1 > d2 else d2
        if d3 > tr:
            tr = d3
        prev = out[i - 1] if np.isfinite(out[i - 1]) else 0.0
        denom = i + 1 if i + 1 < period else period
        out[i] = (((denom - 1) * prev) + tr) / denom
    return out


@njit(cache=True, nogil=True)
def atr_mt5(h: np.ndarray, l: np.ndarray, c: np.ndarray, period: int) -> np.ndarray:
    """MetaTrader's built-in ATR: seeded with TR[0], Wilder thereafter."""
    n = c.shape[0]
    out = np.full(n, np.nan, dtype=F)
    if n == 0:
        return out
    out[0] = h[0] - l[0]
    for i in range(1, n):
        d1 = abs(l[i] - c[i - 1])
        d2 = h[i] - l[i]
        d3 = abs(h[i] - c[i - 1])
        tr = d1 if d1 > d2 else d2
        if d3 > tr:
            tr = d3
        out[i] = out[i - 1] + (tr - out[i - 1]) / period
    return out


# ------------------------------------------------------------------- indicators
@njit(cache=True, nogil=True)
def adx(h: np.ndarray, l: np.ndarray, c: np.ndarray, period: int) -> tuple:
    """SqADX, including its ``np.round(..., 8)`` accumulators."""
    n = c.shape[0]
    adx_out = np.zeros(n, dtype=F)
    pdi = np.zeros(n, dtype=F)
    ndi = np.zeros(n, dtype=F)
    sum_tr = np.zeros(n, dtype=F)
    sum_p = np.zeros(n, dtype=F)
    sum_m = np.zeros(n, dtype=F)
    if n == 0:
        return adx_out, pdi, ndi
    period = max(1, period)
    sum_tr[0] = h[0] - l[0]
    for i in range(1, n):
        d_hh = np.round(h[i] - h[i - 1], 8)
        d_ll = np.round(l[i - 1] - l[i], 8)
        d_hc = np.round(h[i] - c[i - 1], 8)
        d_lc = np.round(l[i] - c[i - 1], 8)
        tr = abs(d_lc)
        m = h[i] - l[i]
        if m > tr:
            tr = m
        if abs(d_hc) > tr:
            tr = abs(d_hc)
        dm_p = d_hh if (d_hh > d_ll and d_hh > 0.0) else 0.0
        dm_m = d_ll if (d_ll > d_hh and d_ll > 0.0) else 0.0
        if i < period:
            sum_tr[i] = np.round(sum_tr[i - 1] + tr, 8)
            sum_p[i] = sum_p[i - 1] + dm_p
            sum_m[i] = sum_m[i - 1] + dm_m
        else:
            sum_tr[i] = np.round(sum_tr[i - 1] - sum_tr[i - 1] / period + tr, 8)
            sum_p[i] = sum_p[i - 1] - sum_p[i - 1] / period + dm_p
            sum_m[i] = sum_m[i - 1] - sum_m[i - 1] / period + dm_m
        pdi[i] = 100.0 * (0.0 if sum_tr[i] == 0 else sum_p[i] / sum_tr[i])
        ndi[i] = 100.0 * (0.0 if sum_tr[i] == 0 else sum_m[i] / sum_tr[i])
        diff = abs(pdi[i] - ndi[i])
        denom = np.round(pdi[i] + ndi[i], 8)
        adx_out[i] = 50.0 if denom == 0 else (
            (period - 1) * adx_out[i - 1] + 100.0 * diff / denom) / period
    return adx_out, pdi, ndi


@njit(cache=True, nogil=True)
def stochastic(h: np.ndarray, l: np.ndarray, c: np.ndarray, k: int, d: int,
               slowing: int, ma_method: int, use_close: bool) -> tuple:
    """SqStochastic: %K from the raw loop, then the chosen MA method twice."""
    n = c.shape[0]
    raw = np.zeros(n, dtype=F)
    high_src = c if use_close else h
    low_src = c if use_close else l
    for i in range(n):
        if i < k + 1:
            hi = 50.0
            lo = 50.0
        else:
            hi = high_src[i - k + 1]
            lo = low_src[i - k + 1]
            for a in range(i - k + 2, i + 1):
                if high_src[a] > hi:
                    hi = high_src[a]
                if low_src[a] < lo:
                    lo = low_src[a]
        nom = c[i] - lo
        den = hi - lo
        if abs(den) < 1e-8:
            raw[i] = 50.0 if i == 0 else raw[i - 1]
        else:
            val = 100.0 * nom / den
            raw[i] = 100.0 if val > 100.0 else (0.0 if val < 0.0 else val)
    main = np.zeros(n, dtype=F)
    signal = np.zeros(n, dtype=F)
    for i in range(n):
        main[i] = _ma_at(raw, i, slowing, ma_method, 50.0 if i == 0 else main[i - 1])
        signal[i] = _ma_at(main, i, d, ma_method, 50.0 if i == 0 else signal[i - 1])
    return main, signal


@njit(cache=True, nogil=True)
def _ma_at(values: np.ndarray, i: int, period: int, method: int, prev: float) -> float:
    if method == 1:
        return prev + 2.0 / (period + 1.0) * (values[i] - prev)
    if method == 2:
        return (prev * (period - 1) + values[i]) / period
    if period <= 0 or i < period - 1:
        if method == 3:
            return 0.0
        return 0.0
    if method == 3:
        wsum = 0.0
        total = 0.0
        for k in range(period):
            w = k + 1.0
            total += values[i - period + 1 + k] * w
            wsum += w
        return total / wsum
    total = 0.0
    for k in range(period):
        total += values[i - period + 1 + k]
    return total / period


@njit(cache=True, nogil=True)
def vwap(typical: np.ndarray, vol: np.ndarray, period: int) -> np.ndarray:
    n = typical.shape[0]
    out = np.full(n, np.nan, dtype=F)
    if period <= 0:
        return out
    for i in range(period - 1, n):
        total = 0.0
        pv = 0.0
        for a in range(i - period + 1, i + 1):
            total += vol[a]
            pv += typical[a] * vol[a]
        out[i] = 0.0 if total == 0 else pv / total
    return out


@njit(cache=True, nogil=True)
def reflex(close: np.ndarray, period: int) -> np.ndarray:
    """SqReflex (Ehlers): the moving-average slope sums stay as in the port."""
    n = close.shape[0]
    out = np.zeros(n, dtype=F)
    period = max(2, period)
    a1 = np.exp(-1.414 * np.pi / (period * 0.5))
    b1 = 2.0 * a1 * np.cos(np.cos((1.414 * 180) / (period * 0.5)) * np.pi / 180.0)
    c2 = b1
    c3 = -a1 * a1
    c1 = 1.0 - c2 - c3
    ssm = np.zeros(n, dtype=F)
    acc = np.zeros(n, dtype=F)
    ms = np.zeros(n, dtype=F)
    for i in range(n):
        if i > 1:
            ssm[i] = (c1 * (close[i] + close[i - 1]) / 2.0 + c2 * ssm[i - 1]
                      + c3 * ssm[i - 2])
        else:
            ssm[i] = close[i]
        if i > period:
            acc[i] = acc[i - 1] + ssm[i] - ssm[i - period]
        else:
            acc[i] = ssm[i]
            for k in range(1, period):
                if i - k >= 0:
                    acc[i] += ssm[i - k]
        slope = (ssm[i - period] - ssm[i]) / period if i >= period else 0.0
        total = 0.0
        if i > period:
            for a in range(1, period + 1):
                total += ssm[i] + a * slope - ssm[i - a]
        total /= period
        ms[i] = 0.04 * total * total + 0.96 * ms[i - 1] if i > 0 else 0.0
        out[i] = total / np.sqrt(ms[i]) if ms[i] != 0 else 0.0
    return out


@njit(cache=True, nogil=True)
def stc(close: np.ndarray, schaff: int, fast: int, slow: int) -> np.ndarray:
    """SqSchaffTrendCycle: two rolling-normalisation stages over MACD."""
    n = close.shape[0]
    ema_fast = ema_seed(close, max(1, fast))
    ema_slow = ema_seed(close, max(1, slow))
    macd = np.empty(n, dtype=F)
    for i in range(n):
        macd[i] = ema_fast[i] - ema_slow[i]
    k1 = np.zeros(n, dtype=F)
    d1 = np.zeros(n, dtype=F)
    k2 = np.zeros(n, dtype=F)
    val = np.zeros(n, dtype=F)
    for i in range(n):
        start = i - schaff + 1
        if start < 0:
            start = 0
        lo = macd[start]
        hi = macd[start]
        for a in range(start + 1, i + 1):
            if macd[a] < lo:
                lo = macd[a]
            if macd[a] > hi:
                hi = macd[a]
        span = hi - lo
        if span > 0:
            k1[i] = 100.0 * ((macd[i] - lo) / span)
        else:
            k1[i] = k1[i - 1] if i > 0 else 0.0
        d1[i] = d1[i - 1] + 0.5 * (k1[i] - d1[i - 1]) if i > 0 else k1[i]
        lo2 = d1[start]
        hi2 = d1[start]
        for a in range(start + 1, i + 1):
            if d1[a] < lo2:
                lo2 = d1[a]
            if d1[a] > hi2:
                hi2 = d1[a]
        span2 = hi2 - lo2
        if span2 > 0:
            k2[i] = 100.0 * ((d1[i] - lo2) / span2)
        else:
            k2[i] = k2[i - 1] if i > 0 else 0.0
        val[i] = val[i - 1] + 0.5 * (k2[i] - val[i - 1]) if i > 0 else k2[i]
    return val


@njit(cache=True, nogil=True)
def laguerre(close: np.ndarray, gamma: float) -> np.ndarray:
    n = close.shape[0]
    out = np.zeros(n, dtype=F)
    if n == 0:
        return out
    l0 = l1 = l2 = l3 = close[0]
    for i in range(n):
        l0a, l1a, l2a, l3a = l0, l1, l2, l3
        l0 = (1 - gamma) * close[i] + gamma * l0a
        l1 = -gamma * l0 + l0a + gamma * l1a
        l2 = -gamma * l1 + l1a + gamma * l2a
        l3 = -gamma * l2 + l2a + gamma * l3a
        cu = max(l0 - l1, 0.0) + max(l1 - l2, 0.0) + max(l2 - l3, 0.0)
        cd = max(l1 - l0, 0.0) + max(l2 - l1, 0.0) + max(l3 - l2, 0.0)
        if cu + cd != 0:
            out[i] = cu / (cu + cd)
    return out


@njit(cache=True, nogil=True)
def psar(h: np.ndarray, l: np.ndarray, step: float, maximum: float) -> np.ndarray:
    """SqParabolicSAR, including the reversed-reversal bar clamp."""
    n = h.shape[0]
    sar = np.full(n, np.nan, dtype=F)
    if n < 3:
        return sar
    af = np.zeros(n, dtype=F)
    ep = np.zeros(n, dtype=F)
    sar[0] = h[0]
    sar[1] = h[0] if h[0] > h[1] else h[1]
    af[0] = step
    af[1] = step
    ep[0] = l[1]
    ep[1] = l[1]
    long_trend = False
    last_rev = 0
    for i in range(1, n - 1):
        if long_trend and sar[i] > l[i]:
            long_trend = False
            best = h[last_rev]
            for a in range(last_rev + 1, i + 1):
                if h[a] > best:
                    best = h[a]
            sar[i] = best
            ep[i] = l[i]
            last_rev = i
            af[i] = step
        elif (not long_trend) and sar[i] < h[i]:
            long_trend = True
            best = l[last_rev]
            for a in range(last_rev + 1, i + 1):
                if l[a] < best:
                    best = l[a]
            sar[i] = best
            ep[i] = h[i]
            last_rev = i
            af[i] = step
        if long_trend:
            if h[i] > ep[i - 1] and i != last_rev:
                ep[i] = h[i]
                af[i] = min(maximum, af[i - 1] + step)
            elif i != last_rev:
                af[i] = af[i - 1]
                ep[i] = ep[i - 1]
            sar[i + 1] = sar[i] + af[i] * (ep[i] - sar[i])
            if sar[i + 1] > l[i] or sar[i + 1] > l[i - 1]:
                sar[i + 1] = min(l[i], l[i - 1])
        else:
            if l[i] < ep[i - 1] and i != last_rev:
                ep[i] = l[i]
                af[i] = min(maximum, af[i - 1] + step)
            elif i != last_rev:
                af[i] = af[i - 1]
                ep[i] = ep[i - 1]
            sar[i + 1] = sar[i] + af[i] * (ep[i] - sar[i])
            if sar[i + 1] < h[i] or sar[i + 1] < h[i - 1]:
                sar[i + 1] = max(h[i], h[i - 1])
    return sar


@njit(cache=True, nogil=True)
def supertrend(h: np.ndarray, l: np.ndarray, c: np.ndarray, atr: np.ndarray,
               atr_period: int, mult: float) -> np.ndarray:
    n = c.shape[0]
    raw = np.zeros(n, dtype=F)
    period = max(1, atr_period)
    for i in range(period, n):
        mid = (h[i] + l[i]) / 2.0
        upper = mid + mult * atr[i]
        lower = mid - mult * atr[i]
        prev = raw[i - 1]
        if c[i] > prev and c[i - 1] <= prev:
            raw[i] = lower
        elif c[i] < prev and c[i - 1] >= prev:
            raw[i] = upper
        elif prev < lower:
            raw[i] = lower
        elif prev > upper:
            raw[i] = upper
        else:
            raw[i] = prev
    for i in range(0, period if period < n else n):
        raw[i] = np.nan
    return raw


@njit(cache=True, nogil=True)
def rsi_wilder(close: np.ndarray, period: int) -> np.ndarray:
    n = close.shape[0]
    out = np.zeros(n, dtype=F)
    period = max(1, period)
    if n <= period:
        return out
    avg_gain = 0.0
    avg_loss = 0.0
    for i in range(1, period + 1):
        delta = close[i] - close[i - 1]
        if delta > 0:
            avg_gain += delta
        else:
            avg_loss += -delta
    avg_gain /= period
    avg_loss /= period
    for i in range(period, n):
        if i > period:
            delta = close[i] - close[i - 1]
            gain = delta if delta > 0 else 0.0
            loss = -delta if delta < 0 else 0.0
            avg_gain = (avg_gain * (period - 1) + gain) / period
            avg_loss = (avg_loss * (period - 1) + loss) / period
        if avg_loss == 0:
            out[i] = 100.0
        else:
            out[i] = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    return out


@njit(cache=True, nogil=True)
def qqe(close: np.ndarray, rsi_period: int, sf: int, wf: float) -> tuple:
    n = close.shape[0]
    wilders = max(1, rsi_period * 2 - 1)
    rsi = rsi_wilder(close, rsi_period)
    rsi_ma = ema_seed(rsi, max(1, sf))
    atr_rsi = np.empty(n, dtype=F)
    atr_rsi[0] = 0.0
    for i in range(1, n):
        atr_rsi[i] = abs(rsi_ma[i] - rsi_ma[i - 1])
    ma_atr = ema_seed(atr_rsi, wilders)
    ma_atr_wp = ema_seed(ma_atr, wilders)
    tr = 0.0
    rsi_prev = rsi_ma[0]
    level = np.zeros(n, dtype=F)
    for i in range(n):
        dar = ma_atr_wp[i] * wf
        dv = tr
        if rsi_ma[i] < tr:
            tr = rsi_ma[i] + dar
            if rsi_prev < dv and tr > dv:
                tr = dv
        elif rsi_ma[i] > tr:
            tr = rsi_ma[i] - dar
            if rsi_prev > dv and tr < dv:
                tr = dv
        level[i] = tr
        rsi_prev = rsi_ma[i]
    return rsi_ma, level, rsi


@njit(cache=True, nogil=True)
def wave_trend(h: np.ndarray, l: np.ndarray, c: np.ndarray, channel: int,
               average: int) -> tuple:
    n = c.shape[0]
    wt1 = np.zeros(n, dtype=F)
    wt2 = np.zeros(n, dtype=F)
    esa = np.zeros(n, dtype=F)
    dev = np.zeros(n, dtype=F)
    ci = np.zeros(n, dtype=F)
    esa_m = 2.0 / (channel + 1.0)
    d_m = esa_m
    tci_m = 2.0 / (average + 1.0)
    wt2_m = 2.0 / 5.0
    if n == 0:
        return wt1, wt2
    esa[0] = (h[0] + l[0] + c[0]) / 3.0
    for i in range(1, n):
        ap = (h[i] + l[i] + c[i]) / 3.0
        esa[i] = esa_m * ap + (1.0 - esa_m) * esa[i - 1]
        dev[i] = d_m * abs(ap - esa[i]) + (1.0 - d_m) * dev[i - 1]
        if dev[i] != 0.0:
            ci[i] = (ap - esa[i]) / (0.015 * dev[i])
            wt1[i] = tci_m * ci[i] + (1.0 - tci_m) * wt1[i - 1]
            wt2[i] = wt2_m * wt1[i] + (1.0 - wt2_m) * wt2[i - 1]
        else:
            ci[i] = 0.0
            wt1[i] = wt1[i - 1]
            wt2[i] = wt2[i - 1]
    return wt1, wt2


@njit(cache=True, nogil=True)
def heiken_ashi(o: np.ndarray, h: np.ndarray, l: np.ndarray,
                c: np.ndarray) -> tuple:
    n = c.shape[0]
    ha_o = np.full(n, np.nan, dtype=F)
    ha_h = np.full(n, np.nan, dtype=F)
    ha_l = np.full(n, np.nan, dtype=F)
    ha_c = np.full(n, np.nan, dtype=F)
    if n == 0:
        return ha_o, ha_h, ha_l, ha_c
    ha_o[0] = o[0]
    ha_h[0] = h[0]
    ha_l[0] = l[0]
    ha_c[0] = c[0]
    for i in range(1, n):
        ha_o[i] = (ha_o[i - 1] + ha_c[i - 1]) / 2.0
        ha_c[i] = (o[i] + h[i] + l[i] + c[i]) / 4.0
        top = ha_o[i] if ha_o[i] > ha_c[i] else ha_c[i]
        bot = ha_o[i] if ha_o[i] < ha_c[i] else ha_c[i]
        ha_h[i] = h[i] if h[i] > top else top
        ha_l[i] = l[i] if l[i] < bot else bot
    return ha_o, ha_h, ha_l, ha_c


@njit(cache=True, nogil=True)
def fractal(h: np.ndarray, l: np.ndarray, bars: int) -> tuple:
    n = h.shape[0]
    up = np.zeros(n, dtype=F)
    down = np.zeros(n, dtype=F)
    used = max(3, bars)
    side = (used - 1) // 2
    for i in range(used, n):
        middle = i - side - 1
        cur_h = h[middle]
        cur_l = l[middle]
        found_h = True
        found_l = True
        for a in range(i - used, i):
            if a == middle:
                continue
            if h[a] >= cur_h:
                found_h = False
            if l[a] <= cur_l:
                found_l = False
        up[i] = cur_h if found_h else 0.0
        down[i] = cur_l if found_l else 0.0
    return up, down


@njit(cache=True, nogil=True)
def hull(price: np.ndarray, full_period: int, half: int, sqrt_period: int) -> np.ndarray:
    """Hull MA from SqHullMovingAverage: 2*WMA(n/2) - WMA(n), then WMA(sqrt n)."""
    n = price.shape[0]
    diff = np.zeros(n, dtype=F)
    w1 = 0.0
    w2 = 0.0
    for i in range(full_period + 1):
        if i >= n:
            break
        if i >= half - 1:
            total = 0.0
            wsum = 0.0
            for k in range(half):
                w = k + 1.0
                total += price[i - k] * w
                wsum += w
            w1 = total / wsum
        if i >= full_period - 1:
            total = 0.0
            wsum = 0.0
            for k in range(full_period):
                w = k + 1.0
                total += price[i - k] * w
                wsum += w
            w2 = total / wsum
        diff[i] = 2.0 * w1 - w2
    # then WMA(sqrt_period) of diff, over the remaining bars
    out = np.full(n, np.nan, dtype=F)
    for i in range(full_period + 1, n):
        if i >= half - 1:
            total = 0.0
            wsum = 0.0
            for k in range(half):
                w = k + 1.0
                total += price[i - k] * w
                wsum += w
            w1 = total / wsum
        if i >= full_period - 1:
            total = 0.0
            wsum = 0.0
            for k in range(full_period):
                w = k + 1.0
                total += price[i - k] * w
                wsum += w
            w2 = total / wsum
        diff[i] = 2.0 * w1 - w2
        if i >= sqrt_period - 1:
            total = 0.0
            wsum = 0.0
            for k in range(sqrt_period):
                w = k + 1.0
                total += diff[i - k] * w
                wsum += w
            out[i] = total / wsum
    for i in range(full_period + 1, min(n, full_period + sqrt_period)):
        v = diff[i]
        out[i] = v if i >= sqrt_period - 1 else np.nan
    return out


@njit(cache=True, nogil=True)
def wpr(h: np.ndarray, l: np.ndarray, c: np.ndarray, period: int) -> np.ndarray:
    n = c.shape[0]
    out = np.zeros(n, dtype=F)
    if period <= 0:
        return out
    for i in range(n):
        hi = h[i]
        lo = l[i]
        a = i - 1
        while a > i - period and a >= 0:
            if h[a] > hi:
                hi = h[a]
            if l[a] < lo:
                lo = l[a]
            a -= 1
        if hi != lo:
            out[i] = -(hi - c[i]) * 100.0 / (hi - lo)
        elif i > 0:
            out[i] = out[i - 1]
    return out


@njit(cache=True, nogil=True)
def kama(close: np.ndarray, period: int, fast: int, slow: int) -> np.ndarray:
    """SqKAMA: ER over ``period``, then the AMA recursion."""
    n = close.shape[0]
    out = np.full(n, np.nan, dtype=F)
    period = max(1, period)
    if n <= period:
        return out
    fast_sc = 2.0 / (fast + 1.0)
    slow_sc = 2.0 / (slow + 1.0)
    out[period - 1] = close[period - 1]
    for i in range(period, n):
        signal = abs(close[i] - close[i - period])
        noise = 0.0
        for d in range(period):
            noise += abs(close[i - d] - close[i - d - 1])
        er = signal / noise if noise != 0.0 else 0.0
        ssc = er * (fast_sc - slow_sc) + slow_sc
        prev = out[i - 1]
        out[i] = ssc * ssc * (close[i] - prev) + prev
    return out


@njit(cache=True, nogil=True)
def ichimoku(h: np.ndarray, l: np.ndarray, c: np.ndarray, tenkan: int,
             kijun: int, senkou: int) -> tuple:
    """SqIchimoku, causal: Senkou values are not shifted forward."""
    n = c.shape[0]
    tk = np.full(n, np.nan, dtype=F)
    kj = np.full(n, np.nan, dtype=F)
    span_a = np.full(n, np.nan, dtype=F)
    span_b = np.full(n, np.nan, dtype=F)
    tick = np.full(n, np.nan, dtype=F)
    for i in range(n):
        hi = h[i]
        lo = l[i]
        a = i - 1
        while a > i - tenkan and a >= 0:
            if h[a] > hi:
                hi = h[a]
            if l[a] < lo:
                lo = l[a]
            a -= 1
        tk[i] = (hi + lo) / 2.0
        hi = h[i]
        lo = l[i]
        a = i - 1
        while a > i - kijun and a >= 0:
            if h[a] > hi:
                hi = h[a]
            if l[a] < lo:
                lo = l[a]
            a -= 1
        kj[i] = (hi + lo) / 2.0
        hi = h[i]
        lo = l[i]
        a = i - 1
        while a > i - senkou and a >= 0:
            if h[a] > hi:
                hi = h[a]
            if l[a] < lo:
                lo = l[a]
            a -= 1
        span_b[i] = (hi + lo) / 2.0
        span_a[i] = (tk[i] + kj[i]) / 2.0
        # Chikou: MQL5 plots close[i] Kijun bars back; causal here.
        if i >= kijun:
            tick[i] = c[i - kijun]
    for i in range(min(n, tenkan - 1)):
        tk[i] = np.nan
    for i in range(min(n, kijun - 1)):
        kj[i] = np.nan
        span_a[i] = np.nan
    for i in range(min(n, senkou - 1)):
        span_b[i] = np.nan
    return tk, kj, span_a, span_b, tick


# ------------------------------------------------------- volume profile blocks
@njit(cache=True, nogil=True)
def profile_block(h, l, o, c, vol, clock, bars, rows, bin_mode, ticks_per_bin,
                  tick, va_pct, hvn_count, hvn_thr, lvn_thr, enable_lvn,
                  start_time, end_time, ib_seconds):
    """One session of SqVolumeProfile, laid out in sqx.indicators._PROFILE_KEYS.

    out[29]/out[30] carry the session high/low, out[31] the validity flag.
    """
    out = np.zeros(32)
    nb = bars.shape[0]
    if nb == 0:
        return out
    hi = -np.inf
    lo = np.inf
    for k in range(nb):
        i = bars[k]
        if h[i] > hi:
            hi = h[i]
        if l[i] < lo:
            lo = l[i]
    out[29] = hi
    out[30] = lo
    if (not np.isfinite(hi)) or (not np.isfinite(lo)) or hi <= lo:
        return out

    span = hi - lo
    if bin_mode == 2:
        bin_size = max(ticks_per_bin, 1) * tick
        num_bins = int(np.ceil(span / bin_size))
        num_bins = max(1, min(1000, num_bins))
    else:
        num_bins = max(10, min(500, rows))
        bin_size = span / num_bins

    vol_bins = np.zeros(num_bins)
    bull_bins = np.zeros(num_bins)
    bear_bins = np.zeros(num_bins)
    total = 0.0
    bull_total = 0.0
    bear_total = 0.0

    for k in range(nb):
        i = bars[k]
        bar_vol = vol[i]
        if bar_vol <= 0:
            bar_vol = 0.0
        hi_bin = int((h[i] - lo) / bin_size)
        lo_bin = int((l[i] - lo) / bin_size)
        hi_bin = max(0, min(num_bins - 1, hi_bin))
        lo_bin = max(0, min(num_bins - 1, lo_bin))
        per_bin = bar_vol / (hi_bin - lo_bin + 1)
        is_bull = c[i] >= o[i]
        for j in range(lo_bin, hi_bin + 1):
            vol_bins[j] += per_bin
            if is_bull:
                bull_bins[j] += per_bin
            else:
                bear_bins[j] += per_bin
        total += bar_vol
        if is_bull:
            bull_total += bar_vol
        else:
            bear_total += bar_vol

    if total <= 0:
        return out

    poc_idx = 0
    for j in range(1, num_bins):
        if vol_bins[j] > vol_bins[poc_idx]:
            poc_idx = j
    poc = lo + (poc_idx + 0.5) * bin_size

    target = total * va_pct / 100.0
    acc = vol_bins[poc_idx]
    upper = poc_idx
    lower = poc_idx
    while acc < target:
        can_up = upper + 1 < num_bins
        can_down = lower - 1 >= 0
        if (not can_up) and (not can_down):
            break
        above = vol_bins[upper + 1] if can_up else -1.0
        below = vol_bins[lower - 1] if can_down else -1.0
        if above >= below:
            upper += 1
            acc += vol_bins[upper]
        else:
            lower -= 1
            acc += vol_bins[lower]
    vah = lo + (upper + 1) * bin_size
    val = lo + lower * bin_size

    hvn = np.zeros(5)
    lvn = np.zeros(5)
    max_vol = 0.0
    for j in range(num_bins):
        if vol_bins[j] > max_vol:
            max_vol = vol_bins[j]
    if max_vol > 0:
        threshold = max_vol * hvn_thr / 100.0
        max_nodes = min(hvn_count, 5)
        cv = np.empty(num_bins)
        ci = np.empty(num_bins, dtype=np.int64)
        m = 0
        for j in range(num_bins):
            if j == poc_idx or vol_bins[j] < threshold:
                continue
            left = vol_bins[j - 1] if j > 0 else -1.0
            right = vol_bins[j + 1] if j < num_bins - 1 else -1.0
            if vol_bins[j] > left and vol_bins[j] > right:
                cv[m] = vol_bins[j]
                ci[m] = j
                m += 1
        for a in range(1, m):
            v = cv[a]
            ix = ci[a]
            b = a - 1
            while b >= 0 and (cv[b] < v or (cv[b] == v and ci[b] < ix)):
                cv[b + 1] = cv[b]
                ci[b + 1] = ci[b]
                b -= 1
            cv[b + 1] = v
            ci[b + 1] = ix
        accepted = np.empty(5, dtype=np.int64)
        na = 0
        for k in range(m):
            if na >= max_nodes:
                break
            idx = ci[k]
            ok = True
            for p in range(na):
                prev_idx = accepted[p]
                r0 = min(idx, prev_idx) + 1
                r1 = max(idx, prev_idx)
                if r1 > r0:
                    between = vol_bins[r0]
                    for j in range(r0 + 1, r1):
                        if vol_bins[j] < between:
                            between = vol_bins[j]
                else:
                    between = np.inf
                smaller = min(cv[k], vol_bins[prev_idx])
                if between >= smaller * 0.5:
                    ok = False
                    break
            if ok:
                accepted[na] = idx
                na += 1
        for k in range(na):
            hvn[k] = lo + (accepted[k] + 0.5) * bin_size

        if enable_lvn:
            lthreshold = max_vol * lvn_thr / 100.0
            m = 0
            for j in range(1, num_bins - 1):
                if vol_bins[j] > lthreshold:
                    continue
                if vol_bins[j] < vol_bins[j - 1] and vol_bins[j] < vol_bins[j + 1]:
                    cv[m] = vol_bins[j]
                    ci[m] = j
                    m += 1
            for a in range(1, m):
                v = cv[a]
                ix = ci[a]
                b = a - 1
                while b >= 0 and (cv[b] > v or (cv[b] == v and ci[b] > ix)):
                    cv[b + 1] = cv[b]
                    ci[b + 1] = ci[b]
                    b -= 1
                cv[b + 1] = v
                ci[b + 1] = ix
            for k in range(min(m, max_nodes)):
                lvn[k] = lo + (ci[k] + 0.5) * bin_size

    bull_idx = 0
    for j in range(1, num_bins):
        if bull_bins[j] > bull_bins[bull_idx]:
            bull_idx = j
    bear_idx = 0
    for j in range(1, num_bins):
        if bear_bins[j] > bear_bins[bear_idx]:
            bear_idx = j
    bull_poc = lo + (bull_idx + 0.5) * bin_size if bull_bins[bull_idx] > 0 else 0.0
    bear_poc = lo + (bear_idx + 0.5) * bin_size if bear_bins[bear_idx] > 0 else 0.0

    ib_hi = 0.0
    ib_lo = 0.0
    ib_any = False
    for k in range(nb):
        i = bars[k]
        if start_time <= clock[i] < start_time + ib_seconds:
            if (not ib_any) or h[i] > ib_hi:
                ib_hi = h[i]
            if (not ib_any) or l[i] < ib_lo:
                ib_lo = l[i]
            ib_any = True

    out[0] = poc
    out[1] = vah
    out[2] = val
    out[3] = ib_hi if ib_hi > ib_lo else 0.0
    out[4] = ib_lo if ib_hi > ib_lo else 0.0
    out[5] = hvn[0]
    out[6] = hvn[1]
    out[7] = hvn[2]
    out[8] = hvn[3]
    out[9] = hvn[4]
    out[10] = lvn[0]
    out[11] = lvn[1]
    out[12] = lvn[2]
    out[13] = lvn[3]
    out[14] = lvn[4]
    out[15] = poc
    out[16] = vah
    out[17] = val
    out[18] = bull_poc
    out[19] = bear_poc
    out[20] = total
    out[21] = bull_total
    out[22] = bear_total
    out[23] = bull_total - bear_total
    out[26] = span
    out[27] = (hi - poc) / span * 100.0 if span > 0 else 0.0
    out[28] = (poc - lo) / span * 100.0 if span > 0 else 0.0
    out[31] = 1.0
    return out


@njit(cache=True, nogil=True)
def _popcount(x):
    n = 0
    v = x
    while v:
        n += v & 1
        v >>= 1
    return n


@njit(cache=True, nogil=True)
def _tpo_shape(counts, low_bin, high_bin, poc_idx):
    if low_bin < 0 or high_bin <= low_bin:
        return 5
    active = high_bin - low_bin + 1
    if active < 3:
        return 5
    rel = (poc_idx - low_bin) / (active - 1)
    third_low = low_bin + active // 4
    third_high = high_bin - active // 4
    in_valley = False
    v_start = -1
    v_end = -1
    for b in range(third_low, third_high + 1):
        if counts[b] <= 1:
            if not in_valley:
                v_start = b
                in_valley = True
            v_end = b
        else:
            if in_valley and v_end - v_start + 1 >= 2:
                below = 0
                for j in range(low_bin, v_start):
                    below += counts[j]
                above = 0
                for j in range(v_end + 1, high_bin + 1):
                    above += counts[j]
                if below >= 3 and above >= 3:
                    return 4
            in_valley = False
    if in_valley and v_end - v_start + 1 >= 2:
        below = 0
        for j in range(low_bin, v_start):
            below += counts[j]
        above = 0
        for j in range(v_end + 1, high_bin + 1):
            above += counts[j]
        if below >= 3 and above >= 3:
            return 4
    third = active // 3
    if rel > 0.66 and third > 0:
        bottom = 0
        for j in range(low_bin, low_bin + third):
            bottom += counts[j]
        top = 0
        for j in range(high_bin - third + 1, high_bin + 1):
            top += counts[j]
        if top / third > bottom / third * 1.5:
            return 1
    if rel < 0.33 and third > 0:
        bottom = 0
        for j in range(low_bin, low_bin + third):
            bottom += counts[j]
        top = 0
        for j in range(high_bin - third + 1, high_bin + 1):
            top += counts[j]
        if bottom / third > top / third * 1.5:
            return 2
    if 0.33 <= rel <= 0.66:
        mid = low_bin + active // 2
        bottom = 0
        for j in range(low_bin, mid):
            bottom += counts[j]
        top = 0
        for j in range(mid, high_bin + 1):
            top += counts[j]
        ratio = min(bottom, top) / max(1, max(bottom, top))
        if ratio > 0.6:
            return 3
    return 5


@njit(cache=True, nogil=True)
def tpo_block(h, l, clock, bars, rows, bin_mode, ticks_per_bin, tick, va_pct,
              bracket_secs, start_time, end_time, ib_seconds):
    """One session of SqTPOProfile, in sqx.indicators._TPO_KEYS order."""
    out = np.zeros(16)
    nb = bars.shape[0]
    if nb < 2:
        return out
    hi = -np.inf
    lo = np.inf
    for k in range(nb):
        i = bars[k]
        if h[i] > hi:
            hi = h[i]
        if l[i] < lo:
            lo = l[i]
    if not (hi > lo):
        return out

    span = hi - lo
    if bin_mode == 2:
        bin_size = max(ticks_per_bin, 1) * tick
        num_bins = max(1, min(1000, int(np.ceil(span / bin_size))))
    else:
        num_bins = max(10, min(500, rows))
        bin_size = span / num_bins

    step = max(bracket_secs, 1)
    masks = np.zeros(num_bins, dtype=np.int64)
    for k in range(nb):
        i = bars[k]
        bar_time = clock[i]
        bar_end = clock[bars[k + 1]] if k + 1 < nb else end_time
        bar_end = min(bar_end, end_time)
        first = max(0, min(61, int((bar_time - start_time) // step)))
        last = max(0, min(61, int((max(bar_end - 1, bar_time) - start_time) // step)))
        bits = 0
        for bk in range(first, last + 1):
            bits |= 1 << bk
        lo_bin = max(0, min(num_bins - 1, int((l[i] - lo) / bin_size)))
        hi_bin = max(0, min(num_bins - 1, int((h[i] - lo) / bin_size)))
        if hi_bin < lo_bin:
            lo_bin, hi_bin = hi_bin, lo_bin
        for b in range(lo_bin, hi_bin + 1):
            masks[b] |= bits

    counts = np.zeros(num_bins, dtype=np.int64)
    total = 0
    for j in range(num_bins):
        c = _popcount(masks[j])
        counts[j] = c
        total += c
    low_bin = -1
    high_bin = -1
    for j in range(num_bins):
        if counts[j] > 0:
            if low_bin < 0:
                low_bin = j
            high_bin = j
    if total <= 0 or low_bin < 0:
        return out
    single = 0
    for j in range(low_bin, high_bin + 1):
        if counts[j] == 1:
            single += 1
    poc_idx = 0
    for j in range(1, num_bins):
        if counts[j] > counts[poc_idx]:
            poc_idx = j
    poc = lo + (poc_idx + 0.5) * bin_size

    target = total * va_pct / 100.0
    acc = float(counts[poc_idx])
    upper = poc_idx
    lower = poc_idx
    while acc < target:
        can_up = upper + 1 < num_bins
        can_down = lower - 1 >= 0
        if (not can_up) and (not can_down):
            break
        above = counts[upper + 1] if can_up else -1
        below = counts[lower - 1] if can_down else -1
        if above >= below:
            upper += 1
            acc += counts[upper]
        else:
            lower -= 1
            acc += counts[lower]

    shape = _tpo_shape(counts, low_bin, high_bin, poc_idx)
    ledge_up = 0.0
    ledge_down = 0.0
    if high_bin > low_bin:
        active_bins = high_bin - low_bin + 1
        mid_bin = low_bin + active_bins // 2
        up_len = 0
        down_len = 0
        up_bin = -1
        down_bin = -1
        run_start = low_bin
        for j in range(low_bin + 1, high_bin + 1):
            if counts[j] == counts[run_start] and counts[j] > 0:
                run_len = j - run_start + 1
                if j >= mid_bin and run_len > up_len and run_len >= 3:
                    up_len = run_len
                    up_bin = j
                if run_start <= mid_bin and run_len > down_len and run_len >= 3:
                    down_len = run_len
                    down_bin = run_start
            else:
                run_start = j
        if up_bin >= 0:
            ledge_up = lo + (up_bin + 0.5) * bin_size
        if down_bin >= 0:
            ledge_down = lo + (down_bin + 0.5) * bin_size

    buy = 0
    for j in range(low_bin, high_bin + 1):
        if counts[j] == 1:
            buy += 1
        else:
            break
    sell = 0
    for j in range(high_bin, low_bin - 1, -1):
        if counts[j] == 1:
            sell += 1
        else:
            break

    ibh = 0.0
    ibl = 0.0
    ib_hi = 0.0
    ib_lo = 0.0
    ib_count = 0
    for k in range(nb):
        i = bars[k]
        if start_time <= clock[i] < start_time + ib_seconds:
            if ib_count == 0 or h[i] > ib_hi:
                ib_hi = h[i]
            if ib_count == 0 or l[i] < ib_lo:
                ib_lo = l[i]
            ib_count += 1
    if ib_count > 1:
        if ib_hi > ib_lo:
            ibh = ib_hi
            ibl = ib_lo

    out[0] = poc
    out[1] = lo + (upper + 1) * bin_size
    out[2] = lo + lower * bin_size
    out[3] = 1.0 if counts[high_bin] >= 2 else 0.0
    out[4] = 1.0 if counts[low_bin] >= 2 else 0.0
    out[5] = 1.0 if counts[high_bin] == 1 else 0.0
    out[6] = 1.0 if counts[low_bin] == 1 else 0.0
    out[7] = float(single)
    out[8] = float(buy)
    out[9] = float(sell)
    out[10] = float(shape)
    out[11] = ledge_up
    out[12] = ledge_down
    out[13] = ibh
    out[14] = ibl
    out[15] = 1.0
    return out


@njit(cache=True, nogil=True)
def sr_percent_rank(h, l, c, atr, length, mode):
    """Share of the last `length` bars whose range contains the current close."""
    n = c.shape[0]
    out = np.zeros(n)
    ln = max(1, length)
    for i in range(n):
        cn = c[i]
        hits = 0
        start = i - ln
        if start < 0:
            start = 0
        if mode == 1:
            for j in range(start, i):
                if cn > l[j] and cn < h[j]:
                    hits += 1
        else:
            av = np.round(atr[i], 6)
            for j in range(start, i):
                if cn > l[j] - av and cn < h[j] + av:
                    hits += 1
        out[i] = hits / ln * 100.0
    return out


# ------------------------------------------------------- session / trend ports
# These three used to run bar-by-bar in Python inside ``mt5_indicators`` and
# dominated a cold generation attempt (hundreds of ms each on 140k bars).
@njit(cache=True, nogil=True)
def anchored_vwap(high, low, close, volume, starts, ends, mult):
    """Session-anchored VWAP with volume-weighted standard-deviation bands."""
    n = close.shape[0]
    vwap = np.full(n, np.nan)
    upper = np.full(n, np.nan)
    lower = np.full(n, np.nan)
    for k in range(starts.shape[0]):
        s = starts[k]
        e = ends[k]
        cum_pv = 0.0
        cum_v = 0.0
        cum_pv2 = 0.0
        for i in range(s, e):
            tp = (high[i] + low[i] + close[i]) / 3.0
            v = volume[i] if volume[i] > 0 else 1.0
            cum_pv += tp * v
            cum_v += v
            cum_pv2 += tp * tp * v
            vw = cum_pv / cum_v
            variance = cum_pv2 / cum_v - vw * vw
            if variance < 0.0:
                variance = 0.0
            sd = np.sqrt(variance)
            vwap[i] = vw
            upper[i] = vw + mult * sd
            lower[i] = vw - mult * sd
    return vwap, upper, lower


@njit(cache=True, nogil=True)
def gann_hilo_line(high, low, close, ma_high, ma_low, period):
    """SqGannHiLo: trend flips on a close beyond the opposite shifted MA."""
    n = close.shape[0]
    line = np.full(n, np.nan)
    trend = np.zeros(n)
    for i in range(period, n):
        trend[i] = trend[i - 1]
        if close[i] > ma_high[i - 1]:
            trend[i] = 1.0
        if close[i] < ma_low[i - 1]:
            trend[i] = -1.0
        if trend[i] > 0:
            line[i] = ma_low[i]
        elif trend[i] < 0:
            line[i] = ma_high[i]
    return line


@njit(cache=True, nogil=True)
def session_ohlc(o, h, l, c, sid, days_ago, price_type):
    """OHLC of the session ``days_ago`` sessions back (0 = the live session)."""
    n = c.shape[0]
    out = np.full(n, np.nan)
    hs_o = np.empty(n)
    hs_h = np.empty(n)
    hs_l = np.empty(n)
    hs_c = np.empty(n)
    count = 0
    cur_id = -2
    cur_o = 0.0
    cur_h = 0.0
    cur_l = 0.0
    cur_c = 0.0
    back = days_ago
    for i in range(n):
        s = sid[i]
        if s < 0:
            continue
        if s != cur_id:
            if cur_id != -2:
                hs_o[count] = cur_o
                hs_h[count] = cur_h
                hs_l[count] = cur_l
                hs_c[count] = cur_c
                count += 1
            cur_o = o[i]
            cur_h = h[i]
            cur_l = l[i]
            cur_c = c[i]
            cur_id = s
        else:
            if h[i] > cur_h:
                cur_h = h[i]
            if l[i] < cur_l:
                cur_l = l[i]
            cur_c = c[i]
        if back == 0:
            ro, rh, rl, rc = cur_o, cur_h, cur_l, cur_c
        elif back - 1 < count:
            j = count - back
            ro, rh, rl, rc = hs_o[j], hs_h[j], hs_l[j], hs_c[j]
        else:
            continue
        if price_type == 1:
            out[i] = ro
        elif price_type == 2:
            out[i] = rh
        elif price_type == 3:
            out[i] = rl
        elif price_type == 4:
            out[i] = rc
        else:
            out[i] = ro
    return out
