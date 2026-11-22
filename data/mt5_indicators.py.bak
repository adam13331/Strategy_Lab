"""StrategyQuant MT5 custom indicators, ported bar-for-bar.

Each function mirrors the ``OnCalculate`` loop of the matching ``Sq*.mq5`` file
in ``custom_indicators/MetaTrader5/Indicators``.  Indicator ids are the MQL5
file names, and parameter order follows the ``input`` declarations, because the
EA exporter calls ``iCustom(_Symbol, _Period, "<id>", <params in order>)`` and
expects the same buffers.

Conventions
-----------
* arrays are aligned to the input frame, oldest bar first;
* warm-up bars the MQL5 buffer leaves empty are NaN here (the engine treats a
  comparison against NaN as False);
* ``Shift``-style inputs move values to later bars only, so a port can never
  look ahead.
"""

from __future__ import annotations

from typing import Any, Callable

import numpy as np
import pandas as pd

Array = np.ndarray


# --------------------------------------------------------------------- helpers
def _close(df: pd.DataFrame) -> Array:
    return df["close"].to_numpy(dtype=np.float64)


def _open(df: pd.DataFrame) -> Array:
    return df["open"].to_numpy(dtype=np.float64)


def _high(df: pd.DataFrame) -> Array:
    return df["high"].to_numpy(dtype=np.float64)


def _low(df: pd.DataFrame) -> Array:
    return df["low"].to_numpy(dtype=np.float64)


def _volume(df: pd.DataFrame) -> Array:
    if "volume" not in df.columns:
        return np.zeros(len(df), dtype=np.float64)
    return df["volume"].to_numpy(dtype=np.float64)


def _price(df: pd.DataFrame, mode: int | str = 1) -> Array:
    """ENUM_APPLIED_PRICE: 1 close, 2 open, 3 high, 4 low, 5 median, 6 typical, 7 weighted."""
    o, h, l, c = _open(df), _high(df), _low(df), _close(df)
    key = str(mode).lower()
    if key in ("open", "2"):
        return o
    if key in ("high", "3"):
        return h
    if key in ("low", "4"):
        return l
    if key in ("median", "5"):
        return (h + l) / 2.0
    if key in ("typical", "6"):
        return (h + l + c) / 3.0
    if key in ("weighted", "7"):
        return (h + l + 2.0 * c) / 4.0
    return c


def _nan(n: int) -> Array:
    return np.full(n, np.nan, dtype=np.float64)


def _ema_series(values: Array, period: int) -> Array:
    """MQL5 ExponentialMA seeded with the first value (no warm-up window)."""
    n = len(values)
    out = np.empty(n, dtype=np.float64)
    if n == 0:
        return out
    alpha = 2.0 / (period + 1.0)
    out[0] = values[0]
    for i in range(1, n):
        out[i] = out[i - 1] + alpha * (values[i] - out[i - 1])
    return out


def _sma_series(values: Array, period: int) -> Array:
    n = len(values)
    out = _nan(n)
    if period <= 0:
        return out
    for i in range(period - 1, n):
        window = values[i - period + 1:i + 1]
        if np.isnan(window).any():
            continue
        out[i] = float(window.mean())
    return out


def _sma_at(values: Array, i: int, period: int) -> float:
    """MovingAverages.mqh SimpleMA: 0 until ``period`` values exist."""
    if period <= 0 or i < period - 1:
        return 0.0
    return float(values[i - period + 1:i + 1].mean())


def _smma_at(values: Array, i: int, period: int, prev: float) -> float:
    return (prev * (period - 1) + values[i]) / period


def _lwma_at(values: Array, i: int, period: int) -> float:
    if period <= 0 or i < period - 1:
        return 0.0
    window = values[i - period + 1:i + 1]
    weights = np.arange(1, period + 1, dtype=np.float64)
    return float(np.dot(window, weights) / weights.sum())


def _ema_at(values: Array, i: int, period: int, prev: float) -> float:
    return prev + 2.0 / (period + 1.0) * (values[i] - prev)


def _shift_causal(values: Array, shift: int) -> Array:
    shift = int(shift)
    if shift <= 0:
        return values
    out = np.full_like(values, np.nan)
    if shift < len(values):
        out[shift:] = values[:-shift]
    return out


def _atr_sqx(df: pd.DataFrame, period: int) -> Array:
    """SqATR: progressive mean while i < period, then Wilder smoothing."""
    h, l, c = _high(df), _low(df), _close(df)
    n = len(df)
    out = _nan(n)
    if n == 0:
        return out
    out[0] = h[0] - l[0]
    for i in range(1, n):
        tr = max(abs(l[i] - c[i - 1]), h[i] - l[i], abs(h[i] - c[i - 1]))
        prev = out[i - 1] if np.isfinite(out[i - 1]) else 0.0
        denom = min(i + 1, period)
        out[i] = (((denom - 1) * prev) + tr) / denom
    return out


def _atr_mt5(df: pd.DataFrame, period: int) -> Array:
    """MetaTrader's built-in ATR: seeded with TR[0], Wilder thereafter."""
    h, l, c = _high(df), _low(df), _close(df)
    n = len(df)
    out = _nan(n)
    if n == 0:
        return out
    out[0] = h[0] - l[0]
    for i in range(1, n):
        tr = max(abs(l[i] - c[i - 1]), h[i] - l[i], abs(h[i] - c[i - 1]))
        out[i] = out[i - 1] + (tr - out[i - 1]) / period
    return out


# --------------------------------------------------------------------- trend
def _sq_adx(df: pd.DataFrame, period: int = 14, **_):
    h, l, c = _high(df), _low(df), _close(df)
    n = len(df)
    adx, pdi, ndi = np.zeros(n), np.zeros(n), np.zeros(n)
    sum_tr = np.zeros(n)
    sum_p = np.zeros(n)
    sum_m = np.zeros(n)
    if n == 0:
        return {"adx": adx, "plus_di": pdi, "minus_di": ndi}
    period = max(1, int(period))
    sum_tr[0] = h[0] - l[0]
    for i in range(1, n):
        d_hh = np.round(h[i] - h[i - 1], 8)
        d_ll = np.round(l[i - 1] - l[i], 8)
        d_hc = np.round(h[i] - c[i - 1], 8)
        d_lc = np.round(l[i] - c[i - 1], 8)
        tr = max(abs(d_lc), max(h[i] - l[i], abs(d_hc)))
        dm_p = max(d_hh, 0.0) if d_hh > d_ll else 0.0
        dm_m = max(d_ll, 0.0) if d_ll > d_hh else 0.0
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
        adx[i] = 50.0 if denom == 0 else ((period - 1) * adx[i - 1] + 100.0 * diff / denom) / period
    return {"adx": adx, "plus_di": pdi, "minus_di": ndi}


def _sq_aroon(df: pd.DataFrame, period: int = 9, shift: int = 0, **_):
    h, l = _high(df), _low(df)
    n = len(df)
    bulls, bears = _nan(n), _nan(n)
    period = max(1, int(period))
    for i in range(period - 1, n):
        hi_idx, hi_val = 0, -1.0
        for a in range(i - period + 1, i + 1):
            if h[a] > hi_val:
                hi_idx, hi_val = i - a, h[a]
        lo_idx, lo_val = 0, 1e7
        for a in range(i - period + 1, i + 1):
            if l[a] < lo_val:
                lo_idx, lo_val = i - a, l[a]
        bulls[i] = 100.0 - hi_idx * 100.0 / period
        bears[i] = 100.0 - lo_idx * 100.0 / period
    return {"aroon_up": _shift_causal(bulls, shift),
            "aroon_down": _shift_causal(bears, shift)}


def _sq_linreg(df: pd.DataFrame, period: int = 14, price: int = 1, **_):
    p = _price(df, price)
    n = len(p)
    out = _nan(n)
    period = max(1, int(period))
    sum_bars = period * (period - 1) * 0.5
    sum_sqr = (period - 1) * period * (2 * period - 1) / 6.0
    for i in range(period - 1, n):
        window = p[i - period + 1:i + 1]
        if np.isnan(window).any():
            continue
        # x = 0 at the current bar, increasing towards older bars (SQX order)
        sum_y = float(window.sum())
        sum_1 = float(np.dot(np.arange(period, dtype=np.float64), window[::-1]))
        num1 = period * sum_1 - sum_bars * sum_y
        num2 = sum_bars * sum_bars - period * sum_sqr
        slope = num1 / num2 if num2 != 0 else 0.0
        intercept = (sum_y - slope * sum_bars) / period
        out[i] = intercept + slope * (period - 1)
    return {"value": out}


def _sq_psar(df: pd.DataFrame, step: float = 0.02, maximum: float = 0.2, **_):
    """SqParabolicSAR: first pass seeds SHORT at bar 1, then the SQX recurrence."""
    h, l = _high(df), _low(df)
    n = len(h)
    sar = _nan(n)
    if n < 3:
        return {"sar": sar}
    af = np.zeros(n)
    ep = np.zeros(n)
    sar[0] = h[0]
    sar[1] = float(h[0:2].max())
    af[0] = af[1] = step
    ep[0] = ep[1] = l[1]
    long = False
    last_rev = 0
    for i in range(1, n - 1):
        if long and sar[i] > l[i]:
            long = False
            sar[i] = float(h[last_rev:i + 1].max())
            ep[i] = l[i]
            last_rev = i
            af[i] = step
        elif not long and sar[i] < h[i]:
            long = True
            sar[i] = float(l[last_rev:i + 1].min())
            ep[i] = h[i]
            last_rev = i
            af[i] = step
        if long:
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
    return {"sar": sar}


def _sq_supertrend(df: pd.DataFrame, st_mode: int = 1, atr_period: int = 24,
                   atr_mult: float = 3.0, **_):
    """SqSuperTrend (mode 1): the line chases the band, flipping only when close
    crosses the previous line value."""
    h, l, c = _high(df), _low(df), _close(df)
    n = len(c)
    raw = np.zeros(n)  # MQL5 leaves the buffer at 0 before the loop
    if n == 0 or int(st_mode) != 1:
        return {"line": _nan(n)}
    atr = _atr_mt5(df, max(2, int(atr_period)))
    period = max(1, int(atr_period))
    for i in range(period, n):
        mid = (h[i] + l[i]) / 2.0
        upper = mid + atr_mult * atr[i]
        lower = mid - atr_mult * atr[i]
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
    line = raw.astype(np.float64)
    line[:period] = np.nan
    return {"line": line}


def _sq_gann_hilo(df: pd.DataFrame, period: int = 10, **_):
    h, l, c = _high(df), _low(df), _close(df)
    n = len(c)
    period = max(2, int(period))
    ma_high = _sma_series(h, period)
    ma_low = _sma_series(l, period)
    line = _nan(n)
    trend = np.zeros(n)
    for i in range(period, n):
        trend[i] = trend[i - 1]
        if c[i] > ma_high[i - 1]:
            trend[i] = 1.0
        if c[i] < ma_low[i - 1]:
            trend[i] = -1.0
        if trend[i] > 0:
            line[i] = ma_low[i]
        elif trend[i] < 0:
            line[i] = ma_high[i]
    return {"line": line}


# ---------------------------------------------------------------- momentum
def _sq_stochastic(df: pd.DataFrame, k: int = 5, d: int = 3, slowing: int = 3,
                   ma_method: int = 0, applied_price: int = 0, **_):
    h, l, c = _high(df), _low(df), _close(df)
    n = len(c)
    use_close = int(applied_price) == 1
    low_src, high_src = (c, c) if use_close else (l, h)
    raw = np.zeros(n)
    for i in range(n):
        if i < k + 1:
            hi = lo = 50.0
        else:
            hi = float(high_src[i - k + 1:i + 1].max())
            lo = float(low_src[i - k + 1:i + 1].min())
        nom = c[i] - lo
        den = hi - lo
        if abs(den) < 1e-8:
            raw[i] = 50.0 if i == 0 else raw[i - 1]
        else:
            raw[i] = min(100.0, max(0.0, 100.0 * nom / den))
    method = int(ma_method)
    main = np.zeros(n)
    signal = np.zeros(n)
    for i in range(n):
        if method == 1:
            main[i] = _ema_at(raw, i, slowing, 50.0 if i == 0 else main[i - 1])
        elif method == 2:
            main[i] = _smma_at(raw, i, slowing, 50.0 if i == 0 else main[i - 1])
        elif method == 3:
            main[i] = _lwma_at(raw, i, slowing)
        else:
            main[i] = _sma_at(raw, i, slowing)
        if method == 1:
            signal[i] = _ema_at(main, i, d, 50.0 if i == 0 else signal[i - 1])
        elif method == 2:
            signal[i] = _smma_at(main, i, d, 50.0 if i == 0 else signal[i - 1])
        elif method == 3:
            signal[i] = _lwma_at(main, i, d)
        else:
            signal[i] = _sma_at(main, i, d)
    return {"k": main, "d": signal}


