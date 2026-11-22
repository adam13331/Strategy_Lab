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

from . import sq_kernels as _k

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
    return _k.ema_seed(np.ascontiguousarray(values, dtype=np.float64), int(period))


def _sma_series(values: Array, period: int) -> Array:
    return _k.sma_full(np.ascontiguousarray(values, dtype=np.float64), int(period))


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
    return _k.atr_sqx(_high(df), _low(df), _close(df), int(period))


def _atr_mt5(df: pd.DataFrame, period: int) -> Array:
    """MetaTrader's built-in ATR: seeded with TR[0], Wilder thereafter."""
    return _k.atr_mt5(_high(df), _low(df), _close(df), int(period))


# --------------------------------------------------------------------- trend
def _sq_adx(df: pd.DataFrame, period: int = 14, **_):
    a, p, m = _k.adx(_high(df), _low(df), _close(df), int(period))
    return {"adx": a, "plus_di": p, "minus_di": m}


def _sq_aroon(df: pd.DataFrame, period: int = 9, shift: int = 0, **_):
    bulls, bears = _k.aroon(_high(df), _low(df), int(period))
    return {"aroon_up": _shift_causal(bulls, shift),
            "aroon_down": _shift_causal(bears, shift)}


def _sq_linreg(df: pd.DataFrame, period: int = 14, price: int = 1, **_):
    return {"value": _k.linreg(_price(df, price), int(period))}


def _sq_psar(df: pd.DataFrame, step: float = 0.02, maximum: float = 0.2, **_):
    """SqParabolicSAR: first pass seeds SHORT at bar 1, then the SQX recurrence."""
    return {"sar": _k.psar(_high(df), _low(df), float(step), float(maximum))}


def _sq_supertrend(df: pd.DataFrame, st_mode: int = 1, atr_period: int = 24,
                   atr_mult: float = 3.0, **_):
    """SqSuperTrend (mode 1): the line chases the band, flipping only when close
    crosses the previous line value."""
    n = len(df)
    if n == 0 or int(st_mode) != 1:
        return {"line": _nan(n)}
    atr = _atr_mt5(df, max(2, int(atr_period)))
    return {"line": _k.supertrend(_high(df), _low(df), _close(df), atr,
                                  max(1, int(atr_period)), float(atr_mult))}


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
    main, signal = _k.stochastic(_high(df), _low(df), _close(df), int(k), int(d),
                                 int(slowing), int(ma_method),
                                 int(applied_price) == 1)
    return {"k": main, "d": signal}


def _sq_cci(df: pd.DataFrame, period: int = 14, price: int = 6, **_):
    return {"cci": _k.cci(_price(df, price), int(period))}


def _sq_roc(df: pd.DataFrame, period: int = 5, **_):
    return {"roc": _k.roc(_close(df), int(period))}


def _sq_vortex(df: pd.DataFrame, period: int = 32, **_):
    plus, minus = _k.vortex(_high(df), _low(df), _close(df), int(period))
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
    return {"er": _k.efficiency(_close(df), int(period))}


# --------------------------------------------------------------------- volume
def _sq_avg_volume(df: pd.DataFrame, period: int = 14, **_):
    v = _volume(df)
    avg = _sma_series(v, max(1, int(period)))
    return {"avg": avg, "volume": v}


def _sq_vwap(df: pd.DataFrame, period: int = 10, **_):
    o, h, l, c, v = _open(df), _high(df), _low(df), _close(df), _volume(df)
    typical = (o + h + l + c) / 4.0
    return {"value": _k.vwap(typical, v, int(period))}


# ---------------------------------------------------------------- volatility
def _atr_outputs(df: pd.DataFrame, period: int):
    atr = _atr_sqx(df, max(1, int(period)))
    return {"atr": atr}


def _sq_true_range(df: pd.DataFrame, **_):
    return {"tr": _k.true_range(_high(df), _low(df), _close(df))}


def _sq_bbwidth(df: pd.DataFrame, period: int = 20, deviations: float = 2.0,
                price: int = 1, **_):
    return {"value": _k.bbwidth(_price(df, price), int(period), float(deviations))}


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
    ha_o, ha_h, ha_l, ha_c = _k.heiken_ashi(_open(df), _high(df), _low(df), _close(df))
    return {"open": ha_o, "high": ha_h, "low": ha_l, "close": ha_c}


def _sq_fractal(df: pd.DataFrame, bars: int = 3, **_):
    up, down = _k.fractal(_high(df), _low(df), int(bars))
    return {"up": up, "down": down}


