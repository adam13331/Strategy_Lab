"""StrategyQuant MT5 custom indicators and selected MT5 built-in ports.

Each function mirrors the ``OnCalculate`` loop of its matching ``.mq5`` file in
``data/sq_source``.  Indicator ids are the MQL5 file names, and parameter order
follows the ``input`` declarations, because the EA exporter calls
``iCustom(_Symbol, _Period, "<id>", <params in order>)`` and expects the same
buffers.  The ``MT5*`` specs at the end of the registry cover the built-in
indicators SQX does not ship.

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
    # The MQL5 source reads the ATR through getIndicatorValue(), which applies
    # NormalizeDouble(value, 6).
    atr = np.array([round(float(v), 6) if np.isfinite(v) else np.nan
                    for v in atr], dtype=np.float64)
    return {"line": _k.supertrend(_high(df), _low(df), _close(df), atr,
                                  max(1, int(atr_period)), float(atr_mult))}


def _sq_gann_hilo(df: pd.DataFrame, period: int = 10, **_):
    h, l, c = _high(df), _low(df), _close(df)
    period = max(2, int(period))
    ma_high = _k.sma_mt5(np.ascontiguousarray(h), period)
    ma_low = _k.sma_mt5(np.ascontiguousarray(l), period)
    return {"line": _k.gann_hilo_line(h, l, c, ma_high, ma_low, period)}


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
    keys = np.asarray(keys)
    n = keys.shape[0]
    if n == 0:
        return []
    cuts = np.flatnonzero(keys[1:] != keys[:-1]) + 1
    bounds = np.concatenate((np.zeros(1, dtype=np.int64), cuts,
                             np.array([n], dtype=np.int64)))
    return [(int(bounds[i]), int(bounds[i + 1])) for i in range(bounds.shape[0] - 1)]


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


def _sq_pivots(df: pd.DataFrame, start_hour=8, start_minute=20,
               days_to_plot=0, ts=None, **_):
    """Floor pivots from the previous session that starts at HH:MM.

    ``DaysToPlot`` only limits how many days the MT5 indicator draws on the
    chart.  During a tester run the EA reads the indicator on every new signal
    bar, while the indicator is updated incrementally, so every bar sees the
    pivots of the session before it.  Reproducing the chart-side two-phase
    bulk calculation here would freeze the levels for older bars.
    """
    n = len(df)
    h, l, c = _high(df), _low(df), _close(df)
    t = _epoch(df, ts)
    offset = (int(start_hour) * 60 + int(start_minute)) * 60
    runs = _runs((t - offset) // _SECONDS_PER_DAY)
    keys = ("p", "r1", "r2", "r3", "s1", "s2", "s3")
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

    return {"value": _k.session_ohlc(o, h, l, c, sid, int(days_ago),
                                     int(price_type))}


def _sq_anchored_vwap(df: pd.DataFrame, session_type=1, std_dev_mult=1.0,
                      ts=None, **_):
    """Session-anchored VWAP with volume-weighted standard deviation bands."""
    h, l, c = _high(df), _low(df), _close(df)
    vol = _volume(df)
    t = _epoch(df, ts)
    runs = _runs(_period_keys(t, int(session_type)))
    starts = np.fromiter((s for s, _ in runs), dtype=np.int64, count=len(runs))
    ends = np.fromiter((e for _, e in runs), dtype=np.int64, count=len(runs))
    vwap, upper, lower = _k.anchored_vwap(h, l, c, vol, starts, ends,
                                          float(std_dev_mult))
    return {"vwap": vwap, "upper": upper, "lower": lower}


def _range_extremes(t: Array, from_time: str, to_time: str,
                    values: Array, use_max: bool) -> Array:
    """Literal SqHighestInRange / SqLowestInRange state machine.

    The MT5 source compares ``window_start`` with ``window_end``; with equal
    times (the defaults ``00:00``-``00:00``) the window never accumulates and
    the buffer stays at its last usable value (0).
    """
    def minutes(text: str) -> int:
        hh, _, mm = str(text).partition(":")
        return int(hh or 0) * 60 + int(mm or 0)

    return _k.range_in_range(np.ascontiguousarray(t, dtype=np.int64),
                             np.ascontiguousarray(values, dtype=np.float64),
                             minutes(from_time), minutes(to_time), bool(use_max))


def _sq_highest_in_range(df: pd.DataFrame, time_from="00:00", time_to="00:00",
                         ts=None, **_):
    t = _epoch(df, ts)
    return {"value": _range_extremes(t, time_from, time_to, _high(df), True)}


def _sq_lowest_in_range(df: pd.DataFrame, time_from="00:00", time_to="00:00",
                        ts=None, **_):
    t = _epoch(df, ts)
    return {"value": _range_extremes(t, time_from, time_to, _low(df), False)}


# ------------------------------------------------------- built-in MT5 ports
def _mt5_series(df: pd.DataFrame, values: Array) -> pd.Series:
    return pd.Series(values, index=df.index, dtype=float)


def _mt5_masked_ema(values: pd.Series, period: int) -> pd.Series:
    n = max(1, int(period))
    return values.ewm(span=n, adjust=False, min_periods=n).mean()


def _mt5_macd(df: pd.DataFrame, fast: int = 12, slow: int = 26,
              signal: int = 9, price: int = 1, **_):
    p = _mt5_series(df, _price(df, price))
    fast_n, slow_n = max(1, int(fast)), max(1, int(slow))
    sig_n = max(1, int(signal))
    line = _mt5_masked_ema(p, fast_n) - _mt5_masked_ema(p, slow_n)
    sig = line.rolling(sig_n, min_periods=sig_n).mean()
    return {"macd": line.to_numpy(float), "signal": sig.to_numpy(float),
            "hist": (line - sig).to_numpy(float)}


def _mt5_rsi(df: pd.DataFrame, period: int = 14, price: int = 1, **_):
    p = _price(df, price)
    n = len(p)
    out = np.full(n, np.nan)
    p_n = max(1, int(period))
    if n <= p_n:
        return {"rsi": out}
    diff = np.diff(p)
    up = np.where(diff > 0, diff, 0.0)
    dn = np.where(diff < 0, -diff, 0.0)
    avg_up = float(up[:p_n].sum()) / p_n
    avg_dn = float(dn[:p_n].sum()) / p_n

    def value(u: float, d: float) -> float:
        if d != 0.0:
            return 100.0 - 100.0 / (1.0 + u / d)
        return 100.0 if u != 0.0 else 50.0

    out[p_n] = value(avg_up, avg_dn)
    for i in range(p_n + 1, n):
        avg_up = (avg_up * (p_n - 1) + up[i - 1]) / p_n
        avg_dn = (avg_dn * (p_n - 1) + dn[i - 1]) / p_n
        out[i] = value(avg_up, avg_dn)
    return {"rsi": out}


def _mt5_bb(df: pd.DataFrame, period: int = 20, deviations: float = 2.0,
            price: int = 1, **_):
    p = _mt5_series(df, _price(df, price))
    p_n = max(2, int(period))
    dev = float(deviations)
    mid = p.rolling(p_n, min_periods=p_n).mean()
    sd = p.rolling(p_n, min_periods=p_n).std(ddof=0)
    up = mid + dev * sd
    lo = mid - dev * sd
    span = (up - lo).to_numpy(float)
    mid_v = mid.to_numpy(float)
    price_v = p.to_numpy(float)
    pctb = np.full(len(p), np.nan)
    width = np.full(len(p), np.nan)
    ok_span = np.isfinite(span) & (span != 0)
    pctb[ok_span] = (price_v[ok_span] - lo.to_numpy(float)[ok_span]) / span[ok_span]
    ok_mid = np.isfinite(mid_v) & (mid_v != 0)
    width[ok_mid] = span[ok_mid] / mid_v[ok_mid]
    return {"mid": mid_v, "upper": up.to_numpy(float),
            "lower": lo.to_numpy(float), "percent_b": pctb,
            "width_ratio": width}


def _mt5_mfi(df: pd.DataFrame, period: int = 14, **_):
    h, l, c, v = _high(df), _low(df), _close(df), _volume(df)
    n = len(c)
    p_n = max(1, int(period))
    tp = (h + l + c) / 3.0
    mf = tp * v
    prev = np.empty(n, dtype=float)
    if n:
        prev[0] = np.nan
        prev[1:] = tp[:-1]
    pos = np.where(tp > prev, mf, 0.0)
    neg = np.where(tp < prev, mf, 0.0)
    if n:
        pos[0] = np.nan
        neg[0] = np.nan
    sp = pd.Series(pos).rolling(p_n, min_periods=p_n).sum().to_numpy(float)
    sn = pd.Series(neg).rolling(p_n, min_periods=p_n).sum().to_numpy(float)
    out = np.full(n, np.nan)
    valid = np.isfinite(sp) & np.isfinite(sn)
    out[valid] = 100.0
    pos_flow = valid & (sn > 0)
    out[pos_flow] = 100.0 - 100.0 / (1.0 + sp[pos_flow] / sn[pos_flow])
    return {"mfi": out}


def _mt5_obv(df: pd.DataFrame, period: int = 20, **_):
    c, v = _close(df), _volume(df)
    n = len(c)
    p_n = max(1, int(period))
    obv = np.zeros(n, dtype=float)
    if n:
        obv[0] = v[0]
        for i in range(1, n):
            if c[i] > c[i - 1]:
                obv[i] = obv[i - 1] + v[i]
            elif c[i] < c[i - 1]:
                obv[i] = obv[i - 1] - v[i]
            else:
                obv[i] = obv[i - 1]
    denom = pd.Series(v).rolling(p_n, min_periods=p_n).sum().to_numpy(float)
    obv_s = pd.Series(obv)
    delta = (obv_s - obv_s.shift(p_n)).to_numpy(float)
    slope = np.full(n, np.nan)
    ok = np.isfinite(denom) & np.isfinite(delta) & (denom != 0)
    slope[ok] = delta[ok] / denom[ok]
    return {"obv": obv, "obv_slope": slope}


def _mt5_ao(df: pd.DataFrame, fast: int = 5, slow: int = 34, **_):
    hl2 = _mt5_series(df, (_high(df) + _low(df)) / 2.0)
    f_n, s_n = max(1, int(fast)), max(1, int(slow))
    ao = (hl2.rolling(f_n, min_periods=f_n).mean()
          - hl2.rolling(s_n, min_periods=s_n).mean())
    return {"ao": ao.to_numpy(float)}


def _mt5_ultimate(df: pd.DataFrame, p1: int = 7, p2: int = 14,
                  p3: int = 28, **_):
    h, l, c = _high(df), _low(df), _close(df)
    n = len(c)
    pc = np.empty(n, dtype=float)
    if n:
        pc[0] = np.nan
        pc[1:] = c[:-1]
    low_min = np.minimum(l, pc)
    high_max = np.maximum(h, pc)
    bp = c - low_min
    tr = high_max - low_min
    if n:
        bp[0] = np.nan
        tr[0] = np.nan

    def avg(period: int) -> np.ndarray:
        p_n = max(1, int(period))
        sb = pd.Series(bp).rolling(p_n, min_periods=p_n).sum()
        st = pd.Series(tr).rolling(p_n, min_periods=p_n).sum()
        ratio = sb / st.replace(0, np.nan)
        return ratio.to_numpy(float)

    a1, a2, a3 = avg(p1), avg(p2), avg(p3)
    return {"uo": 100.0 * (4.0 * a1 + 2.0 * a2 + a3) / 7.0}


def _mt5_demarker(df: pd.DataFrame, period: int = 14, **_):
    h, l = _high(df), _low(df)
    n = len(h)
    p_n = max(1, int(period))
    dmax = np.zeros(n, dtype=float)
    dmin = np.zeros(n, dtype=float)
    if n > 1:
        dmax[1:] = np.maximum(h[1:] - h[:-1], 0.0)
        dmin[1:] = np.maximum(l[:-1] - l[1:], 0.0)
    up = pd.Series(dmax).rolling(p_n, min_periods=p_n).mean().to_numpy(float)
    dn = pd.Series(dmin).rolling(p_n, min_periods=p_n).mean().to_numpy(float)
    out = np.full(n, np.nan)
    valid = np.isfinite(up) & np.isfinite(dn)
    denom = up + dn
    nz = valid & (denom != 0)
    out[nz] = up[nz] / denom[nz]
    out[valid & (denom == 0)] = 0.0
    return {"demarker": out}


def _mt5_trix(df: pd.DataFrame, period: int = 14, signal: int = 9,
              price: int = 1, **_):
    p = _mt5_series(df, _price(df, price))
    p_n, s_n = max(1, int(period)), max(1, int(signal))
    e1 = _mt5_masked_ema(p, p_n)
    e2 = _mt5_masked_ema(e1, p_n)
    e3 = _mt5_masked_ema(e2, p_n)
    prev = e3.shift(1)
    e3v = e3.to_numpy(float)
    pv = prev.to_numpy(float)
    trix = np.full(len(p), np.nan)
    ok = np.isfinite(e3v) & np.isfinite(pv) & (pv != 0)
    trix[ok] = 100.0 * (e3v[ok] - pv[ok]) / pv[ok]
    sig = pd.Series(trix).rolling(s_n, min_periods=s_n).mean().to_numpy(float)
    return {"trix": trix, "signal": sig}


def _mt5_alligator(df: pd.DataFrame, jaw: int = 13, teeth: int = 8,
                   lips: int = 5, price: int = 5, **_):
    p = _mt5_series(df, _price(df, price))

    def smma(period: int) -> Array:
        p_n = max(1, int(period))
        return p.ewm(alpha=1.0 / p_n, adjust=False,
                     min_periods=p_n).mean().to_numpy(float)

    return {"jaw": smma(jaw), "teeth": smma(teeth), "lips": smma(lips)}


def _mt5_donchian(df: pd.DataFrame, period: int = 20, **_):
    p_n = max(1, int(period))
    h = _mt5_series(df, _high(df))
    l = _mt5_series(df, _low(df))
    up = h.rolling(p_n, min_periods=p_n).max().shift(1).to_numpy(float)
    lo = l.rolling(p_n, min_periods=p_n).min().shift(1).to_numpy(float)
    return {"upper": up, "mid": (up + lo) / 2.0, "lower": lo}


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
             price: int = 1, **_):
    """SqKAMA: Kaufman adaptive MA on close, as the MQL5 source computes it."""
    return {"value": _k.kama(_price(df, price), int(period), int(fast), int(slow))}


def _sq_ichimoku(df: pd.DataFrame, tenkan: int = 9, kijun: int = 26,
                 senkou: int = 52, **_):
    """SqIchimoku. Senkou spans are unshifted; Chikou matches the MT5 source
    (close Kijun bars ahead, padded with the last close near the live edge)."""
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
            ("price", _PRICE_LABEL, 1, 1, 7, 1, True, None)],
    outputs=[("value", "KAMA", "price")],
    warmup=60, volume=False, fn=_sq_kama,
)
_spec(
    id="SqIchimoku", label="SQX Ichimoku", category="Trend",
    description="Ichimoku Kinko Hyo; Senkou spans unshifted; Chikou as in the MT5 indicator.",
    params=[("tenkan", "Tenkan-sen", 9, 2, 20, 1, True, None),
            ("kijun", "Kijun-sen", 26, 5, 60, 1, True, None),
            ("senkou", "Senkou span B", 52, 10, 120, 1, True, None)],
    outputs=[("tenkan", "Tenkan-sen", "price"), ("kijun", "Kijun-sen", "price"),
             ("span_a", "Senkou span A", "price"),
             ("span_b", "Senkou span B", "price"),
             ("chikou", "Chikou span", "price")],
    warmup=120, volume=False, fn=_sq_ichimoku,
)

# Built-in MetaTrader 5 indicators not covered by the SQX set.  Each has a
# matching self-contained .mq5 source in data/sq_source so exported EAs attach
# it with iCustom.
_spec(
    id="MT5MACD", label="MT5 MACD", category="Trend",
    description="MetaTrader 5 built-in MACD: EMA fast/slow line, SMA signal and histogram.",
    params=[("fast", "Fast EMA period", 12, 5, 30, 1, True, None),
            ("slow", "Slow EMA period", 26, 15, 60, 1, True, None),
            ("signal", "Signal SMA period", 9, 3, 20, 1, True, None),
            ("price", "Applied price", 1, 1, 7, 1, True, None)],
    outputs=[("macd", "MACD", "level", [0]),
             ("signal", "Signal", "level", [0]),
             ("hist", "Histogram", "level", [0])],
    warmup=120, volume=False, fn=_mt5_macd,
)
_spec(
    id="MT5RSI", label="MT5 RSI", category="Momentum",
    description="MetaTrader 5 built-in RSI with Wilder smoothing.",
    params=[("period", "Period", 14, 5, 40, 1, True, None),
            ("price", "Applied price", 1, 1, 7, 1, True, None)],
    outputs=[("rsi", "RSI", "level", [20, 30, 50, 70, 80])],
    warmup=100, volume=False, fn=_mt5_rsi,
)
_spec(
    id="MT5BB", label="MT5 Bollinger Bands", category="Volatility",
    description="MetaTrader 5 built-in Bollinger Bands with %B and band width.",
    params=[("period", "Period", 20, 5, 80, 1, True, None),
            ("deviations", "Deviations", 2.0, 1.0, 4.0, 0.25, False, None),
            ("price", "Applied price", 1, 1, 7, 1, True, None)],
    outputs=[("mid", "Middle", "price"),
             ("upper", "Upper", "price"),
             ("lower", "Lower", "price"),
             ("percent_b", "%B", "level", [0, 0.2, 0.5, 0.8, 1]),
             ("width_ratio", "Width ratio", "level", [0.02, 0.05, 0.1, 0.2])],
    warmup=120, volume=False, fn=_mt5_bb,
)
_spec(
    id="MT5MFI", label="MT5 MFI", category="Momentum",
    description="MetaTrader 5 built-in Money Flow Index (volume weighted RSI).",
    params=[("period", "Period", 14, 5, 40, 1, True, None)],
    outputs=[("mfi", "MFI", "level", [20, 50, 80])],
    warmup=100, volume=True, fn=_mt5_mfi,
)
_spec(
    id="MT5OBV", label="MT5 OBV", category="Volume",
    description="MetaTrader 5 built-in On Balance Volume plus its normalized slope.",
    params=[("period", "Slope period", 20, 5, 60, 1, True, None)],
    outputs=[("obv", "OBV", "level", [0]),
             ("obv_slope", "OBV slope", "level", [-0.1, 0, 0.1])],
    warmup=100, volume=True, fn=_mt5_obv,
)
_spec(
    id="MT5AO", label="MT5 Awesome Oscillator", category="Momentum",
    description="MetaTrader 5 built-in Awesome Oscillator on median price.",
    params=[("fast", "Fast period", 5, 2, 15, 1, True, None),
            ("slow", "Slow period", 34, 15, 80, 1, True, None)],
    outputs=[("ao", "AO", "level", [0])],
    warmup=120, volume=False, fn=_mt5_ao,
)
_spec(
    id="MT5Ultimate", label="MT5 Ultimate Oscillator", category="Momentum",
    description="MetaTrader 5 built-in Ultimate Oscillator on three horizons.",
    params=[("p1", "Fast period", 7, 2, 20, 1, True, None),
            ("p2", "Middle period", 14, 5, 40, 1, True, None),
            ("p3", "Slow period", 28, 10, 80, 1, True, None)],
    outputs=[("uo", "UO", "level", [30, 50, 70])],
    warmup=120, volume=False, fn=_mt5_ultimate,
)
_spec(
    id="MT5DeMarker", label="MT5 DeMarker", category="Momentum",
    description="MetaTrader 5 built-in DeMarker oscillator.",
    params=[("period", "Period", 14, 5, 40, 1, True, None)],
    outputs=[("demarker", "DeMarker", "level", [0.3, 0.5, 0.7])],
    warmup=100, volume=False, fn=_mt5_demarker,
)
_spec(
    id="MT5TRIX", label="MT5 TRIX", category="Momentum",
    description="MetaTrader 5 built-in TRIX triple smooth rate of change and signal.",
    params=[("period", "EMA period", 14, 3, 50, 1, True, None),
            ("signal", "Signal period", 9, 2, 30, 1, True, None),
            ("price", "Applied price", 1, 1, 7, 1, True, None)],
    outputs=[("trix", "TRIX", "level", [-0.2, 0, 0.2]),
             ("signal", "Signal", "level", [-0.2, 0, 0.2])],
    warmup=150, volume=False, fn=_mt5_trix,
)
_spec(
    id="MT5Alligator", label="MT5 Alligator", category="Trend",
    description="MetaTrader 5 built-in Alligator: jaw, teeth and lips SMMA lines (unshifted).",
    params=[("jaw", "Jaw period", 13, 5, 40, 1, True, None),
            ("teeth", "Teeth period", 8, 3, 30, 1, True, None),
            ("lips", "Lips period", 5, 2, 20, 1, True, None),
            ("price", "Applied price", 5, 1, 7, 1, True, None)],
    outputs=[("jaw", "Jaw", "price"), ("teeth", "Teeth", "price"),
             ("lips", "Lips", "price")],
    warmup=120, volume=False, fn=_mt5_alligator,
)
_spec(
    id="MT5Donchian", label="MT5 Donchian Channel", category="Volatility",
    description="Donchian channel of the previous N bars, for breakout rules.",
    params=[("period", "Period", 20, 5, 100, 1, True, None)],
    outputs=[("upper", "Upper", "price"), ("mid", "Middle", "price"),
             ("lower", "Lower", "price")],
    warmup=120, volume=False, fn=_mt5_donchian,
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