def _sq_cci(df: pd.DataFrame, period: int = 14, price: int = 6, **_):
    p = _price(df, price)
    n = len(p)
    out = _nan(n)
    period = max(1, int(period))
    mul = 0.015 / period
    for i in range(period - 1, n):
        window = p[i - period + 1:i + 1]
        sma = float(window.mean())
        dev = float(np.abs(window - sma).sum()) * mul
        out[i] = 0.0 if dev < 1e-10 else (p[i] - sma) / dev
    return {"cci": out}


def _sq_roc(df: pd.DataFrame, period: int = 5, **_):
    c = _close(df)
    n = len(c)
    out = np.zeros(n)
    period = max(1, int(period))
    for i in range(1, n):
        prev = c[i - period] if i >= period else 0.0
        out[i] = 0.0 if prev == 0 else (c[i] - prev) / prev * 100.0
    return {"roc": out}


def _sq_vortex(df: pd.DataFrame, period: int = 32, **_):
    h, l, c = _high(df), _low(df), _close(df)
    n = len(c)
    rng = np.zeros(n)
    vmp = np.zeros(n)
    vmm = np.zeros(n)
    for i in range(n):
        if i == 0:
            rng[i] = h[i] - l[i]
            vmp[i] = abs(h[i] - l[i])
            vmm[i] = abs(l[i] - h[i])
        else:
            rng[i] = max(h[i], c[i - 1]) - min(l[i], c[i - 1])
            vmp[i] = abs(h[i] - l[i - 1])
            vmm[i] = abs(l[i] - h[i - 1])
    plus, minus = _nan(n), _nan(n)
    period = max(1, int(period))
    for i in range(n):
        r_sum = float(rng[max(0, i - period + 1):i + 1].sum())
        if r_sum == 0:
            continue
        plus[i] = float(vmp[max(0, i - period + 1):i + 1].sum()) / r_sum
        minus[i] = float(vmm[max(0, i - period + 1):i + 1].sum()) / r_sum
    return {"vi_plus": plus, "vi_minus": minus}


def _sq_bulls(df: pd.DataFrame, period: int = 13, price: int = 1, **_):
    period = max(1, int(period))
    ema = _ema_series(_price(df, price), period)
    out = np.where(np.arange(len(ema)) >= period, _high(df) - ema, np.nan)
    return {"bulls": out}


def _sq_bears(df: pd.DataFrame, period: int = 13, price: int = 1, **_):
    period = max(1, int(period))
    ema = _ema_series(_price(df, price), period)
    out = np.where(np.arange(len(ema)) >= period, _low(df) - ema, np.nan)
    return {"bears": out}


def _sq_efficiency(df: pd.DataFrame, period: int = 10, **_):
    c = _close(df)
    n = len(c)
    out = _nan(n)
    period = max(1, int(period))
    for i in range(period, n):
        direction = abs(c[i] - c[i - period])
        noise = float(np.abs(np.diff(c[i - period:i + 1])).sum())
        out[i] = direction / (noise if noise != 0 else 1e-9)
    return {"er": out}


# --------------------------------------------------------------------- volume
def _sq_avg_volume(df: pd.DataFrame, period: int = 14, **_):
    v = _volume(df)
    avg = _sma_series(v, max(1, int(period)))
    return {"avg": avg, "volume": v}


def _sq_vwap(df: pd.DataFrame, period: int = 10, **_):
    o, h, l, c, v = _open(df), _high(df), _low(df), _close(df), _volume(df)
    typical = (o + h + l + c) / 4.0
    n = len(c)
    out = _nan(n)
    period = max(1, int(period))
    for i in range(period - 1, n):
        vol = v[i - period + 1:i + 1]
        total = float(vol.sum())
        out[i] = 0.0 if total == 0 else float((typical[i - period + 1:i + 1] * vol).sum()) / total
    return {"value": out}


# ---------------------------------------------------------------- volatility
def _atr_outputs(df: pd.DataFrame, period: int):
    atr = _atr_sqx(df, max(1, int(period)))
    return {"atr": atr}


def _sq_true_range(df: pd.DataFrame, **_):
    h, l, c = _high(df), _low(df), _close(df)
    n = len(c)
    tr = np.zeros(n)
    if n:
        tr[0] = h[0] - l[0]
    for i in range(1, n):
        true_high = max(c[i - 1], h[i])
        true_low = min(c[i - 1], l[i])
        tr[i] = true_high - true_low
    return {"tr": tr}


def _sq_bbwidth(df: pd.DataFrame, period: int = 20, deviations: float = 2.0,
                price: int = 1, **_):
    p = _price(df, price)
    n = len(p)
    out = _nan(n)
    period = max(2, int(period))
    for i in range(period - 1, n):
        window = p[i - period + 1:i + 1]
        if np.isnan(window).any():
            continue
        mean = float(window.mean())
        std = float(window.std(ddof=0))
        out[i] = 0.0 if mean == 0 else 2.0 * deviations * std / mean
    return {"value": out}


def _sq_keltner(df: pd.DataFrame, period: int = 20, mult: float = 1.5, **_):
    h, l, c = _high(df), _low(df), _close(df)
    n = len(c)
    period = max(2, int(period))
    mid = _sma_series((h + l + c) / 3.0, period)
    rng = _sma_series(h - l, period)
    offset = rng * mult
    return {"upper": mid + offset, "lower": mid - offset, "middle": mid}


def _sq_mtkeltner(df: pd.DataFrame, period: int = 20, mult: float = 1.5, **_):
    h, l = _high(df), _low(df)
    n = len(h)
    period = max(2, int(period))
    mid = _sma_series(_close(df), period)
    offset = _sma_series(h - l, period) * mult
    return {"upper": mid + offset, "lower": mid - offset, "middle": mid}


def _sq_heiken_ashi(df: pd.DataFrame, **_):
    o, h, l, c = _open(df), _high(df), _low(df), _close(df)
    n = len(c)
    ha_o, ha_h, ha_l, ha_c = (_nan(n), _nan(n), _nan(n), _nan(n))
    if n == 0:
        return {"open": ha_o, "high": ha_h, "low": ha_l, "close": ha_c}
    ha_o[0], ha_h[0], ha_l[0], ha_c[0] = o[0], h[0], l[0], c[0]
    for i in range(1, n):
        ha_o[i] = (ha_o[i - 1] + ha_c[i - 1]) / 2.0
        ha_c[i] = (o[i] + h[i] + l[i] + c[i]) / 4.0
        ha_h[i] = max(h[i], max(ha_o[i], ha_c[i]))
        ha_l[i] = min(l[i], min(ha_o[i], ha_c[i]))
    return {"open": ha_o, "high": ha_h, "low": ha_l, "close": ha_c}


def _sq_fractal(df: pd.DataFrame, bars: int = 3, **_):
    h, l = _high(df), _low(df)
    n = len(h)
    up = np.zeros(n)
    down = np.zeros(n)
    used = max(3, int(bars))
    side = (used - 1) // 2
    for i in range(used, n):
        middle = i - side - 1
        cur_h, cur_l = h[middle], l[middle]
        found_h = found_l = True
        for a in range(i - used, i):
            if a == middle:
                continue
            if h[a] >= cur_h:
                found_h = False
            if l[a] <= cur_l:
                found_l = False
        up[i] = cur_h if found_h else 0.0
        down[i] = cur_l if found_l else 0.0
    return {"up": up, "down": down}


def _extremum(df: pd.DataFrame, period: int, price: int, mode: str) -> Array:
    values = _price(df, price)
    n = len(values)
    out = np.zeros(n)
    period = max(1, int(period))
    for i in range(period - 1, n):
        window = values[i - period + 1:i + 1]
        out[i] = float(window.max() if mode == "max" else window.min())
    return out


def _sq_highest(df: pd.DataFrame, period: int = 14, price: int = 2, **_):
    return {"value": _extremum(df, period, price, "max")}


def _sq_lowest(df: pd.DataFrame, period: int = 14, price: int = 2, **_):
    return {"value": _extremum(df, period, price, "min")}


def _extremum_index(df: pd.DataFrame, period: int, price: int, mode: str) -> Array:
    values = _price(df, price)
    n = len(values)
    out = np.zeros(n)
    period = max(1, int(period))
    for i in range(period - 1, n):
        best_idx = 0
        best = -1.0 if mode == "max" else 1e7
        for a in range(i - period + 1, i + 1):
            v = values[a]
            better = (v - best > 1e-8) if mode == "max" else (best - v > 1e-8)
            if better:
                best_idx, best = i - a, v
        out[i] = float(best_idx)
    return out


def _sq_highest_index(df: pd.DataFrame, period: int = 14, price: int = 2, **_):
    return {"value": _extremum_index(df, period, price, "max")}


def _sq_lowest_index(df: pd.DataFrame, period: int = 14, price: int = 2, **_):
    return {"value": _extremum_index(df, period, price, "min")}


def _rsi_wilder(close: Array, period: int) -> Array:
    """MetaTrader iRSI: SMA seed over the first period, Wilder afterwards."""
    n = len(close)
    out = np.zeros(n)
    period = max(1, int(period))
    if n <= period:
        return out
    delta = np.diff(close)
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    avg_gain = float(gain[:period].mean())
    avg_loss = float(loss[:period].mean())
    for i in range(period, n):
        if i > period:
            avg_gain = (avg_gain * (period - 1) + gain[i - 1]) / period
            avg_loss = (avg_loss * (period - 1) + loss[i - 1]) / period
        if avg_loss == 0:
            out[i] = 100.0
        else:
            rs = avg_gain / avg_loss
            out[i] = 100.0 - 100.0 / (1.0 + rs)
    return out


def _ema_vec(values: Array, period: int) -> Array:
    alpha = 2.0 / (period + 1.0)
    out = np.zeros(len(values))
    for i in range(len(values)):
        out[i] = values[i] if i == 0 else out[i - 1] + alpha * (values[i] - out[i - 1])
    return out


def _sq_qqe(df: pd.DataFrame, rsi_period: int = 14, sf: int = 5,
            wf: float = 4.236, **_):
    close = _close(df)
    n = len(close)
    wilders = max(1, int(rsi_period) * 2 - 1)
    rsi = _rsi_wilder(close, rsi_period)
    rsi_ma = _ema_vec(rsi, max(1, int(sf)))
    atr_rsi = np.abs(np.diff(rsi_ma, prepend=rsi_ma[0]))
    ma_atr = _ema_vec(atr_rsi, wilders)
    ma_atr_wp = _ema_vec(ma_atr, wilders)
    tr = 0.0
    rsi_prev = rsi_ma[0]
    level = np.zeros(n)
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
    return {"fast": rsi_ma, "slow": level, "rsi": rsi}


def _sq_wave_trend(df: pd.DataFrame, channel: int = 10, average: int = 21, **_):
    h, l, c = _high(df), _low(df), _close(df)
    n = len(c)
    esa = np.zeros(n)
    dev = np.zeros(n)
    wt1 = np.zeros(n)
    wt2 = np.zeros(n)
    ci = np.zeros(n)
    esa_m = 2.0 / (channel + 1.0)
    d_m = esa_m
    tci_m = 2.0 / (average + 1.0)
    wt2_m = 2.0 / 5.0
    ap0 = (h[0] + l[0] + c[0]) / 3.0
    esa[0] = ap0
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
    return {"wt1": wt1, "wt2": wt2}


def _sq_stc(df: pd.DataFrame, schaff: int = 10, fast: int = 20, slow: int = 50, **_):
    p = _close(df)
    n = len(p)
    macd = _ema_vec(p, max(1, int(fast))) - _ema_vec(p, max(1, int(slow)))
    k1 = np.zeros(n)
    d1 = np.zeros(n)
    k2 = np.zeros(n)
    val = np.zeros(n)
    for i in range(n):
        start = max(i - schaff + 1, 0)
        window = macd[start:i + 1]
        lo, hi = float(window.min()), float(window.max()) - float(window.min())
        k1[i] = 100.0 * ((macd[i] - lo) / hi) if hi > 0 else (k1[i - 1] if i > 0 else 0.0)
        d1[i] = d1[i - 1] + 0.5 * (k1[i] - d1[i - 1]) if i > 0 else k1[i]
        window2 = d1[start:i + 1]
        lo2, hi2 = float(window2.min()), float(window2.max()) - float(window2.min())
        k2[i] = 100.0 * ((d1[i] - lo2) / hi2) if hi2 > 0 else (k2[i - 1] if i > 0 else 0.0)
        val[i] = val[i - 1] + 0.5 * (k2[i] - val[i - 1]) if i > 0 else k2[i]
    return {"value": val}