def _extremum(df: pd.DataFrame, period: int, price: int, mode: str) -> Array:
    return _k.extremum(_price(df, price), int(period), mode == "max")


def _sq_highest(df: pd.DataFrame, period: int = 14, price: int = 2, **_):
    return {"value": _extremum(df, period, price, "max")}


def _sq_lowest(df: pd.DataFrame, period: int = 14, price: int = 2, **_):
    return {"value": _extremum(df, period, price, "min")}


def _extremum_index(df: pd.DataFrame, period: int, price: int, mode: str) -> Array:
    return _k.extremum_index(_price(df, price), int(period), mode == "max")


def _sq_highest_index(df: pd.DataFrame, period: int = 14, price: int = 2, **_):
    return {"value": _extremum_index(df, period, price, "max")}


def _sq_lowest_index(df: pd.DataFrame, period: int = 14, price: int = 2, **_):
    return {"value": _extremum_index(df, period, price, "min")}


def _sq_qqe(df: pd.DataFrame, rsi_period: int = 14, sf: int = 5,
            wf: float = 4.236, **_):
    rsi_ma, level, rsi = _k.qqe(_close(df), int(rsi_period), int(sf), float(wf))
    return {"fast": rsi_ma, "slow": level, "rsi": rsi}


def _sq_wave_trend(df: pd.DataFrame, channel: int = 10, average: int = 21, **_):
    wt1, wt2 = _k.wave_trend(_high(df), _low(df), _close(df), int(channel),
                             int(average))
    return {"wt1": wt1, "wt2": wt2}


def _sq_stc(df: pd.DataFrame, schaff: int = 10, fast: int = 20, slow: int = 50, **_):
    return {"value": _k.stc(_close(df), int(schaff), int(fast), int(slow))}


def _sq_laguerre(df: pd.DataFrame, gamma: float = 0.7, **_):
    return {"value": _k.laguerre(_close(df), float(gamma))}


def _sq_reflex(df: pd.DataFrame, period: int = 24, **_):
    return {"value": _k.reflex(_close(df), int(period))}


def _sq_sr_percent_rank(df: pd.DataFrame, mode: int = 2, length: int = 120,
                        atr_period: int = 12, **_):
    h, l, c = _high(df), _low(df), _close(df)
    ln = max(1, int(length))
    atr = _atr_mt5(df, max(1, int(atr_period))) if int(mode) == 2 else np.zeros(len(c))
    return {"value": _k.sr_percent_rank(h, l, c, atr, ln, int(mode))}


def _sq_ulcer(df: pd.DataFrame, ui_mode: int = 1, period: int = 24, **_):
    return {"value": _k.ulcer(_close(df), int(period), int(ui_mode))}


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
    vals = _k.profile_block(
        h, l, o, c, vol, _PROFILE_CLOCK,
        np.asarray(bars, dtype=np.int64), int(rows), int(bin_mode),
        int(ticks_per_bin), float(tick), float(va_pct), int(hvn_count),
        float(hvn_thr), float(lvn_thr), bool(enable_lvn),
        float(start_time), float(end_time), int(ib_seconds))
    if vals[31] < 0.5:
        return None
    block = {key: float(vals[i]) for i, key in enumerate(_PROFILE_KEYS)}
    block["session_high"] = float(vals[29])
    block["session_low"] = float(vals[30])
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
    vals = _k.tpo_block(h, l, _PROFILE_CLOCK, np.asarray(bars, dtype=np.int64),
                        int(rows), int(bin_mode), int(ticks_per_bin), float(tick),
                        float(va_pct), int(bracket_secs), float(start_time),
                        float(end_time), int(ib_seconds))
    if vals[15] < 0.5:
        return None
    return {key: float(vals[i]) for i, key in enumerate(_TPO_KEYS)}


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
    tick = _tick_size(df, tick_size_override)
    for bars in groups:
        start = float(t[bars[0]])
        end = float(t[bars[-1]]) + 1.0
        blocks.append(_tpo_block(h, l, bars, int(profile_rows), int(bin_size_mode),
                                 int(ticks_per_bin), tick,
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

# ------------------------------------------------- ports added for the SQX set
def _sq_hull(df: pd.DataFrame, period: int = 20, divisor: float = 2.0,
             price: int = 1, **_):
    """SqHullMovingAverage: 2*WMA(n/divisor) - WMA(n), then WMA(sqrt n)."""
    full = max(2, int(period))
    div = float(divisor) if float(divisor) > 1.0 else 1.0
    half = max(1, int(full / div))
    sqrt_period = max(1, int(np.sqrt(full)))
    value = _k.hull(_price(df, price), full, half, sqrt_period)
    n = len(value)
    trend = np.zeros(n)
    if n > 1:
        delta = np.diff(value)
        valid = np.isfinite(delta)
        trend[1:] = np.where(valid, np.where(delta > 0, 1.0, np.where(delta < 0, 2.0, 0.0)), 0.0)
        # Carry the previous direction through flat or still-warming bars.
        seen = np.where(trend != 0.0, np.arange(n), 0)
        np.maximum.accumulate(seen, out=seen)
        trend = np.where(trend != 0.0, trend, trend[seen])
        trend[0] = 0.0
    return {"value": value, "trend": trend}


def _sq_wpr(df: pd.DataFrame, period: int = 14, **_):
    """SqWPR: Williams percent range with MQL5's partial windows."""
    return {"value": _k.wpr(_high(df), _low(df), _close(df), int(period))}


def _sq_kama(df: pd.DataFrame, period: int = 10, fast: int = 2, slow: int = 30,
             price: int = 2, **_):
    """SqKAMA: Kaufman adaptive MA (MQL5 default applied price is open)."""
    return {"value": _k.kama(_price(df, price), int(period), int(fast), int(slow))}


def _sq_ichimoku(df: pd.DataFrame, tenkan: int = 9, kijun: int = 26,
                 senkou: int = 52, **_):
    """SqIchimoku. Senkou spans are unshifted and Chikou is causal, so a spec can
    never read a future bar (the EA still calls the stock iCustom)."""
    tk, kj, sa, sb, ch = _k.ichimoku(_high(df), _low(df), _close(df),
                                     int(tenkan), int(kijun), int(senkou))
    return {"tenkan": tk, "kijun": kj, "span_a": sa, "span_b": sb,
            "chikou": ch}


_spec(
    id="SqHullMovingAverage", label="SQX Hull MA", category="Trend",
    description="Hull moving average: 2*WMA(n/2) - WMA(n), smoothed by WMA(sqrt n).",
    params=[("period", "Period", 20, 5, 100, 1, True, None),
            ("divisor", "Divisor", 2.0, 1.5, 4.0, 0.5, False, None),
            ("price", _PRICE_LABEL, 1, 1, 7, 1, True, None)],
    outputs=[("value", "Hull", "price"),
             ("trend", "Trend (0 none, 1 up, 2 down)", "level", [1, 2])],
    warmup=60, volume=False, fn=_sq_hull,
)
_spec(
    id="SqWPR", label="SQX Williams %R", category="Momentum",
    description="Williams percent range using MQL5's partial highest/lowest windows.",
    params=[("period", "Period", 14, 3, 40, 1, True, None)],
    outputs=[("value", "%R", "level", [-80, -50, -20])],
    warmup=40, volume=False, fn=_sq_wpr,
)
_spec(
    id="SqKAMA", label="SQX KAMA", category="Trend",
    description="Kaufman adaptive moving average over the efficiency ratio.",
    params=[("period", "AMA period", 10, 3, 50, 1, True, None),
            ("fast", "Fast EMA", 2, 1, 10, 1, True, None),
            ("slow", "Slow EMA", 30, 5, 60, 1, True, None),
            ("price", _PRICE_LABEL, 2, 1, 7, 1, True, None)],
    outputs=[("value", "KAMA", "price")],
    warmup=60, volume=False, fn=_sq_kama,
)
_spec(
    id="SqIchimoku", label="SQX Ichimoku", category="Trend",
    description="Ichimoku Kinko Hyo; Senkou spans unshifted and Chikou causal (no look-ahead).",
    params=[("tenkan", "Tenkan-sen", 9, 2, 20, 1, True, None),
            ("kijun", "Kijun-sen", 26, 5, 60, 1, True, None),
            ("senkou", "Senkou span B", 52, 10, 120, 1, True, None)],
    outputs=[("tenkan", "Tenkan-sen", "price"), ("kijun", "Kijun-sen", "price"),
             ("span_a", "Senkou span A", "price"),
             ("span_b", "Senkou span B", "price"),
             ("chikou", "Chikou span", "price")],
    warmup=120, volume=False, fn=_sq_ichimoku,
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