def _sq_laguerre(df: pd.DataFrame, gamma: float = 0.7, **_):
    p = _close(df)
    n = len(p)
    out = np.zeros(n)
    if n == 0:
        return {"value": out}
    l0 = l1 = l2 = l3 = p[0]
    for i in range(n):
        l0a, l1a, l2a, l3a = l0, l1, l2, l3
        l0 = (1 - gamma) * p[i] + gamma * l0a
        l1 = -gamma * l0 + l0a + gamma * l1a
        l2 = -gamma * l1 + l1a + gamma * l2a
        l3 = -gamma * l2 + l2a + gamma * l3a
        cu = max(l0 - l1, 0.0) + max(l1 - l2, 0.0) + max(l2 - l3, 0.0)
        cd = max(l1 - l0, 0.0) + max(l2 - l1, 0.0) + max(l3 - l2, 0.0)
        if cu + cd != 0:
            out[i] = cu / (cu + cd)
    return {"value": out}


def _sq_reflex(df: pd.DataFrame, period: int = 24, **_):
    v = _close(df)
    n = len(v)
    period = max(2, int(period))
    a1 = np.exp(-1.414 * np.pi / (period * 0.5))
    b1 = 2.0 * a1 * np.cos(np.cos((1.414 * 180) / (period * 0.5)) * np.pi / 180.0)
    c2 = b1
    c3 = -a1 * a1
    c1 = 1.0 - c2 - c3
    ssm = np.zeros(n)
    acc = np.zeros(n)
    ms = np.zeros(n)
    out = np.zeros(n)
    for i in range(n):
        ssm[i] = (c1 * (v[i] + v[i - 1]) / 2.0 + c2 * ssm[i - 1] + c3 * ssm[i - 2]) if i > 1 else v[i]
        if i > period:
            acc[i] = acc[i - 1] + ssm[i] - ssm[i - period]
        else:
            acc[i] = ssm[i] + sum(ssm[i - k] for k in range(1, period) if i - k >= 0)
        slope = (ssm[i - period] - ssm[i]) / period if i >= period else 0.0
        total = 0.0
        if i > period:
            total = sum(ssm[i] + a * slope - ssm[i - a] for a in range(1, period + 1))
        total /= period
        ms[i] = 0.04 * total * total + 0.96 * ms[i - 1] if i > 0 else 0.0
        out[i] = total / np.sqrt(ms[i]) if ms[i] != 0 else 0.0
    return {"value": out}


def _sq_sr_percent_rank(df: pd.DataFrame, mode: int = 2, length: int = 120,
                        atr_period: int = 12, **_):
    h, l, c = _high(df), _low(df), _close(df)
    n = len(c)
    out = np.zeros(n)
    length = max(1, int(length))
    if n == 0:
        return {"value": out}
    atr = _atr_mt5(df, max(1, int(atr_period))) if int(mode) == 2 else None
    # Counting the window with a Python loop was O(n * length): on M30 data
    # (150k bars) one call took over two minutes and stalled generation.
    offsets = np.arange(1, length + 1)
    step = max(1, 2_000_000 // length)
    for start in range(0, n, step):
        stop = min(n, start + step)
        idx = np.arange(start, stop)[:, None] - offsets[None, :]
        valid = idx >= 0
        np.clip(idx, 0, n - 1, out=idx)
        close_now = c[start:stop][:, None]
        if int(mode) == 1:
            hit = (close_now > l[idx]) & (close_now < h[idx])
        else:
            av = np.round(atr[start:stop], 6)[:, None]
            hit = (close_now > (l[idx] - av)) & (close_now < (h[idx] + av))
        out[start:stop] = (hit & valid).sum(axis=1) / length * 100.0
    return {"value": out}


def _sq_ulcer(df: pd.DataFrame, ui_mode: int = 1, period: int = 24, **_):
    c = _close(df)
    n = len(c)
    period = max(1, int(period))
    ma = _sma_series(c, period)
    pd = np.zeros(n)
    for i in range(period - 1, n):
        window = ma[i - period + 1:i + 1]
        if np.isnan(window).any():
            continue
        if int(ui_mode) == 2:
            ref = 1.0 / float(window.min())
            pr = 1.0 / ma[i]
        else:
            ref = float(window.max())
            pr = ma[i]
        pd[i] = ((pr - ref) / (ref if ref != 0 else np.finfo(float).tiny)) ** 2
    out = _nan(n)
    for i in range(2 * period - 2, n):
        window = pd[i - period + 1:i + 1]
        out[i] = np.sqrt(float(window.mean())) * 100.0
    return {"value": out}


# ------------------------------------------------------- session-based ports
_SECONDS_PER_DAY = 86400


def _epoch(df: pd.DataFrame, ts=None) -> Array:
    """Bar open times in epoch seconds.

    The engine passes the timeframe clock; standalone calls fall back to a
    DatetimeIndex, or to a synthetic hourly clock so the session maths still
    runs in tests.
    """
    if ts is not None:
        return np.asarray(ts, dtype=np.int64)
    if isinstance(df.index, pd.DatetimeIndex):
        return df.index.to_numpy(dtype="datetime64[s]").astype(np.int64)
    return np.arange(len(df), dtype=np.int64) * 3600


def _runs(keys: Array) -> list[tuple[int, int]]:
    """Contiguous [start, end) blocks of equal keys (one block per session)."""
    out: list[tuple[int, int]] = []
    if len(keys) == 0:
        return out
    start = 0
    for i in range(1, len(keys)):
        if keys[i] != keys[i - 1]:
            out.append((start, i))
            start = i
    out.append((start, len(keys)))
    return out


def _period_keys(t: Array, kind: int) -> Array:
    """Session keys: 1 daily, 2 weekly (Monday), 3 monthly, 4 yearly."""
    day = t // _SECONDS_PER_DAY
    if kind == 2:
        return day - ((day + 3) % 7)
    if kind in (3, 4):
        unit = "M" if kind == 3 else "Y"
        return pd.to_datetime(t, unit="s").to_numpy() \
            .astype(f"datetime64[{unit}]").astype(np.int64)
    return day


def _sq_pivots(df: pd.DataFrame, start_hour=8, start_minute=20, ts=None, **_):
    """Floor pivots from the previous session that starts at HH:MM."""
    n = len(df)
    h, l, c = _high(df), _low(df), _close(df)
    t = _epoch(df, ts)
    offset = (int(start_hour) * 60 + int(start_minute)) * 60
    runs = _runs((t - offset) // _SECONDS_PER_DAY)
    keys = ["p", "r1", "r2", "r3", "s1", "s2", "s3"]
    out = {k: np.zeros(n, dtype=np.float64) for k in keys}
    for r in range(1, len(runs)):
        s, e = runs[r]
        ps, pe = runs[r - 1]
        ph = float(np.max(h[ps:pe]))
        pl = float(np.min(l[ps:pe]))
        pc = float(c[pe - 1])
        p = (ph + pl + pc) / 3.0
        out["p"][s:e] = p
        out["r1"][s:e] = 2 * p - pl
        out["s1"][s:e] = 2 * p - ph
        out["r2"][s:e] = p + (ph - pl)
        out["s2"][s:e] = p - (ph - pl)
        out["r3"][s:e] = p + 2 * (ph - pl)
        out["s3"][s:e] = p - 2 * (ph - pl)
    return out


def _sq_fibo(df: pd.DataFrame, fibo_range=1, x=0, fibo_level=61.8,
             custom_fibo_level=0.0, start_date=0, ts=None, **_):
    """Fibo retracement of the previous period's range (or body for 5-10)."""
    n = len(df)
    o, h, l, c = _open(df), _high(df), _low(df), _close(df)
    t = _epoch(df, ts)
    mode = int(fibo_range)
    span = max(1, int(x))
    if mode in (1, 5):
        keys = _period_keys(t, 1)
    elif mode in (2, 6):
        keys = _period_keys(t, 2)
    elif mode in (3, 7):
        keys = _period_keys(t, 3)
    elif mode in (4, 8):
        keys = (t // _SECONDS_PER_DAY) // span
    elif mode in (9, 10):
        keys = np.arange(n, dtype=np.int64) // span
    else:
        keys = _period_keys(t, 1)

    pct = float(fibo_level) if float(fibo_level) != -9999999 else float(custom_fibo_level)
    use_body = mode in (5, 6, 7, 8, 10)
    runs = _runs(keys)
    anchor = 1
    if float(start_date) > 0:
        anchor = 0
        for r, (s, _e) in enumerate(runs):
            if t[s] >= int(start_date):
                anchor = r + 1
                break

    out = np.zeros(n, dtype=np.float64)
    for r in range(anchor, len(runs)):
        s, e = runs[r]
        ps, pe = runs[r - 1]
        if use_body:
            upper = max(float(o[ps]), float(c[pe - 1]))
            lower = min(float(o[ps]), float(c[pe - 1]))
        else:
            upper = float(np.max(h[ps:pe]))
            lower = float(np.min(l[ps:pe]))
        delta = pct * (upper - lower) / 100.0
        bullish = float(c[pe - 1]) > float(o[ps])
        out[s:e] = (upper - delta) if bullish else (lower + delta)
    return {"value": out}


def _session_windows(t: Array, start_min: int, end_min: int) -> tuple[Array, Array]:
    """Daily [start, end) windows from minute-of-day bounds (end may wrap)."""
    if len(t) == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    first_day = int(t.min() // _SECONDS_PER_DAY) - 2
    last_day = int(t.max() // _SECONDS_PER_DAY) + 2
    days = np.arange(first_day, last_day + 1, dtype=np.int64)
    starts = days * _SECONDS_PER_DAY + start_min * 60
    ends = days * _SECONDS_PER_DAY + end_min * 60
    if end_min <= start_min:
        ends = ends + _SECONDS_PER_DAY
    order = np.argsort(starts)
    return starts[order], ends[order]


def _sq_session_ohlc(df: pd.DataFrame, price_type=1, start_hours=0,
                     start_minutes=0, end_hours=0, end_minutes=0,
                     days_ago=0, ts=None, **_):
    """Open/high/low/close of the session ``days_ago`` sessions back."""
    n = len(df)
    o, h, l, c = _open(df), _high(df), _low(df), _close(df)
    t = _epoch(df, ts)
    starts, ends = _session_windows(
        t, int(start_hours) * 60 + int(start_minutes),
        int(end_hours) * 60 + int(end_minutes))
    sid = np.searchsorted(starts, t, side="right") - 1
    sid = np.where((sid >= 0) & (t < ends[np.clip(sid, 0, len(ends) - 1)]), sid, -1)

    history: list[dict[str, float]] = []
    current: dict[str, float] | None = None
    cur_id = -2
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(n):
        s = int(sid[i])
        if s < 0:
            continue
        if s != cur_id:
            if current is not None:
                history.append(current)
            current = {"open": float(o[i]), "high": float(h[i]),
                       "low": float(l[i]), "close": float(c[i])}
            cur_id = s
        else:
            assert current is not None
            current["high"] = max(current["high"], float(h[i]))
            current["low"] = min(current["low"], float(l[i]))
            current["close"] = float(c[i])
        back = int(days_ago)
        if back == 0:
            row = current
        elif back - 1 < len(history):
            row = history[-back]
        else:
            row = None
        if row is None:
            continue
        key = {1: "open", 2: "high", 3: "low", 4: "close"}.get(int(price_type), "open")
        out[i] = row[key]
    return {"value": out}


def _sq_anchored_vwap(df: pd.DataFrame, session_type=1, std_dev_mult=1.0,
                      ts=None, **_):
    """Session-anchored VWAP with volume-weighted standard deviation bands."""
    h, l, c = _high(df), _low(df), _close(df)
    vol = _volume(df)
    t = _epoch(df, ts)
    runs = _runs(_period_keys(t, int(session_type)))
    n = len(df)
    vwap = np.full(n, np.nan, dtype=np.float64)
    upper = np.full(n, np.nan, dtype=np.float64)
    lower = np.full(n, np.nan, dtype=np.float64)
    mult = float(std_dev_mult)
    for s, e in runs:
        cum_pv = cum_v = cum_pv2 = 0.0
        for i in range(s, e):
            tp = (h[i] + l[i] + c[i]) / 3.0
            v = vol[i] if vol[i] > 0 else 1.0
            cum_pv += tp * v
            cum_v += v
            cum_pv2 += tp * tp * v
            vw = cum_pv / cum_v
            variance = max(0.0, cum_pv2 / cum_v - vw * vw)
            sd = float(np.sqrt(variance))
            vwap[i] = vw
            upper[i] = vw + mult * sd
            lower[i] = vw - mult * sd
    return {"vwap": vwap, "upper": upper, "lower": lower}


def _range_extremes(t: Array, from_time: str, to_time: str,
                    values: Array, use_max: bool) -> Array:
    """Extreme of the most recently *completed* daily HH:MM window."""
    def minutes(text: str) -> int:
        hh, _, mm = str(text).partition(":")
        return int(hh or 0) * 60 + int(mm or 0)

    starts, ends = _session_windows(t, minutes(from_time), minutes(to_time))
    out = np.zeros(len(t), dtype=np.float64)
    edge = np.zeros(len(ends), dtype=np.float64)
    for w, (s, e) in enumerate(zip(starts, ends)):
        lo = int(np.searchsorted(t, s, side="left"))
        hi = int(np.searchsorted(t, e, side="left"))
        edge[w] = (float(values[lo:hi].max()) if use_max else float(values[lo:hi].min())) \
            if hi > lo else np.nan
    done = np.searchsorted(ends, t, side="right") - 1
    for i in range(len(t)):
        w = done[i]
        if w >= 0 and not np.isnan(edge[w]):
            out[i] = edge[w]
    return out


def _sq_highest_in_range(df: pd.DataFrame, time_from="00:00", time_to="00:00",
                         ts=None, **_):
    t = _epoch(df, ts)
    return {"value": _range_extremes(t, time_from, time_to, _high(df), True)}


def _sq_lowest_in_range(df: pd.DataFrame, time_from="00:00", time_to="00:00",
                        ts=None, **_):
    t = _epoch(df, ts)
    return {"value": _range_extremes(t, time_from, time_to, _low(df), False)}


# --------------------------------------------------------- profile ports
_PROFILE_KEYS = [
    "poc", "vah", "val", "ibh", "ibl",
    "hvn1", "hvn2", "hvn3", "hvn4", "hvn5",
    "lvn1", "lvn2", "lvn3", "lvn4", "lvn5",
    "vpoc", "vvah", "vval", "bull_poc", "bear_poc",
    "total_volume", "total_bull_volume", "total_bear_volume",
    "delta", "delta_poc", "delta_va", "profile_range",
    "poc_pct_up", "poc_pct_down",
]


def _tick_size(df: pd.DataFrame, override: float = 0.0) -> float:
    if override and float(override) > 0:
        return float(override)
    closes = np.unique(_close(df))
    diffs = np.diff(closes)
    diffs = diffs[diffs > 0]
    return float(diffs.min()) if len(diffs) else 1e-5


def _profile_block(h: Array, l: Array, o: Array, c: Array, vol: Array,
                   bars: Array, rows: int, bin_mode: int, ticks_per_bin: int,
                   tick: float, va_pct: float, hvn_count: int, hvn_thr: float,
                   lvn_thr: float, enable_lvn: bool,
                   start_time: float, end_time: float, ib_seconds: int) -> dict[str, float] | None:
    """One session of SqVolumeProfile: bins, POC, value area, HVN/LVN, totals."""
    if len(bars) == 0:
        return None
    hi = float(np.max(h[bars]))
    lo = float(np.min(l[bars]))
    if not np.isfinite(hi) or not np.isfinite(lo) or hi <= lo:
        return None

    span = hi - lo
    if int(bin_mode) == 2:
        bin_size = max(int(ticks_per_bin), 1) * tick
        num_bins = int(np.ceil(span / bin_size))
        num_bins = max(1, min(1000, num_bins))
    else:
        num_bins = max(10, min(500, int(rows)))
        bin_size = span / num_bins

    vol_bins = np.zeros(num_bins)
    bull_bins = np.zeros(num_bins)
    bear_bins = np.zeros(num_bins)
    total = bull_total = bear_total = 0.0

    for i in bars:
        bar_vol = float(vol[i])
        if bar_vol <= 0:
            bar_vol = 0.0
        hi_bin = int((h[i] - lo) / bin_size)
        lo_bin = int((l[i] - lo) / bin_size)
        hi_bin = max(0, min(num_bins - 1, hi_bin))
        lo_bin = max(0, min(num_bins - 1, lo_bin))
        spanned = hi_bin - lo_bin + 1
        per_bin = bar_vol / spanned
        bull = c[i] >= o[i]
        vol_bins[lo_bin:hi_bin + 1] += per_bin
        if bull:
            bull_bins[lo_bin:hi_bin + 1] += per_bin
        else:
            bear_bins[lo_bin:hi_bin + 1] += per_bin
        total += bar_vol
        if bull:
            bull_total += bar_vol
        else:
            bear_total += bar_vol

    if total <= 0:
        return None

    poc_idx = int(np.argmax(vol_bins))
    poc = lo + (poc_idx + 0.5) * bin_size

    target = total * float(va_pct) / 100.0
    acc = float(vol_bins[poc_idx])
    upper = lower = poc_idx
    while acc < target:
        can_up = upper + 1 < num_bins
        can_down = lower - 1 >= 0
        if not can_up and not can_down:
            break
        above = float(vol_bins[upper + 1]) if can_up else -1.0
        below = float(vol_bins[lower - 1]) if can_down else -1.0
        if above >= below:
            upper += 1
            acc += float(vol_bins[upper])
        else:
            lower -= 1
            acc += float(vol_bins[lower])
    vah = lo + (upper + 1) * bin_size
    val = lo + lower * bin_size

    max_vol = float(vol_bins.max())
    hvn = [0.0] * 5
    lvn = [0.0] * 5
    if max_vol > 0:
        threshold = max_vol * float(hvn_thr) / 100.0
        max_nodes = min(int(hvn_count), 5)
        cand: list[tuple[float, int]] = []
        for j in range(num_bins):
            if j == poc_idx or vol_bins[j] < threshold:
                continue
            left = float(vol_bins[j - 1]) if j > 0 else -1.0
            right = float(vol_bins[j + 1]) if j < num_bins - 1 else -1.0
            if vol_bins[j] > left and vol_bins[j] > right:
                cand.append((float(vol_bins[j]), j))
        cand.sort(reverse=True)
        accepted: list[int] = []
        for value, idx in cand:
            if len(accepted) >= max_nodes:
                break
            ok = True
            for prev_idx in accepted:
                r0 = min(idx, prev_idx) + 1
                r1 = max(idx, prev_idx)
                between = float(vol_bins[r0:r1].min()) if r1 > r0 else np.inf
                smaller = min(value, float(vol_bins[prev_idx]))
                if between >= smaller * 0.5:
                    ok = False
                    break
            if ok:
                accepted.append(idx)
        for k, idx in enumerate(accepted):
            hvn[k] = lo + (idx + 0.5) * bin_size

        if enable_lvn:
            lthreshold = max_vol * float(lvn_thr) / 100.0
            lcand: list[tuple[float, int]] = []
            for j in range(1, num_bins - 1):
                if vol_bins[j] > lthreshold:
                    continue
                if vol_bins[j] < vol_bins[j - 1] and vol_bins[j] < vol_bins[j + 1]:
                    lcand.append((float(vol_bins[j]), j))
            lcand.sort()
            for k, (_value, idx) in enumerate(lcand[:max_nodes]):
                lvn[k] = lo + (idx + 0.5) * bin_size

    bull_idx = int(np.argmax(bull_bins))
    bear_idx = int(np.argmax(bear_bins))
    bull_poc = lo + (bull_idx + 0.5) * bin_size if bull_bins[bull_idx] > 0 else 0.0
    bear_poc = lo + (bear_idx + 0.5) * bin_size if bear_bins[bear_idx] > 0 else 0.0

    ib_hi = ib_lo = 0.0
    ib_bars = bars[np.asarray([start_time <= _PROFILE_CLOCK[i] < start_time + ib_seconds
                               for i in bars])]
    if len(ib_bars):
        ib_hi = float(np.max(h[ib_bars]))
        ib_lo = float(np.min(l[ib_bars]))

    block = {
        "poc": poc, "vah": vah, "val": val,
        "ibh": ib_hi if ib_hi > ib_lo else 0.0,
        "ibl": ib_lo if ib_hi > ib_lo else 0.0,
        "vpoc": poc, "vvah": vah, "vval": val,
        "bull_poc": bull_poc, "bear_poc": bear_poc,
        "total_volume": total, "total_bull_volume": bull_total,
        "total_bear_volume": bear_total, "delta": bull_total - bear_total,
        "profile_range": span,
        "poc_pct_up": (hi - poc) / span * 100.0 if span > 0 else 0.0,
        "poc_pct_down": (poc - lo) / span * 100.0 if span > 0 else 0.0,
        "session_high": hi, "session_low": lo,
    }
    for k in range(5):
        block[f"hvn{k + 1}"] = hvn[k]
        block[f"lvn{k + 1}"] = lvn[k]
    return block


_PROFILE_CLOCK = np.zeros(0, dtype=np.int64)


def _fill_profile_series(t: Array, groups: list[Array], a: int, h: Array, l: Array,
                         o: Array, c: Array, vol: Array, rows: int, bin_mode: int,
                         ticks_per_bin: int, tick: float, va_pct: float,
                         hvn_count: int, hvn_thr: float, lvn_thr: float,
                         enable_lvn: bool, ib_default: int, ib_minutes: int,
                         extra: Callable[[int], dict[str, float]] | None = None,
                         ) -> dict[str, Array]:
    """Assign the previous session's profile to every bar of the next session."""
    n = a
    out = {k: np.zeros(n, dtype=np.float64) for k in _PROFILE_KEYS}
    prev_poc = prev_mid = 0.0
    blocks: list[dict[str, float] | None] = []
    ib_seconds = int(ib_minutes) * 60 if int(ib_minutes) > 0 else ib_default
    for g, bars in enumerate(groups):
        start_time = float(t[bars[0]])
        end_time = float(t[bars[-1]]) + 1.0
        block = _profile_block(h, l, o, c, vol, bars, rows, bin_mode, ticks_per_bin,
                               tick, va_pct, hvn_count, hvn_thr, lvn_thr,
                               enable_lvn, start_time, end_time, ib_seconds)
        if block is not None:
            mid = (block["vah"] + block["val"]) / 2.0
            block["delta_poc"] = block["poc"] - prev_poc if prev_poc else 0.0
            block["delta_va"] = mid - prev_mid if prev_mid else 0.0
            prev_poc, prev_mid = block["poc"], mid
            if extra is not None and g > 0:
                block.update(extra(g - 1))
        blocks.append(block)

    for g in range(len(groups)):
        if g == 0:
            continue
        block = blocks[g - 1]
        if block is None:
            continue
        start = int(groups[g][0])
        stop = int(groups[g + 1][0]) if g + 1 < len(groups) else n
        for key in _PROFILE_KEYS:
            if key in block:
                out[key][start:stop] = block[key]
    return out


def _profile_groups(t: Array, kind: int) -> list[Array]:
    return [np.arange(s, e) for s, e in _runs(_period_keys(t, kind))]


def _sq_volume_profile(df: pd.DataFrame, session_type=1, profile_rows=150,
                       bin_size_mode=2, ticks_per_bin=3, value_area_pct=70.0,
                       hvn_count=5, hvn_threshold_pct=20, lvn_threshold_pct=40,
                       enable_lvn=0, enable_vcp=0, cluster_spread=6.0,
                       max_cluster_centers=2, pivot_method=1, pivot_pct=0.5,
                       pivot_ticks=50, pivot_atr_multiple=1.5, pivot_atr_period=14,
                       ib_minutes=0, tick_size_override=0.0, show_profile=1,
                       show_va_shading=1, show_ib_box=1, show_level_labels=1,
                       show_stats=0, max_display_sess=15, ts=None, **_):
    """SqVolumeProfile: previous day/week/month/year volume profile levels."""
    global _PROFILE_CLOCK
    t = _epoch(df, ts)
    _PROFILE_CLOCK = t
    n = len(df)
    kind = {2: 2, 3: 3, 4: 4}.get(int(session_type), 1)
    groups = _profile_groups(t, kind)
    ib_default = {1: 3600, 2: 43200, 3: 86400, 4: 6 * 86400}[kind]
    return _fill_profile_series(
        t, groups, n, _high(df), _low(df), _open(df), _close(df), _volume(df),
        int(profile_rows), int(bin_size_mode), int(ticks_per_bin),
        _tick_size(df, tick_size_override), float(value_area_pct), int(hvn_count),
        float(hvn_threshold_pct), float(lvn_threshold_pct), bool(enable_lvn),
        ib_default, int(ib_minutes))


def _hour_windows(t: Array, start_min: int, end_min: int) -> list[Array]:
    starts, ends = _session_windows(t, start_min, end_min)
    groups: list[Array] = []
    for s, e in zip(starts, ends):
        lo = int(np.searchsorted(t, s, side="left"))
        hi = int(np.searchsorted(t, e, side="left"))
        if hi > lo:
            groups.append(np.arange(lo, hi))
    return groups


def _sq_volume_profile_custom_hours(df: pd.DataFrame, session_start_hours=8,
                                    session_start_minutes=0, session_end_hours=16,
                                    session_end_minutes=0, session_mode=1,
                                    profile_rows=150, bin_size_mode=2,
                                    ticks_per_bin=3, value_area_pct=70.0,
                                    hvn_count=5, hvn_threshold_pct=20,
                                    lvn_threshold_pct=40, enable_lvn=0,
                                    enable_vcp=0, cluster_spread=6.0,
                                    max_cluster_centers=2, ib_minutes=0,
                                    tick_size_override=0.0, show_profile=1,
                                    show_va_shading=1, show_ib_box=1,
                                    show_level_labels=1, show_stats=0,
                                    max_display_sess=15, ts=None, **_):
    """SqVolumeProfileCustomHours: profile of the previous HH:MM window."""
    global _PROFILE_CLOCK
    t = _epoch(df, ts)
    _PROFILE_CLOCK = t
    groups = _hour_windows(t, int(session_start_hours) * 60 + int(session_start_minutes),
                           int(session_end_hours) * 60 + int(session_end_minutes))
    return _fill_profile_series(
        t, groups, len(df), _high(df), _low(df), _open(df), _close(df), _volume(df),
        int(profile_rows), int(bin_size_mode), int(ticks_per_bin),
        _tick_size(df, tick_size_override), float(value_area_pct), int(hvn_count),
        float(hvn_threshold_pct), float(lvn_threshold_pct), bool(enable_lvn),
        3600, int(ib_minutes))


_SESSION_NAMES = ["london", "new_york", "sydney", "tokyo"]


def _sq_volume_profile_multi_session(
        df: pd.DataFrame, enable_london=1, london_start_hour=7, london_start_min=0,
        london_end_hour=16, london_end_min=0, enable_new_york=1,
        new_york_start_hour=13, new_york_start_min=0, new_york_end_hour=22,
        new_york_end_min=0, enable_sydney=0, sydney_start_hour=21,
        sydney_start_min=0, sydney_end_hour=6, sydney_end_min=0,
        enable_tokyo=1, tokyo_start_hour=0, tokyo_start_min=0,
        tokyo_end_hour=9, tokyo_end_min=0, session_mode=1, profile_rows=150,
        bin_size_mode=2, ticks_per_bin=3, value_area_pct=70.0, hvn_count=5,
        hvn_threshold_pct=20, lvn_threshold_pct=40, enable_lvn=0,
        enable_vcp=0, cluster_spread=6.0, max_cluster_centers=2, ib_minutes=0,
        tick_size_override=0.0, show_profile=1, show_va_shading=1,
        show_ib_box=1, show_level_labels=1, show_stats=0, max_display_sess=15,
        ts=None, **_):
    """SqVolumeProfileMultiSession: previous day plus London/NY/Sydney/Tokyo."""
    global _PROFILE_CLOCK
    t = _epoch(df, ts)
    _PROFILE_CLOCK = t
    n = len(df)
    h, l, o, c, vol = _high(df), _low(df), _open(df), _close(df), _volume(df)
    tick = _tick_size(df, tick_size_override)
    day_groups = _profile_groups(t, 1)
    out = _fill_profile_series(
        t, day_groups, n, h, l, o, c, vol, int(profile_rows), int(bin_size_mode),
        int(ticks_per_bin), tick, float(value_area_pct), int(hvn_count),
        float(hvn_threshold_pct), float(lvn_threshold_pct), bool(enable_lvn),
        3600, int(ib_minutes))

    specs = {
        "london": (enable_london, london_start_hour, london_start_min, london_end_hour, london_end_min),
        "new_york": (enable_new_york, new_york_start_hour, new_york_start_min, new_york_end_hour, new_york_end_min),
        "sydney": (enable_sydney, sydney_start_hour, sydney_start_min, sydney_end_hour, sydney_end_min),
        "tokyo": (enable_tokyo, tokyo_start_hour, tokyo_start_min, tokyo_end_hour, tokyo_end_min),
    }
    days = [int(i) for i in np.unique(t // _SECONDS_PER_DAY)]
    day_bars: dict[int, list[int]] = {}
    for i, d in enumerate(t // _SECONDS_PER_DAY):
        day_bars.setdefault(int(d), []).append(i)
    for name, (enabled, sh, sm, eh, em) in specs.items():
        out[f"{name}_poc"] = np.zeros(n)
        out[f"{name}_vah"] = np.zeros(n)
        out[f"{name}_val"] = np.zeros(n)
        if not enabled:
            continue
        smin = int(sh) * 60 + int(sm)
        emin = int(eh) * 60 + int(em)
        for day in days:
            start = day * _SECONDS_PER_DAY + smin * 60
            end = day * _SECONDS_PER_DAY + emin * 60
            if emin <= smin:
                end += _SECONDS_PER_DAY
            lo_idx = int(np.searchsorted(t, start, side="left"))
            hi_idx = int(np.searchsorted(t, end, side="left"))
            bars = np.arange(lo_idx, hi_idx, dtype=np.int64)
            if len(bars) == 0:
                continue
            block = _profile_block(h, l, o, c, vol, bars, int(profile_rows),
                                   int(bin_size_mode), int(ticks_per_bin), tick,
                                   float(value_area_pct), int(hvn_count),
                                   float(hvn_threshold_pct), float(lvn_threshold_pct),
                                   bool(enable_lvn), float(start), float(end), 3600)
            if block is None:
                continue
            nxt = day_bars.get(day + 1)
            if not nxt:
                continue
            stop = nxt[-1] + 1
            out[f"{name}_poc"][nxt[0]:stop] = block["poc"]
            out[f"{name}_vah"][nxt[0]:stop] = block["vah"]
            out[f"{name}_val"][nxt[0]:stop] = block["val"]
    return out


def _tpo_block(h: Array, l: Array, bars: Array, rows: int, bin_mode: int,
               ticks_per_bin: int, tick: float, va_pct: float,
               bracket_secs: int, start_time: float, end_time: float,
               ib_seconds: int) -> dict[str, float] | None:
    """One session of SqTPOProfile: bracket masks, POC/VA, tails, shape, ledges."""
    if len(bars) < 2:
        return None
    hi = float(np.max(h[bars]))
    lo = float(np.min(l[bars]))
    if hi <= lo:
        return None

    span = hi - lo
    if int(bin_mode) == 2:
        bin_size = max(int(ticks_per_bin), 1) * tick
        num_bins = max(1, min(1000, int(np.ceil(span / bin_size))))
    else:
        num_bins = max(10, min(500, int(rows)))
        bin_size = span / num_bins

    bracket_count = int(np.ceil((end_time - start_time) / max(bracket_secs, 1)))
    bracket_count = max(1, min(62, bracket_count))
    masks = [0] * num_bins
    for k, i in enumerate(bars):
        bar_time = float(_PROFILE_CLOCK[i])
        bar_end = float(_PROFILE_CLOCK[bars[k + 1]]) if k + 1 < len(bars) else end_time
        bar_end = min(bar_end, end_time)
        first = max(0, min(61, int((bar_time - start_time) // max(bracket_secs, 1))))
        last = max(0, min(61, int((max(bar_end - 1, bar_time) - start_time) // max(bracket_secs, 1))))
        bits = 0
        for bk in range(first, last + 1):
            bits |= 1 << bk
        lo_bin = max(0, min(num_bins - 1, int((l[i] - lo) / bin_size)))
        hi_bin = max(0, min(num_bins - 1, int((h[i] - lo) / bin_size)))
        if hi_bin < lo_bin:
            lo_bin, hi_bin = hi_bin, lo_bin
        for b in range(lo_bin, hi_bin + 1):
            masks[b] |= bits

    counts = [m.bit_count() for m in masks]
    total = sum(counts)
    active = [j for j, c in enumerate(counts) if c > 0]
    if total <= 0 or not active:
        return None
    low_bin, high_bin = active[0], active[-1]
    single = sum(1 for j in active if counts[j] == 1)
    poc_idx = int(np.argmax(counts))
    poc = lo + (poc_idx + 0.5) * bin_size

    target = total * float(va_pct) / 100.0
    acc = float(counts[poc_idx])
    upper = lower = poc_idx
    while acc < target:
        can_up = upper + 1 < num_bins
        can_down = lower - 1 >= 0
        if not can_up and not can_down:
            break
        above = counts[upper + 1] if can_up else -1
        below = counts[lower - 1] if can_down else -1
        if above >= below:
            upper += 1
            acc += counts[upper]
        else:
            lower -= 1
            acc += counts[lower]

    block = {
        "poc": poc, "vah": lo + (upper + 1) * bin_size,
        "val": lo + lower * bin_size, "single_prints": float(single),
        "excess_high": 1.0 if counts[high_bin] == 1 else 0.0,
        "excess_low": 1.0 if counts[low_bin] == 1 else 0.0,
        "poor_high": 1.0 if counts[high_bin] >= 2 else 0.0,
        "poor_low": 1.0 if counts[low_bin] >= 2 else 0.0,
        "shape": float(_tpo_shape(counts, low_bin, high_bin, poc_idx)),
        "ledge_up": 0.0, "ledge_down": 0.0, "ibh": 0.0, "ibl": 0.0,
    }
    buy = sell = 0
    for j in range(low_bin, high_bin + 1):
        if counts[j] == 1:
            buy += 1
        else:
            break
    for j in range(high_bin, low_bin - 1, -1):
        if counts[j] == 1:
            sell += 1
        else:
            break
    block["buying_tail"] = float(buy)
    block["selling_tail"] = float(sell)

    if high_bin > low_bin:
        active_bins = high_bin - low_bin + 1
        mid_bin = low_bin + active_bins // 2
        up_len = down_len = 0
        up_bin = down_bin = -1
        run_start = low_bin
        for j in range(low_bin + 1, high_bin + 1):
            if counts[j] == counts[run_start] and counts[j] > 0:
                run_len = j - run_start + 1
                if j >= mid_bin and run_len > up_len and run_len >= 3:
                    up_len, up_bin = run_len, j
                if run_start <= mid_bin and run_len > down_len and run_len >= 3:
                    down_len, down_bin = run_len, run_start
            else:
                run_start = j
        if up_bin >= 0:
            block["ledge_up"] = lo + (up_bin + 0.5) * bin_size
        if down_bin >= 0:
            block["ledge_down"] = lo + (down_bin + 0.5) * bin_size

    ib_bars = bars[np.asarray([start_time <= _PROFILE_CLOCK[i] < start_time + ib_seconds
                               for i in bars])]
    if len(ib_bars) > 1:
        ibh = float(np.max(h[ib_bars]))
        ibl = float(np.min(l[ib_bars]))
        if ibh > ibl:
            block["ibh"], block["ibl"] = ibh, ibl
    return block


def _tpo_shape(counts: list[int], low_bin: int, high_bin: int, poc_idx: int) -> int:
    if low_bin < 0 or high_bin <= low_bin:
        return 5
    active = high_bin - low_bin + 1
    if active < 3:
        return 5
    rel = (poc_idx - low_bin) / (active - 1)
    third_low = low_bin + active // 4
    third_high = high_bin - active // 4
    in_valley = False
    v_start = v_end = -1
    for b in range(third_low, third_high + 1):
        if counts[b] <= 1:
            if not in_valley:
                v_start, in_valley = b, True
            v_end = b
        else:
            if in_valley and v_end - v_start + 1 >= 2:
                below = sum(counts[low_bin:v_start])
                above = sum(counts[v_end + 1:high_bin + 1])
                if below >= 3 and above >= 3:
                    return 4
            in_valley = False
    if in_valley and v_end - v_start + 1 >= 2:
        below = sum(counts[low_bin:v_start])
        above = sum(counts[v_end + 1:high_bin + 1])
        if below >= 3 and above >= 3:
            return 4
    third = active // 3
    if rel > 0.66 and third > 0:
        bottom = sum(counts[low_bin:low_bin + third]) / third
        top = sum(counts[high_bin - third + 1:high_bin + 1]) / third
        if top > bottom * 1.5:
            return 1
    if rel < 0.33 and third > 0:
        bottom = sum(counts[low_bin:low_bin + third]) / third
        top = sum(counts[high_bin - third + 1:high_bin + 1]) / third
        if bottom > top * 1.5:
            return 2
    if 0.33 <= rel <= 0.66:
        mid = low_bin + active // 2
        bottom = sum(counts[low_bin:mid])
        top = sum(counts[mid:high_bin + 1])
        ratio = min(bottom, top) / max(1, max(bottom, top))
        if ratio > 0.6:
            return 3
    return 5


_TPO_KEYS = ["poc", "vah", "val", "poor_high", "poor_low", "excess_high",
             "excess_low", "single_prints", "buying_tail", "selling_tail",
             "shape", "ledge_up", "ledge_down", "ibh", "ibl"]


def _sq_tpo_profile(df: pd.DataFrame, session_type=2, profile_rows=50,
                    bin_size_mode=1, ticks_per_bin=1, value_area_pct=70.0,
                    use_custom_hours=0, start_hour=0, start_minute=0,
                    end_hour=23, end_minute=59, show_profile=1,
                    show_va_shading=1, show_ib_box=1, show_level_labels=1,
                    bracket_min_daily=30, bracket_min_weekly=240,
                    bracket_min_monthly=720, bracket_min_yearly=720,
                    tick_size_override=0.0, max_display_sess=15, ts=None, **_):
    """SqTPOProfile: previous session's TPO distribution levels."""
    global _PROFILE_CLOCK
    t = _epoch(df, ts)
    _PROFILE_CLOCK = t
    n = len(df)
    h, l = _high(df), _low(df)
    kind = int(session_type)
    if int(use_custom_hours):
        groups = _hour_windows(t, int(start_hour) * 60 + int(start_minute),
                               int(end_hour) * 60 + int(end_minute))
        bracket_secs = int(bracket_min_daily) * 60
        ib_default = 3600
    else:
        groups = _profile_groups(t, {1: 1, 3: 2, 4: 3, 5: 4}.get(kind, 1))
        bracket_secs = {1: bracket_min_daily, 3: bracket_min_weekly,
                        4: bracket_min_monthly, 5: bracket_min_yearly}.get(kind, bracket_min_daily) * 60
        ib_default = {1: 3600, 3: 43200, 4: 86400, 5: 6 * 86400}.get(kind, 3600)

    out = {k: np.zeros(n, dtype=np.float64) for k in _TPO_KEYS}
    blocks: list[dict[str, float] | None] = []
    for bars in groups:
        start = float(t[bars[0]])
        end = float(t[bars[-1]]) + 1.0
        blocks.append(_tpo_block(h, l, bars, int(profile_rows), int(bin_size_mode),
                                 int(ticks_per_bin), _tick_size(df, tick_size_override),
                                 float(value_area_pct), int(bracket_secs), start, end,
                                 ib_default))
    for g in range(1, len(groups)):
        block = blocks[g - 1]
        if block is None:
            continue
        start = int(groups[g][0])
        stop = int(groups[g + 1][0]) if g + 1 < len(groups) else n
        for key in _TPO_KEYS:
            out[key][start:stop] = block.get(key, 0.0)
    return out


# ------------------------------------------------------------------- registry
SPECS: list[dict[str, Any]] = []


def _spec(**kw: Any) -> None:
    SPECS.append(kw)


_PRICE_LABEL = "Applied price (1 close, 2 open, 3 high, 4 low, 5 median, 6 typical, 7 weighted)"

_spec(
    id="SqADX", label="SQX ADX", category="Trend",
    description="SQX average directional movement with +DI/-DI and the 50 fallback.",
    params=[("period", "Period", 14, 5, 40, 1, True, None)],
    outputs=[("adx", "ADX", "level", [20, 25, 30, 40]),
             ("plus_di", "+DI", "level", [15, 20, 25, 30]),
             ("minus_di", "-DI", "level", [15, 20, 25, 30])],
    warmup=60, volume=False, fn=_sq_adx,
)
_spec(
    id="SqAroon", label="SQX Aroon", category="Trend",
    description="Bars since the highest high and lowest low, with SQX tie-breaking.",
    params=[("period", "Period", 9, 3, 50, 1, True, None),
            ("shift", "Shift", 0, 0, 20, 1, True, None)],
    outputs=[("aroon_up", "Aroon Up", "level", [30, 50, 70]),
             ("aroon_down", "Aroon Down", "level", [30, 50, 70])],
    warmup=60, volume=False, fn=_sq_aroon,
)
_spec(
    id="SqATR", label="SQX ATR", category="Volatility",
    description="SQX average true range: progressive mean, then Wilder smoothing.",
    params=[("period", "Period", 14, 2, 60, 1, True, None)],
    outputs=[("atr", "ATR", "level", [0])],
    warmup=60, volume=False,
    fn=lambda df, **kw: _atr_outputs(df, kw.get("period", 14)),
)
_spec(
    id="SqTrueRange", label="SQX True Range", category="Volatility",
    description="True range including gaps against the previous close.",
    params=[],
    outputs=[("tr", "True range", "level", [0])],
    warmup=5, volume=False, fn=_sq_true_range,
)
_spec(
    id="SqBBWidthRatio", label="SQX BB Width", category="Volatility",
    description="2 x deviations x standard deviation / SMA, as SQX plots it.",
    params=[("period", "Period", 20, 5, 80, 1, True, None),
            ("deviations", "Deviations", 2.0, 1.0, 4.0, 0.25, False, None),
            ("price", "Applied price", 1, 1, 7, 1, True, None)],
    outputs=[("value", "Width ratio", "level", [0.02, 0.05, 0.1, 0.2])],
    warmup=80, volume=False, fn=_sq_bbwidth,
)
_spec(
    id="SqKeltnerChannel", label="SQX Keltner", category="Volatility",
    description="SMA of typical price +/- SQX average bar range.",
    params=[("period", "Period", 20, 5, 80, 1, True, None),
            ("mult", "Multiplier", 1.5, 0.5, 5.0, 0.25, False, None)],
    outputs=[("upper", "Upper", "price"), ("lower", "Lower", "price"),
             ("middle", "Middle", "price")],
    warmup=80, volume=False, fn=_sq_keltner,
)
_spec(
    id="SqMTKeltnerChannel", label="SQX MT Keltner", category="Volatility",
    description="SMA of close +/- SQX average bar range.",
    params=[("period", "Period", 20, 5, 80, 1, True, None),
            ("mult", "Multiplier", 1.5, 0.5, 5.0, 0.25, False, None)],
    outputs=[("upper", "Upper", "price"), ("lower", "Lower", "price"),
             ("middle", "Middle", "price")],
    warmup=80, volume=False, fn=_sq_mtkeltner,
)
_spec(
    id="SqBullsPower", label="SQX Bulls Power", category="Momentum",
    description="High minus an EMA of the applied price.",
    params=[("period", "Period", 13, 3, 40, 1, True, None),
            ("price", "Applied price", 1, 1, 7, 1, True, None)],
    outputs=[("bulls", "Bulls", "level", [0])],
    warmup=60, volume=False, fn=_sq_bulls,
)
_spec(
    id="SqBearsPower", label="SQX Bears Power", category="Momentum",
    description="Low minus an EMA of the applied price.",
    params=[("period", "Period", 13, 3, 40, 1, True, None),
            ("price", "Applied price", 1, 1, 7, 1, True, None)],
    outputs=[("bears", "Bears", "level", [0])],
    warmup=60, volume=False, fn=_sq_bears,
)
_spec(
    id="SqCCI", label="SQX CCI", category="Momentum",
    description="Commodity channel index with the SQX 0.015 constant.",
    params=[("period", "Period", 14, 3, 60, 1, True, None),
            ("price", "Applied price", 6, 1, 7, 1, True, None)],
    outputs=[("cci", "CCI", "level", [-200, -100, 0, 100, 200])],
    warmup=60, volume=False, fn=_sq_cci,
)
_spec(
    id="SqStochastic", label="SQX Stochastic", category="Momentum",
    description="Slow %K/%D with the SQX 50 warm-up and selectable MA method.",
    params=[("k", "K period", 5, 3, 40, 1, True, None),
            ("d", "D period", 3, 1, 10, 1, True, None),
            ("slowing", "Slowing", 3, 1, 10, 1, True, None),
            ("ma_method", "MA method (0 SMA, 1 EMA, 2 SMMA, 3 LWMA)", 0, 0, 3, 1, True, None),
            ("applied_price", "Price (0 low/high, 1 close/close)", 0, 0, 1, 1, True, None)],
    outputs=[("k", "%K", "level", [20, 50, 80]),
             ("d", "%D", "level", [20, 50, 80])],
    warmup=60, volume=False, fn=_sq_stochastic,
)
_spec(
    id="SqROC", label="SQX ROC", category="Momentum",
    description="Percent change over N bars, 0 when the lookback is missing.",
    params=[("period", "Period", 5, 1, 60, 1, True, None)],
    outputs=[("roc", "ROC", "level", [0])],
    warmup=60, volume=False, fn=_sq_roc,
)
_spec(
    id="SqVortex", label="SQX Vortex", category="Trend",
    description="Positive and negative vortex movement over the SQX period.",
    params=[("period", "Period", 32, 5, 60, 1, True, None)],
    outputs=[("vi_plus", "VI+", "level", [1.0], 2),
             ("vi_minus", "VI-", "level", [1.0], 4)],
    warmup=60, volume=False, fn=_sq_vortex,
)
_spec(
    id="SqEfficiencyRatio", label="SQX Efficiency Ratio", category="Trend",
    description="Net change divided by the sum of bar-to-bar moves.",
    params=[("period", "Period", 10, 2, 100, 1, True, None)],
    outputs=[("er", "Efficiency", "level", [0.2, 0.4, 0.6])],
    warmup=60, volume=False, fn=_sq_efficiency,
)
_spec(
    id="SqLinReg", label="SQX LinReg", category="Trend",
    description="Least-squares line over the lookback, as SQX calculates it.",
    params=[("period", "Period", 14, 3, 100, 1, True, None),
            ("price", "Applied price", 1, 1, 7, 1, True, None)],
    outputs=[("value", "LinReg", "price")],
    warmup=60, volume=False, fn=_sq_linreg,
)
_spec(
    id="SqParabolicSAR", label="SQX Parabolic SAR", category="Trend",
    description="Parabolic stop and reverse with the SQX seeding and reversal rules.",
    params=[("step", "Step", 0.02, 0.01, 0.1, 0.01, False, None),
            ("maximum", "Maximum", 0.2, 0.1, 0.5, 0.05, False, None)],
    outputs=[("sar", "SAR", "price")],
    warmup=60, volume=False, fn=_sq_psar,
)
_spec(
    id="SqSuperTrend", label="SQX SuperTrend", category="Trend",
    description="SQX SuperTrend line (mode 1) with the ATR band chase.",
    params=[("st_mode", "Mode", 1, 1, 1, 1, True, None),
            ("atr_period", "ATR period", 24, 2, 100, 1, True, None),
            ("atr_mult", "ATR multiplier", 3.0, 0.5, 8.0, 0.25, False, None)],
    outputs=[("line", "Line", "price")],
    warmup=80, volume=False, fn=_sq_supertrend,
)
_spec(
    id="SqGannHiLo", label="SQX Gann HiLo", category="Trend",
    description="Gann high-low activator on SMA(high) and SMA(low).",
    params=[("period", "Period", 10, 2, 60, 1, True, None)],
    outputs=[("line", "Line", "price")],
    warmup=60, volume=False, fn=_sq_gann_hilo,
)
_spec(
    id="SqAvgVolume", label="SQX Avg Volume", category="Volume",
    description="Volume and its simple moving average.",
    params=[("period", "Period", 14, 2, 100, 1, True, None)],
    outputs=[("avg", "Average", "level", [0]), ("volume", "Volume", "level", [0])],
    warmup=60, volume=True, fn=_sq_avg_volume,
)
_spec(
    id="SqHeikenAshi", label="SQX Heiken Ashi", category="Price Action",
    description="Heiken Ashi candles; bull/bear follow the smoothed open and close.",
    params=[],
    outputs=[("open", "HA open", "price"), ("high", "HA high", "price"),
             ("low", "HA low", "price"), ("close", "HA close", "price")],
    warmup=5, volume=False, fn=_sq_heiken_ashi,
)
_spec(
    id="SqFractal", label="SQX Fractal", category="Price Action",
    description="Fractal highs and lows; 0 on bars without a fractal (as MT5 plots).",
    params=[("bars", "Fractal bars", 3, 3, 11, 2, True, None)],
    outputs=[("up", "Up fractal", "price"), ("down", "Down fractal", "price")],
    warmup=20, volume=False, fn=_sq_fractal,
)
_spec(
    id="SqHighest", label="SQX Highest", category="Price Action",
    description="Highest applied price over the window, including the current bar.",
    params=[("period", "Period", 14, 2, 200, 1, True, None),
            ("price", "Applied price", 2, 1, 7, 1, True, None)],
    outputs=[("value", "Highest", "price")],
    warmup=60, volume=False, fn=_sq_highest,
)
_spec(
    id="SqLowest", label="SQX Lowest", category="Price Action",
    description="Lowest applied price over the window, including the current bar.",
    params=[("period", "Period", 14, 2, 200, 1, True, None),
            ("price", "Applied price", 2, 1, 7, 1, True, None)],
    outputs=[("value", "Lowest", "price")],
    warmup=60, volume=False, fn=_sq_lowest,
)
_spec(
    id="SqHighestIndex", label="SQX Highest Index", category="Price Action",
    description="Bars since the highest applied price in the window.",
    params=[("period", "Period", 14, 2, 200, 1, True, None),
            ("price", "Applied price", 2, 1, 7, 1, True, None)],
    outputs=[("value", "Bars back", "level", [0, 3, 7, 14])],
    warmup=60, volume=False, fn=_sq_highest_index,
)
_spec(
    id="SqLowestIndex", label="SQX Lowest Index", category="Price Action",
    description="Bars since the lowest applied price in the window.",
    params=[("period", "Period", 14, 2, 200, 1, True, None),
            ("price", "Applied price", 2, 1, 7, 1, True, None)],
    outputs=[("value", "Bars back", "level", [0, 3, 7, 14])],
    warmup=60, volume=False, fn=_sq_lowest_index,
)
_spec(
    id="SqQQE", label="SQX QQE", category="Momentum",
    description="Quantitative qualitative estimation: smoothed RSI with a trailing level.",
    params=[("rsi_period", "RSI period", 14, 3, 60, 1, True, None),
            ("sf", "Smoothing factor", 5, 1, 20, 1, True, None),
            ("wf", "Wilders factor", 4.236, 1.0, 10.0, 0.1, False, None)],
    outputs=[("fast", "RSI MA", "level", [30, 50, 70]),
             ("slow", "Trailing level", "level", [30, 50, 70]),
             ("rsi", "RSI", "level", [30, 50, 70])],
    warmup=120, volume=False, fn=_sq_qqe,
)
_spec(
    id="SqWaveTrend", label="SQX WaveTrend", category="Momentum",
    description="WaveTrend oscillator (WT1 and its smoothed WT2).",
    params=[("channel", "Channel length", 10, 2, 40, 1, True, None),
            ("average", "Average length", 21, 2, 80, 1, True, None)],
    outputs=[("wt1", "WT1", "level", [-60, -50, 50, 60]),
             ("wt2", "WT2", "level", [-60, -50, 50, 60])],
    warmup=80, volume=False, fn=_sq_wave_trend,
)
_spec(
    id="SqSchaffTrendCycle", label="SQX Schaff TC", category="Momentum",
    description="Schaff trend cycle: double-stochastic smoothing of the EMA MACD.",
    params=[("schaff", "Schaff period", 10, 2, 60, 1, True, None),
            ("fast", "Fast EMA", 20, 2, 60, 1, True, None),
            ("slow", "Slow EMA", 50, 5, 150, 1, True, None)],
    outputs=[("value", "STC", "level", [20, 50, 80])],
    warmup=120, volume=False, fn=_sq_stc,
)
_spec(
    id="SqLaguerreRSI", label="SQX Laguerre RSI", category="Momentum",
    description="Laguerre-filtered RSI in 0..1.",
    params=[("gamma", "Gamma", 0.7, 0.1, 0.99, 0.05, False, None)],
    outputs=[("value", "Laguerre RSI", "level", [0.2, 0.5, 0.8])],
    warmup=60, volume=False, fn=_sq_laguerre,
)
_spec(
    id="SqReflex", label="SQX Reflex", category="Momentum",
    description="Ehlers Reflex: smoothed slope normalised by its own volatility.",
    params=[("period", "Reflex period", 24, 3, 100, 1, True, None)],
    outputs=[("value", "Reflex", "level", [0])],
    warmup=80, volume=False, fn=_sq_reflex,
)
_spec(
    id="SqSRPercentRank", label="SQX SR %Rank", category="Price Action",
    description="Percent of the lookback bars whose range contains the current close.",
    params=[("mode", "Mode (1 range, 2 ATR range)", 2, 1, 2, 1, True, None),
            ("length", "Length", 120, 10, 300, 1, True, None),
            ("atr_period", "ATR period", 12, 2, 60, 1, True, None)],
    outputs=[("value", "Percent rank", "level", [20, 50, 80])],
    warmup=140, volume=False, fn=_sq_sr_percent_rank,
)
_spec(
    id="SqUlcerIndex", label="SQX Ulcer Index", category="Volatility",
    description="Ulcer index of the close against its SMA over the window.",
    params=[("ui_mode", "Mode (1 high, 2 low)", 1, 1, 2, 1, True, None),
            ("period", "Period", 24, 2, 120, 1, True, None)],
    outputs=[("value", "Ulcer", "level", [1, 3, 6])],
    warmup=60, volume=False, fn=_sq_ulcer,
)
_spec(
    id="SqPivots", label="SQX Pivots", category="Price Action",
    description="Floor pivots (P, R1-R3, S1-S3) from the previous session starting at HH:MM.",
    params=[("start_hour", "Session start hour", 8, 0, 23, 1, True, None),
            ("start_minute", "Session start minute", 20, 0, 59, 1, True, None),
            ("days_to_plot", "Days to plot (0 = all)", 0, 0, 120, 1, True, None),
            ("support_color", "Support label colour", 0, 0, 16777215, 1, True, None),
            ("resistance_color", "Resistance label colour", 0, 0, 16777215, 1, True, None),
            ("pivot_color", "Pivot label colour", 0, 0, 16777215, 1, True, None),
            ("fontsize", "Label font size", 8, 1, 72, 1, True, None),
            ("label_shift", "Label shift", 0, 0, 500, 1, True, None)],
    outputs=[("p", "Pivot", "price"), ("r1", "R1", "price"),
             ("r2", "R2", "price"), ("r3", "R3", "price"),
             ("s1", "S1", "price"), ("s2", "S2", "price"),
             ("s3", "S3", "price")],
    warmup=10, volume=False, fn=_sq_pivots,
)
_spec(
    id="SqFibo", label="SQX Fibo", category="Price Action",
    description="Fibonacci retracement of the previous period or block.",
    params=[("fibo_range", "Range (1-4 high/low, 5-8 open/close, 9-10 X bars)", 1, 1, 10, 1, True, None),
            ("x", "Custom days/bars", 1, 1, 500, 1, True, None),
            ("fibo_level", "Fibo level %", 61.8, 0, 100, 0.1, False, None),
            ("custom_fibo_level", "Custom fibo level %", 0.0, 0, 100, 0.1, False, None),
            ("start_date", "Start date (epoch, 0 = all)", 0, 0, 2147483647, 1, True, None)],
    outputs=[("value", "Fibo level", "price")],
    warmup=20, volume=False, fn=_sq_fibo,
)
_spec(
    id="SqSessionOHLC", label="SQX Session OHLC", category="Price Action",
    description="Open, high, low or close of a session N sessions back.",
    params=[("price_type", "Price type (1 open, 2 high, 3 low, 4 close)", 1, 1, 4, 1, True, None),
            ("start_hours", "Session start hour", 0, 0, 23, 1, True, None),
            ("start_minutes", "Session start minute", 0, 0, 59, 1, True, None),
            ("end_hours", "Session end hour", 0, 0, 23, 1, True, None),
            ("end_minutes", "Session end minute", 0, 0, 59, 1, True, None),
            ("days_ago", "Sessions ago", 0, 0, 60, 1, True, None)],
    outputs=[("value", "Session price", "price")],
    warmup=48, volume=False, fn=_sq_session_ohlc,
)
_spec(
    id="SqAnchoredVWAP", label="SQX Anchored VWAP", category="Volume",
    description="VWAP anchored to the current day, week or month with deviation bands.",
    params=[("session_type", "Anchor (1 day, 2 week, 3 month)", 1, 1, 3, 1, True, None),
            ("std_dev_mult", "Std-dev multiplier", 1.0, 0.1, 5.0, 0.1, False, None)],
    outputs=[("vwap", "VWAP", "price"), ("upper", "Upper band", "price"),
             ("lower", "Lower band", "price")],
    warmup=20, volume=True, fn=_sq_anchored_vwap,
)
_spec(
    id="SqHighestInRange", label="SQX Highest in Range", category="Price Action",
    description="Highest high of the most recently completed HH:MM time window.",
    params=[("time_from", "From (HH:MM)", "00:00", 0, 0, 1, False, None, True),
            ("time_to", "To (HH:MM)", "00:00", 0, 0, 1, False, None, True)],
    outputs=[("value", "Highest in range", "price")],
    warmup=48, volume=False, fn=_sq_highest_in_range,
)
_spec(
    id="SqLowestInRange", label="SQX Lowest in Range", category="Price Action",
    description="Lowest low of the most recently completed HH:MM time window.",
    params=[("time_from", "From (HH:MM)", "00:00", 0, 0, 1, False, None, True),
            ("time_to", "To (HH:MM)", "00:00", 0, 0, 1, False, None, True)],
    outputs=[("value", "Lowest in range", "price")],
    warmup=48, volume=False, fn=_sq_lowest_in_range,
)
_spec(
    id="SqVWAP", label="SQX VWAP", category="Volume",
    description="Rolling volume-weighted average of (O+H+L+C)/4.",
    params=[("period", "Period", 10, 2, 200, 1, True, None)],
    outputs=[("value", "VWAP", "price")],
    warmup=60, volume=True, fn=_sq_vwap,
)



_spec(
    id="SqVolumeProfile", label="SQX Volume Profile", category="Volume",
    description="Previous session volume profile: POC, value area, HVN/LVN, IB, delta.",
    params=[("session_type", "Session type (1-4 previous, 5-8 actual, 9-10 swing)", 1, 1, 10, 1, True, None),
            ("profile_rows", "Profile rows", 150, 10, 500, 1, True, None),
            ("bin_size_mode", "Bin size mode (1 range, 2 ticks)", 2, 1, 2, 1, True, None),
            ("ticks_per_bin", "Ticks per bin", 3, 1, 1000, 1, True, None),
            ("value_area_pct", "Value area %", 70.0, 30, 95, 0.5, False, None),
            ("hvn_count", "HVN nodes", 5, 1, 10, 1, True, None),
            ("hvn_threshold_pct", "HVN threshold %", 20, 10, 90, 1, True, None),
            ("lvn_threshold_pct", "LVN threshold %", 40, 10, 90, 1, True, None),
            ("enable_lvn", "Enable LVN (0/1)", 0, 0, 1, 1, True, None),
            ("enable_vcp", "Enable VCP (0/1)", 0, 0, 1, 1, True, None),
            ("cluster_spread", "VCP sigma", 6.0, 0.5, 20.0, 0.5, False, None),
            ("max_cluster_centers", "VCP peaks", 2, 1, 10, 1, True, None),
            ("pivot_method", "ZigZag pivot method", 1, 1, 3, 1, True, None),
            ("pivot_pct", "Pivot reversal %", 0.5, 0.1, 10.0, 0.1, False, None),
            ("pivot_ticks", "Pivot reversal ticks", 50, 1, 1000, 1, True, None),
            ("pivot_atr_multiple", "Pivot ATR multiple", 1.5, 0.1, 10.0, 0.1, False, None),
            ("pivot_atr_period", "Pivot ATR period", 14, 2, 100, 1, True, None),
            ("ib_minutes", "IB override (minutes)", 0, 0, 1440, 1, True, None),
            ("tick_size_override", "Tick size override", 0.0, 0, 1000, 0.00001, False, None),
            ("show_profile", "Show profile (0/1)", 1, 0, 1, 1, True, None),
            ("show_va_shading", "Show VA shading (0/1)", 1, 0, 1, 1, True, None),
            ("show_ib_box", "Show IB box (0/1)", 1, 0, 1, 1, True, None),
            ("show_level_labels", "Show level labels (0/1)", 1, 0, 1, 1, True, None),
            ("show_stats", "Show stats (0/1)", 0, 0, 1, 1, True, None),
            ("max_display_sess", "Max display sessions", 15, 1, 50, 1, True, None)],
    outputs=[("poc", "POC", "price"), ("vah", "VAH", "price"), ("val", "VAL", "price"),
             ("ibh", "IB high", "price"), ("ibl", "IB low", "price"),
             ("hvn1", "HVN 1", "price"), ("hvn2", "HVN 2", "price"),
             ("hvn3", "HVN 3", "price"), ("hvn4", "HVN 4", "price"),
             ("hvn5", "HVN 5", "price"),
             ("lvn1", "LVN 1", "price"), ("lvn2", "LVN 2", "price"),
             ("lvn3", "LVN 3", "price"), ("lvn4", "LVN 4", "price"),
             ("lvn5", "LVN 5", "price"),
             ("vpoc", "VPOC", "price"), ("vvah", "VVAH", "price"),
             ("vval", "VVAL", "price"), ("bull_poc", "Bull POC", "price"),
             ("bear_poc", "Bear POC", "price"),
             ("total_volume", "Total volume", "level"), ("total_bull_volume", "Bull volume", "level"),
             ("total_bear_volume", "Bear volume", "level"), ("delta", "Delta", "level"),
             ("delta_poc", "Delta POC", "level"), ("delta_va", "Delta VA", "level"),
             ("profile_range", "Profile range", "level"),
             ("poc_pct_up", "POC % from high", "level"), ("poc_pct_down", "POC % from low", "level")],
    warmup=300, volume=True, fn=_sq_volume_profile,
)
_spec(
    id="SqVolumeProfileCustomHours", label="SQX Volume Profile (hours)", category="Volume",
    description="Volume profile of the previous fixed HH:MM session window.",
    params=[("session_start_hours", "Session start hour", 8, 0, 23, 1, True, None),
            ("session_start_minutes", "Session start minute", 0, 0, 59, 1, True, None),
            ("session_end_hours", "Session end hour", 16, 0, 23, 1, True, None),
            ("session_end_minutes", "Session end minute", 0, 0, 59, 1, True, None),
            ("session_mode", "Session mode (1 previous, 2 actual)", 1, 1, 2, 1, True, None),
            ("profile_rows", "Profile rows", 150, 10, 500, 1, True, None),
            ("bin_size_mode", "Bin size mode (1 range, 2 ticks)", 2, 1, 2, 1, True, None),
            ("ticks_per_bin", "Ticks per bin", 3, 1, 1000, 1, True, None),
            ("value_area_pct", "Value area %", 70.0, 30, 95, 0.5, False, None),
            ("hvn_count", "HVN nodes", 5, 1, 10, 1, True, None),
            ("hvn_threshold_pct", "HVN threshold %", 20, 10, 90, 1, True, None),
            ("lvn_threshold_pct", "LVN threshold %", 40, 10, 90, 1, True, None),
            ("enable_lvn", "Enable LVN (0/1)", 0, 0, 1, 1, True, None),
            ("enable_vcp", "Enable VCP (0/1)", 0, 0, 1, 1, True, None),
            ("cluster_spread", "VCP sigma", 6.0, 0.5, 20.0, 0.5, False, None),
            ("max_cluster_centers", "VCP peaks", 2, 1, 10, 1, True, None),
            ("ib_minutes", "IB override (minutes)", 0, 0, 1440, 1, True, None),
            ("tick_size_override", "Tick size override", 0.0, 0, 1000, 0.00001, False, None),
            ("show_profile", "Show profile (0/1)", 1, 0, 1, 1, True, None),
            ("show_va_shading", "Show VA shading (0/1)", 1, 0, 1, 1, True, None),
            ("show_ib_box", "Show IB box (0/1)", 1, 0, 1, 1, True, None),
            ("show_level_labels", "Show level labels (0/1)", 1, 0, 1, 1, True, None),
            ("show_stats", "Show stats (0/1)", 0, 0, 1, 1, True, None),
            ("max_display_sess", "Max display sessions", 15, 1, 50, 1, True, None)],
    outputs=[("poc", "POC", "price"), ("vah", "VAH", "price"), ("val", "VAL", "price"),
             ("ibh", "IB high", "price"), ("ibl", "IB low", "price"),
             ("hvn1", "HVN 1", "price"), ("hvn2", "HVN 2", "price"),
             ("hvn3", "HVN 3", "price"), ("hvn4", "HVN 4", "price"),
             ("hvn5", "HVN 5", "price"),
             ("lvn1", "LVN 1", "price"), ("lvn2", "LVN 2", "price"),
             ("lvn3", "LVN 3", "price"), ("lvn4", "LVN 4", "price"),
             ("lvn5", "LVN 5", "price"),
             ("vpoc", "VPOC", "price"), ("vvah", "VVAH", "price"),
             ("vval", "VVAL", "price"), ("bull_poc", "Bull POC", "price"),
             ("bear_poc", "Bear POC", "price"),
             ("total_volume", "Total volume", "level"), ("total_bull_volume", "Bull volume", "level"),
             ("total_bear_volume", "Bear volume", "level"), ("delta", "Delta", "level"),
             ("delta_poc", "Delta POC", "level"), ("delta_va", "Delta VA", "level"),
             ("profile_range", "Profile range", "level"),
             ("poc_pct_up", "POC % from high", "level"), ("poc_pct_down", "POC % from low", "level")],
    warmup=300, volume=True, fn=_sq_volume_profile_custom_hours,
)
_spec(
    id="SqTPOProfile", label="SQX TPO Profile", category="Volume",
    description="Previous session TPO profile: POC, value area, tails, shape, ledges, IB.",
    params=[("session_type", "Session type (2 day, 3 week, 4 month, 5 year)", 2, 2, 5, 1, True, None),
            ("profile_rows", "Profile rows", 50, 10, 500, 1, True, None),
            ("bin_size_mode", "Bin size mode (1 range, 2 ticks)", 1, 1, 2, 1, True, None),
            ("ticks_per_bin", "Ticks per bin", 1, 1, 1000, 1, True, None),
            ("value_area_pct", "Value area %", 70.0, 30, 95, 0.5, False, None),
            ("use_custom_hours", "Use custom hours (0/1)", 0, 0, 1, 1, True, None),
            ("start_hour", "Start hour", 0, 0, 23, 1, True, None),
            ("start_minute", "Start minute", 0, 0, 59, 1, True, None),
            ("end_hour", "End hour", 23, 0, 23, 1, True, None),
            ("end_minute", "End minute", 59, 0, 59, 1, True, None),
            ("show_profile", "Show profile (0/1)", 1, 0, 1, 1, True, None),
            ("show_va_shading", "Show VA shading (0/1)", 1, 0, 1, 1, True, None),
            ("show_ib_box", "Show IB box (0/1)", 1, 0, 1, 1, True, None),
            ("show_level_labels", "Show level labels (0/1)", 1, 0, 1, 1, True, None),
            ("bracket_min_daily", "Bracket minutes (daily)", 30, 1, 720, 1, True, None),
            ("bracket_min_weekly", "Bracket minutes (weekly)", 240, 1, 1440, 1, True, None),
            ("bracket_min_monthly", "Bracket minutes (monthly)", 720, 1, 1440, 1, True, None),
            ("bracket_min_yearly", "Bracket minutes (yearly)", 720, 1, 1440, 1, True, None),
            ("tick_size_override", "Tick size override", 0.0, 0, 1000, 0.00001, False, None),
            ("max_display_sess", "Max display sessions", 15, 1, 50, 1, True, None)],
    outputs=[("poc", "TPO POC", "price"), ("vah", "TPO VAH", "price"),
             ("val", "TPO VAL", "price"), ("poor_high", "Poor high", "level"),
             ("poor_low", "Poor low", "level"), ("excess_high", "Excess high", "level"),
             ("excess_low", "Excess low", "level"), ("single_prints", "Single prints", "level"),
             ("buying_tail", "Buying tail", "level"), ("selling_tail", "Selling tail", "level"),
             ("shape", "Profile shape", "level"), ("ledge_up", "Ledge up", "price"),
             ("ledge_down", "Ledge down", "price"), ("ibh", "IB high", "price"),
             ("ibl", "IB low", "price")],
    warmup=300, volume=True, fn=_sq_tpo_profile,
)


_spec(
    id="SqVolumeProfileMultiSession", label="SQX Volume Profile (sessions)", category="Volume",
    description="Previous day profile plus London, New York, Sydney and Tokyo session profiles.",
    params=[("enable_london", "Enable London (0/1)", 1, 0, 1, 1, True, None),
            ("london_start_hour", "London start hour", 7, 0, 23, 1, True, None),
            ("london_start_min", "London start minute", 0, 0, 59, 1, True, None),
            ("london_end_hour", "London end hour", 16, 0, 23, 1, True, None),
            ("london_end_min", "London end minute", 0, 0, 59, 1, True, None),
            ("enable_new_york", "Enable New York (0/1)", 1, 0, 1, 1, True, None),
            ("new_york_start_hour", "New York start hour", 13, 0, 23, 1, True, None),
            ("new_york_start_min", "New York start minute", 0, 0, 59, 1, True, None),
            ("new_york_end_hour", "New York end hour", 22, 0, 23, 1, True, None),
            ("new_york_end_min", "New York end minute", 0, 0, 59, 1, True, None),
            ("enable_sydney", "Enable Sydney (0/1)", 0, 0, 1, 1, True, None),
            ("sydney_start_hour", "Sydney start hour", 21, 0, 23, 1, True, None),
            ("sydney_start_min", "Sydney start minute", 0, 0, 59, 1, True, None),
            ("sydney_end_hour", "Sydney end hour", 6, 0, 23, 1, True, None),
            ("sydney_end_min", "Sydney end minute", 0, 0, 59, 1, True, None),
            ("enable_tokyo", "Enable Tokyo (0/1)", 1, 0, 1, 1, True, None),
            ("tokyo_start_hour", "Tokyo start hour", 0, 0, 23, 1, True, None),
            ("tokyo_start_min", "Tokyo start minute", 0, 0, 59, 1, True, None),
            ("tokyo_end_hour", "Tokyo end hour", 9, 0, 23, 1, True, None),
            ("tokyo_end_min", "Tokyo end minute", 0, 0, 59, 1, True, None),
            ("session_mode", "Session mode (1 previous, 2 actual)", 1, 1, 2, 1, True, None),
            ("profile_rows", "Profile rows", 150, 10, 500, 1, True, None),
            ("bin_size_mode", "Bin size mode (1 range, 2 ticks)", 2, 1, 2, 1, True, None),
            ("ticks_per_bin", "Ticks per bin", 3, 1, 1000, 1, True, None),
            ("value_area_pct", "Value area %", 70.0, 30, 95, 0.5, False, None),
            ("hvn_count", "HVN nodes", 5, 1, 10, 1, True, None),
            ("hvn_threshold_pct", "HVN threshold %", 20, 10, 90, 1, True, None),
            ("lvn_threshold_pct", "LVN threshold %", 40, 10, 90, 1, True, None),
            ("enable_lvn", "Enable LVN (0/1)", 0, 0, 1, 1, True, None),
            ("enable_vcp", "Enable VCP (0/1)", 0, 0, 1, 1, True, None),
            ("cluster_spread", "VCP sigma", 6.0, 0.5, 20.0, 0.5, False, None),
            ("max_cluster_centers", "VCP peaks", 2, 1, 10, 1, True, None),
            ("ib_minutes", "IB override (minutes)", 0, 0, 1440, 1, True, None),
            ("tick_size_override", "Tick size override", 0.0, 0, 1000, 0.00001, False, None),
            ("show_profile", "Show profile (0/1)", 1, 0, 1, 1, True, None),
            ("show_va_shading", "Show VA shading (0/1)", 1, 0, 1, 1, True, None),
            ("show_ib_box", "Show IB box (0/1)", 1, 0, 1, 1, True, None),
            ("show_level_labels", "Show level labels (0/1)", 1, 0, 1, 1, True, None),
            ("show_stats", "Show stats (0/1)", 0, 0, 1, 1, True, None),
            ("max_display_sess", "Max display sessions", 15, 1, 50, 1, True, None)],
    outputs=[("poc", "POC", "price"), ("vah", "VAH", "price"), ("val", "VAL", "price"),
             ("ibh", "IB high", "price"), ("ibl", "IB low", "price"),
             ("hvn1", "HVN 1", "price"), ("hvn2", "HVN 2", "price"),
             ("hvn3", "HVN 3", "price"), ("hvn4", "HVN 4", "price"),
             ("hvn5", "HVN 5", "price"),
             ("lvn1", "LVN 1", "price"), ("lvn2", "LVN 2", "price"),
             ("lvn3", "LVN 3", "price"), ("lvn4", "LVN 4", "price"),
             ("lvn5", "LVN 5", "price"),
             ("vpoc", "VPOC", "price"), ("vvah", "VVAH", "price"),
             ("vval", "VVAL", "price"), ("bull_poc", "Bull POC", "price"),
             ("bear_poc", "Bear POC", "price"),
             ("total_volume", "Total volume", "level"), ("total_bull_volume", "Bull volume", "level"),
             ("total_bear_volume", "Bear volume", "level"), ("delta", "Delta", "level"),
             ("delta_poc", "Delta POC", "level"), ("delta_va", "Delta VA", "level"),
             ("profile_range", "Profile range", "level"),
             ("poc_pct_up", "POC % from high", "level"), ("poc_pct_down", "POC % from low", "level"),
             ("london_poc", "London POC", "price"), ("london_vah", "London VAH", "price"),
             ("london_val", "London VAL", "price"),
             ("new_york_poc", "New York POC", "price"), ("new_york_vah", "New York VAH", "price"),
             ("new_york_val", "New York VAL", "price"),
             ("sydney_poc", "Sydney POC", "price"), ("sydney_vah", "Sydney VAH", "price"),
             ("sydney_val", "Sydney VAL", "price"),
             ("tokyo_poc", "Tokyo POC", "price"), ("tokyo_vah", "Tokyo VAH", "price"),
             ("tokyo_val", "Tokyo VAL", "price")],
    warmup=300, volume=True, fn=_sq_volume_profile_multi_session,
)

def register(add: Callable, Indicator: type, P: Callable, O: Callable) -> None:
    """Attach the ported indicators to the main catalogue."""
    for spec in SPECS:
        params = [P(*p) for p in spec["params"]]
        outputs = [O(*o) for o in spec["outputs"]]
        ind = Indicator(spec["id"], spec["label"], spec["category"],
                        spec["description"], params, outputs,
                        spec["warmup"], spec["volume"])
        add(ind, spec["fn"])


def mql5_names() -> set[str]:
    return {spec["id"] for spec in SPECS}
