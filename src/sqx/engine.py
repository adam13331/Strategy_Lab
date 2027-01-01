from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np
import pandas as pd
import threading
from numba import njit

from . import conditions, indicators
from .instruments import infer, parse_market_hours
from .bars import BARS
from .settings import TF_SECONDS
from .store import store
from .strategy import exit_conditions

try:
    import sqx_core as _sqx_core
    _HAS_RUST = True
except Exception:  # noqa: BLE001
    _sqx_core = None
    _HAS_RUST = False

PIP_SIZE = {"JPY": 0.01}


def get_instrument(symbol: str) -> dict[str, Any]:
    """Stored contract economics, falling back to inferred defaults."""
    try:
        rec = store.instrument(symbol)
    except Exception:  # noqa: BLE001 - metadata must never block a backtest
        rec = None
    return rec or infer(symbol)


def pip_size(symbol: str) -> float:
    return float(get_instrument(symbol)["pip_size"])


def contract_size(symbol: str) -> float:
    return float(get_instrument(symbol)["contract_size"])


# --------------------------------------------------------------------- context
@dataclass
class Context:
    symbol: str
    timeframe: str
    tf_seconds: int
    tf_df: pd.DataFrame
    tf_ts: np.ndarray
    tf_close_ts: np.ndarray
    tf_to_m1: np.ndarray
    m1_prev_tf: np.ndarray
    m1_ts: np.ndarray
    m1_open: np.ndarray
    m1_high: np.ndarray
    m1_low: np.ndarray
    m1_close: np.ndarray
    m1_day_id: np.ndarray
    m1_spread: np.ndarray
    day_ts: np.ndarray
    entry_ok: np.ndarray
    force_close: np.ndarray
    split_idx: int
    split_day: int
    start_ts: int
    end_ts: int
    m1_tf_idx: np.ndarray


def _secs(index: pd.Series | pd.DatetimeIndex) -> np.ndarray:
    # Parquet timestamps may come back at microsecond resolution; normalize
    # to whole epoch seconds explicitly instead of assuming nanoseconds.
    s = pd.to_datetime(index).astype("datetime64[s]")
    return s.astype("int64").to_numpy(dtype=np.int64)


# Fill qualities that simulate on the signal bars instead of the M1 series.
BASE_PRECISIONS = {"base", "signal", "signal_bars", "bar", "timeframe"}


def execution_timeframe(signal_timeframe: str, precision: str | None = None) -> str:
    """Timeframe the backtest fills on for a given fill quality.

    ``m1_ohlc`` (the default, and the only fill quality the UI offers) simulates
    every fill, stop, target and trailing step on the 1-minute bars between two
    signal closes -- the same grid MT5's "1 minute OHLC" model trades on.
    ``base`` simulates on the signal bars themselves, which is faster but can
    only fill at a signal-bar close.
    """
    quality = str(precision or "m1_ohlc").strip().lower()
    if quality in BASE_PRECISIONS:
        return signal_timeframe.upper()
    return "M1"


def _market_open_mask(base_ts: np.ndarray, schedule: Any) -> np.ndarray:
    """Bars whose weekday/time falls inside the instrument's market hours."""
    spans_by_day = parse_market_hours(schedule)
    n = len(base_ts)
    allowed = np.zeros(n, dtype=bool)
    if not spans_by_day:
        return allowed
    weekdays = ((base_ts // 86400) + 3) % 7
    minutes = ((base_ts % 86400) // 60).astype(np.int64)
    for day, spans in spans_by_day.items():
        day_mask = weekdays == day
        if not day_mask.any():
            continue
        for start, end in spans:
            allowed |= day_mask & (minutes >= start) & (minutes <= end)
    return allowed


def load_context(symbol: str, timeframe: str, oos_pct: int,
                 session: dict[str, Any],
                 execution_timeframe: str = "M1",
                 purge_days: int = 0) -> Context:
    tf = timeframe.upper()
    base_tf = execution_timeframe.upper()
    if not BARS.exists(symbol, tf):
        raise FileNotFoundError(f"Missing {symbol} {tf} bars. Resample the data first.")
    tdf = BARS.read(symbol, tf)
    tdf["ts"] = pd.to_datetime(tdf["ts"])
    tdf = tdf.sort_values("ts").reset_index(drop=True)
    tf_ts = _secs(tdf["ts"])
    tf_df = tdf[["open", "high", "low", "close", "volume"]].astype(float).reset_index(drop=True)
    tf_seconds = TF_SECONDS[tf]
    tf_close_ts = tf_ts + tf_seconds

    if not BARS.exists(symbol, base_tf):
        raise FileNotFoundError(
            f"Missing {symbol} {base_tf} bars. Resample the data first.")
    bdf = BARS.read(symbol, base_tf)
    bdf["ts"] = pd.to_datetime(bdf["ts"])
    bdf = bdf.sort_values("ts").reset_index(drop=True)
    base_ts = _secs(bdf["ts"])
    base_open = bdf["open"].to_numpy(dtype=np.float64)
    base_high = bdf["high"].to_numpy(dtype=np.float64)
    base_low = bdf["low"].to_numpy(dtype=np.float64)
    base_close = bdf["close"].to_numpy(dtype=np.float64)
    n_base = len(base_ts)

    start_h = int(session.get("start_hour", 0))
    end_h = int(session.get("end_hour", 23))
    days_list = sorted(int(d) for d in session.get("days", [0, 1, 2, 3, 4]))
    close_at_end = bool(session.get("close_at_end", True))

    if _HAS_RUST:
        (tf_to_base, base_prev_tf, day_id_arr, day_ts_arr, entry_ok_arr,
         force_close_arr, split_idx, split_day, base_tf_idx_arr, start_ts,
         end_ts) = _sqx_core.build_context(
            np.asarray(tf_ts, dtype=np.int64),
            np.asarray(tf_close_ts, dtype=np.int64),
            int(tf_seconds),
            np.asarray(base_ts, dtype=np.int64),
            start_h, end_h, days_list, close_at_end, int(oos_pct))
        tf_to_base = np.asarray(tf_to_base, dtype=np.int64)
        base_prev_tf = np.asarray(base_prev_tf, dtype=np.int64)
        day_id = np.asarray(day_id_arr, dtype=np.int64)
        day_ts = np.asarray(day_ts_arr, dtype=np.int64)
        entry_ok = np.asarray(entry_ok_arr, dtype=np.uint8)
        force_close = np.asarray(force_close_arr, dtype=np.uint8)
        split_idx = int(split_idx)
        split_day = int(split_day)
        base_tf_idx = np.asarray(base_tf_idx_arr, dtype=np.int64)
        start_ts = int(start_ts)
        end_ts = int(end_ts)
    else:
        tf_to_base = np.searchsorted(base_ts, tf_close_ts, side="left").astype(np.int64)
        prev = np.searchsorted(tf_close_ts, base_ts, side="right") - 1
        # Bars before the first completed signal-TF bar have no completed ATR
        # yet; map them to -1 so _atr_m1 yields 0 instead of borrowing the
        # (not-yet-closed) first bar's ATR (which would be lookahead).
        prev[prev < 0] = -1
        base_prev_tf = prev.astype(np.int64)

        day_int = base_ts // 86400
        day_vals, day_id = np.unique(day_int, return_inverse=True)
        day_ts = day_vals.astype(np.int64) * 86400

        hours = ((base_ts % 86400) // 3600).astype(np.int64)
        minutes = ((base_ts % 3600) // 60).astype(np.int64)
        weekdays = ((day_int + 3) % 7).astype(np.int64)  # 0 = Monday
        days = set(days_list)
        day_ok = np.isin(weekdays, np.array(sorted(days), dtype=np.int64))
        if start_h == end_h:
            hour_ok = np.ones(n_base, dtype=bool)
        elif start_h < end_h:
            hour_ok = (hours >= start_h) & (hours < end_h)
        else:
            hour_ok = (hours >= start_h) | (hours < end_h)
        entry_ok = (day_ok & hour_ok).astype(np.uint8)
        entry_ok[-1] = 0

        force_close = np.zeros(n_base, dtype=np.uint8)
        if close_at_end and start_h != end_h:
            force_close = (((hours == end_h) & (minutes == 0)) & day_ok).astype(np.uint8)

        start_ts = int(base_ts[0])
        end_ts = int(base_ts[-1])
        split_ts = start_ts + int((end_ts - start_ts) * (1 - oos_pct / 100.0))
        split_idx = int(np.searchsorted(base_ts, split_ts, side="left"))
        split_idx = max(1, min(split_idx, n_base - 2))
        split_day = int(day_id[split_idx])
        force_close[split_idx] = 1
        embargo_start = int(np.searchsorted(base_ts, base_ts[split_idx] - tf_seconds, side="left"))
        entry_ok[embargo_start:split_idx] = 0
        entry_ok[split_idx] = 0

        base_tf_idx = np.searchsorted(tf_ts, base_ts, side="right") - 1
        base_tf_idx = np.clip(base_tf_idx, 0, max(0, len(tf_ts) - 1)).astype(np.int64)

    # ``purge_days`` blanks entries in the last days before OOS: the no-trade
    # gap that keeps the in-sample/out-of-sample boundary from leaking.
    if purge_days > 0:
        purge_start = int(np.searchsorted(
            base_ts, base_ts[split_idx] - int(purge_days) * 86400, side="left"))
        purge_start = max(0, min(purge_start, split_idx))
        entry_ok[purge_start:split_idx] = 0

    # Broker trading sessions stored on the instrument: bars outside the
    # market hours cannot open a trade (MT5 rejects such orders as "market
    # closed").  A missing schedule means no restriction.
    hours = get_instrument(symbol).get("market_hours")
    if hours is not None:
        entry_ok = entry_ok.copy()
        entry_ok[~_market_open_mask(base_ts, hours)] = 0

    return Context(
        symbol=symbol, timeframe=tf, tf_seconds=tf_seconds, tf_df=tf_df,
        tf_ts=tf_ts, tf_close_ts=tf_close_ts, tf_to_m1=tf_to_base,
        m1_prev_tf=base_prev_tf, m1_ts=base_ts, m1_open=base_open, m1_high=base_high,
        m1_low=base_low, m1_close=base_close, m1_day_id=day_id.astype(np.int64),
        m1_spread=bdf["spread"].to_numpy(dtype=np.float64) if "spread" in bdf.columns else np.full(len(base_ts), 0.0),
        day_ts=day_ts, entry_ok=entry_ok, force_close=force_close,
        split_idx=split_idx, split_day=split_day, start_ts=start_ts, end_ts=end_ts,
        m1_tf_idx=base_tf_idx,
    )


# ----------------------------------------------------------- condition mask cache
# Caches the boolean condition mask for a (indicator, params, output, operator,
# operand) over a given dataframe, so repeated strategies sharing a condition
# skip the operator evaluation. Bounded: masks are one bool per bar, so an
# unbounded map grew without limit on long runs.
from collections import OrderedDict as _OrderedDict

_COND_MASK_CACHE: "_OrderedDict[tuple, np.ndarray]" = _OrderedDict()
_COND_MASK_MAX = 8192
_COND_MASK_LOCK = threading.Lock()


def _df_fingerprint(df: pd.DataFrame, ts=None) -> tuple:
    """Content fingerprint of a bar frame, cheap enough for a per-condition key.

    The frame id is not used: ids are recycled by the allocator, so a stale key
    could resolve to a different frame. Length plus sampled closes and the
    timestamp range identify the data without hashing every bar.
    """
    n = len(df)
    if not n:
        return (0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0)
    close = df["close"].to_numpy(dtype=np.float64, copy=False)
    last = n - 1
    fp = (n, float(close[0]), float(close[last // 4]), float(close[last // 2]),
          float(close[(3 * last) // 4]), float(close[last]))
    tsp = (len(ts) if ts is not None else 0,
           int(ts[0]) if (ts is not None and len(ts)) else 0,
           int(ts[-1]) if (ts is not None and len(ts)) else 0)
    return fp + tsp


def _store_cond_mask(key: tuple, res: np.ndarray) -> None:
    with _COND_MASK_LOCK:
        _COND_MASK_CACHE[key] = res
        _COND_MASK_CACHE.move_to_end(key)
        while len(_COND_MASK_CACHE) > _COND_MASK_MAX:
            _COND_MASK_CACHE.popitem(last=False)


def _cond_key(c: dict[str, Any], df: pd.DataFrame, ts=None) -> tuple:
    """Identity of a condition's mask, whatever schema the spec uses.

    Built from the normalised condition, so a v2 rule and its v1 equivalent
    produce the same mask; ``shift`` is part of the key because the indicator
    arrays do not change with it but the mask does, and a missing shift would
    silently reuse the unshifted mask of an earlier candidate.
    """
    return conditions.normalize(c).key() + (_df_fingerprint(df, ts),)


def _shift_series(a: np.ndarray, shift: int) -> np.ndarray:
    """``a`` read ``shift`` bars later; NaN where the history does not reach."""
    if shift <= 0:
        return a
    out = np.full(a.shape, np.nan, dtype=np.float64)
    if shift < len(a):
        out[shift:] = a[:-shift]
    return out


def _series_values(name: str, df: pd.DataFrame, ts=None) -> np.ndarray:
    """A price-series block's value on every signal bar."""
    if name in ("daily_high", "daily_low", "weekly_high", "weekly_low"):
        return _bucket_values(name, df, ts)
    if name == "hl2":
        return ((df["high"].to_numpy(dtype=np.float64)
                 + df["low"].to_numpy(dtype=np.float64)) / 2.0)
    if name in df.columns:
        return df[name].to_numpy(dtype=np.float64)
    raise ValueError(f"Unknown price series: {name!r}")


def _bucket_values(name: str, df: pd.DataFrame, ts=None) -> np.ndarray:
    """Previous completed daily/weekly bar's high or low, carried forward.

    MT5 reads ``iHigh(_Symbol, PERIOD_D1, 1)`` -- the last *closed* day -- so a
    bar inside day D must see D-1.  Using the bucket the bar itself belongs to
    would be lookahead.
    """
    n = len(df)
    if not n:
        return np.zeros(0, dtype=np.float64)
    stamps = (np.asarray(ts, dtype=np.int64) if ts is not None
              else np.arange(n, dtype=np.int64))
    weekly = name.startswith("weekly")
    span = 7 * 86400 if weekly else 86400
    # 1970-01-01 was a Thursday: +3 days moves the weekly boundary to Monday.
    buckets = (stamps + (3 * 86400 if weekly else 0)) // span
    _, inv = np.unique(buckets, return_inverse=True)
    high = name.endswith("high")
    values = df["high" if high else "low"].to_numpy(dtype=np.float64)
    values = np.nan_to_num(values, nan=(-np.inf if high else np.inf))
    agg = np.full(int(inv.max()) + 1, -np.inf if high else np.inf,
                  dtype=np.float64)
    if high:
        np.maximum.at(agg, inv, values)
    else:
        np.minimum.at(agg, inv, values)
    agg[~np.isfinite(agg)] = np.nan
    prev = np.full_like(agg, np.nan)
    prev[1:] = agg[:-1]
    return prev[inv]


def _ref_values(ref: conditions.Ref, cache: IndicatorCache,
                ctx: Context) -> np.ndarray:
    """One block output, already lagged by the ref's own shift."""
    arr = cache.get(ref.block, ref.params, ctx.tf_df, ts=ctx.tf_ts)[ref.output]
    a = np.asarray(arr, dtype=np.float64)
    return _shift_series(a, ref.shift) if ref.shift else a


def _compare(a: np.ndarray, b: np.ndarray, op: str) -> np.ndarray:
    if op == "gt":
        sig = a > b
    elif op in ("ge", "gte"):
        sig = a >= b
    elif op == "lt":
        sig = a < b
    elif op in ("le", "lte"):
        sig = a <= b
    elif op == "cross_above":
        sig = np.zeros(len(a), dtype=bool)
        sig[1:] = (a[1:] > b[1:]) & (a[:-1] <= b[:-1])
    elif op == "cross_below":
        sig = np.zeros(len(a), dtype=bool)
        sig[1:] = (a[1:] < b[1:]) & (a[:-1] >= b[:-1])
    else:
        sig = np.zeros(len(a), dtype=bool)
    return sig & np.isfinite(a) & np.isfinite(b)


def _time_mask(cond: conditions.Condition, ctx: Context) -> np.ndarray:
    """Bool mask for a BarHourIs / BarDayOfWeekIs / BarMonthIs block."""
    ts = np.asarray(ctx.tf_ts, dtype=np.int64)
    n = len(ts)
    if not n:
        return np.zeros(0, dtype=bool)
    if cond.time_block == "BarHourIs":
        values = (ts % 86400) // 3600
    elif cond.time_block == "BarDayOfWeekIs":
        values = ((ts // 86400) + 3) % 7      # 0 = Monday, as Session.days
    elif cond.time_block == "BarMonthIs":
        values = np.asarray(pd.to_datetime(ts, unit="s").month, dtype=np.int64)
    else:
        return np.zeros(n, dtype=bool)
    mask = values == int(cond.time_value or 0)
    shift = int(cond.shift or 0)
    if shift:
        lagged = np.zeros(n, dtype=bool)
        if shift < n:
            lagged[shift:] = mask[:n - shift]
        mask = lagged
    return mask


def _eval_condition(c: dict[str, Any], cache: IndicatorCache,
                    ctx: Context) -> np.ndarray:
    cond = conditions.normalize(c)
    key = cond.key() + (_df_fingerprint(ctx.tf_df, ctx.tf_ts),)
    with _COND_MASK_LOCK:
        cached = _COND_MASK_CACHE.get(key)
        if cached is not None and len(cached) == len(ctx.tf_df):
            _COND_MASK_CACHE.move_to_end(key)
    if cached is not None and len(cached) == len(ctx.tf_df):
        return cached.copy()
    if cond.time_block:
        res = _time_mask(cond, ctx)
    else:
        a = _ref_values(cond.lhs, cache, ctx)
        if cond.op == "is_true":
            res = np.nan_to_num(a, nan=0.0) > 0.5
        elif cond.kind == "level":
            b = np.full(len(a), float(cond.level if cond.level is not None else 0.0),
                        dtype=np.float64)
            res = _compare(a, b, cond.op)
        elif cond.kind == "series":
            b = _series_values(cond.series or "close", ctx.tf_df, ctx.tf_ts)
            res = _compare(a, b, cond.op)
        elif cond.kind == "ref":
            res = _compare(a, _ref_values(cond.rhs, cache, ctx), cond.op)
        else:
            res = np.zeros(len(a), dtype=bool)
    _store_cond_mask(key, res)
    return res.copy()

# --------------------------------------------------------------- indicator cache
# Process-wide, thread-safe indicator cache. Shared across all attempts/runs so
# identical (indicator, params, dataframe) computations are never repeated.
from collections import OrderedDict
_GLOBAL_INDICATOR_CACHE: "OrderedDict[tuple, dict[str, np.ndarray]]" = OrderedDict()
_GLOBAL_CACHE_HITS = 0
_GLOBAL_CACHE_MISSES = 0
_GLOBAL_INDICATOR_LOCK = threading.Lock()
_GLOBAL_INDICATOR_BYTES = 0
_CACHE_BUDGET_STATE: dict[str, float] = {"at": 0.0, "budget": 0.0}


def _cache_budget() -> int:
    """Indicator-cache byte budget from runtime settings (reloaded ~2s)."""
    import time
    from .runtime import load_runtime
    now = time.monotonic()
    if now - _CACHE_BUDGET_STATE["at"] > 2.0:
        try:
            _CACHE_BUDGET_STATE["budget"] = float(load_runtime().cache_budget_bytes())
        except Exception:  # noqa: BLE001
            _CACHE_BUDGET_STATE["budget"] = 768.0 * 1024 * 1024
        _CACHE_BUDGET_STATE["at"] = now
    return int(_CACHE_BUDGET_STATE["budget"])


def _entry_bytes(val: dict[str, np.ndarray]) -> int:
    total = 0
    for arr in val.values():
        try:
            total += arr.nbytes
        except AttributeError:
            pass
    return total


def clear_indicator_cache() -> int:
    """Drop all cached indicator arrays. Returns bytes released."""
    global _GLOBAL_INDICATOR_BYTES
    with _GLOBAL_INDICATOR_LOCK:
        freed = _GLOBAL_INDICATOR_BYTES
        _GLOBAL_INDICATOR_CACHE.clear()
        _GLOBAL_INDICATOR_BYTES = 0
    return freed


def indicator_cache_stats() -> dict[str, int]:
    with _GLOBAL_INDICATOR_LOCK:
        return {"entries": len(_GLOBAL_INDICATOR_CACHE),
                "bytes": _GLOBAL_INDICATOR_BYTES,
                "budget": _cache_budget(),
                "hits": _GLOBAL_CACHE_HITS,
                "misses": _GLOBAL_CACHE_MISSES}


def _store_cached(key: tuple, val: dict[str, np.ndarray]) -> None:
    """Insert an entry and evict oldest until under the RAM budget.

    When the cache has reached its maximum allowed size it is released (oldest
    entries first, and the whole cache if a single entry cannot fit) so memory
    never grows beyond the configured budget without an explicit clear.
    """
    global _GLOBAL_INDICATOR_BYTES
    size = _entry_bytes(val)
    budget = _cache_budget()
    with _GLOBAL_INDICATOR_LOCK:
        old = _GLOBAL_INDICATOR_CACHE.get(key)
        if old is not None:
            _GLOBAL_INDICATOR_BYTES -= _entry_bytes(old)
            # remove the stale slot so the byte counter stays consistent even
            # when the new value is not stored below
            try:
                del _GLOBAL_INDICATOR_CACHE[key]
            except KeyError:
                pass
        # An entry that cannot fit on its own cannot be cached without
        # exceeding the maximum allowed size; drop it (and keep the cache
        # within budget) instead of letting memory grow past the limit.
        if size > budget:
            if size > budget and len(_GLOBAL_INDICATOR_CACHE) > 0:
                # release the whole cache to make room for future, smaller entries
                _GLOBAL_INDICATOR_CACHE.clear()
                _GLOBAL_INDICATOR_BYTES = 0
            return
        _GLOBAL_INDICATOR_CACHE[key] = val
        _GLOBAL_INDICATOR_CACHE.move_to_end(key)
        _GLOBAL_INDICATOR_BYTES += size
        # Release oldest entries until we are back under the maximum allowed.
        while _GLOBAL_INDICATOR_BYTES > budget and len(_GLOBAL_INDICATOR_CACHE) > 1:
            victim, evicted = _GLOBAL_INDICATOR_CACHE.popitem(last=False)
            _GLOBAL_INDICATOR_BYTES -= _entry_bytes(evicted)


def _indicator_key(ind_id: str, params: dict[str, Any], df: pd.DataFrame, ts=None):
    return (ind_id, tuple(sorted(
        (k, float(v) if isinstance(v, (int, float)) and not isinstance(v, bool)
         else str(v))
        for k, v in params.items())), _df_fingerprint(df, ts))


class IndicatorCache:
    """Handle on the process-wide indicator cache.

    The results live in a module-level LRU (see ``_GLOBAL_INDICATOR_CACHE``);
    an instance carries no state, so constructing one per backtest is cheap and
    does not start a fresh cache. The old ``limit`` argument was never read.
    """

    def get(self, ind_id: str, params: dict[str, Any], df: pd.DataFrame,
            ts=None):
        global _GLOBAL_CACHE_HITS, _GLOBAL_CACHE_MISSES
        key = _indicator_key(ind_id, params, df, ts)
        with _GLOBAL_INDICATOR_LOCK:
            val = _GLOBAL_INDICATOR_CACHE.get(key)
            if val is not None:
                _GLOBAL_INDICATOR_CACHE.move_to_end(key)
                _GLOBAL_CACHE_HITS += 1
            else:
                _GLOBAL_CACHE_MISSES += 1
        if val is None:
            val = indicators.compute(ind_id, df, params, ts=ts)
            _store_cached(key, val)
        return val


def build_tf_signal(conditions: list[dict[str, Any]], cache: IndicatorCache,
                    ctx: Context) -> np.ndarray:
    n = len(ctx.tf_df)
    if not conditions:
        return np.zeros(n, dtype=bool)
    sig = np.ones(n, dtype=bool)
    for c in conditions:
        sig &= _eval_condition(c, cache, ctx)
    return sig


def _to_m1(tf_sig: np.ndarray, ctx: Context) -> np.ndarray:
    """Place each signal bar's flag on the base bar that signal bar closes into.

    ``tf_to_m1`` is strictly increasing, so every signal bar maps to one base
    bar: this is a scatter, not a reduction.  ``np.maximum.at`` (a ufunc with
    ``at``) did the same job but walks the whole 4M-element array in Python
    callbacks, which is why it was one of the slowest lines in an attempt.
    """
    out = np.zeros(len(ctx.m1_ts), dtype=np.uint8)
    idx = ctx.tf_to_m1
    valid = (idx >= 0) & (idx < len(out))
    tgt = idx[valid]
    sig = tf_sig[valid]
    if tgt.size and np.any(tgt[1:] == tgt[:-1]):
        # A gap can land two signal bars on one base bar; keep the OR (a plain
        # scatter would let the later False erase the earlier True).
        np.maximum.at(out, tgt, sig.astype(np.uint8))
    else:
        out[tgt] = sig
    return out


# Gathered ATR maps kept per context: 33 MB each, and a run only ever samples
# a few periods, so a small LRU removes almost every per-attempt gather.
_ATR_MEMO_MAX = 6

# Stand-in series for a disabled policy: the kernel guards the read.
_NO_M1 = np.zeros(0, dtype=np.float64)


def _m1_index(ctx: Context) -> tuple[np.ndarray, np.ndarray | None]:
    """``m1_prev_tf`` clamped into the TF frame, plus the leading -1 mask.

    The mapping depends only on the bars, never on the strategy, so it is
    sanitised once per context instead of once per policy per attempt.
    """
    cached = getattr(ctx, "_m1_prev_safe", None)
    if cached is not None:
        return cached
    idx = np.asarray(ctx.m1_prev_tf, dtype=np.int64)
    before = idx < 0
    safe = np.clip(np.where(before, 0, idx), 0, max(0, len(ctx.tf_df) - 1))
    cached = (safe, before if before.any() else None)
    ctx._m1_prev_safe = cached
    return cached


def _atr_m1(period: int, cache: IndicatorCache, ctx: Context) -> np.ndarray:
    """Signal-frame ATR gathered onto the base bars it applies to.

    The old version masked the 4M-element index, clipped the copy, gathered,
    then ran two full-frame ``nan_to_num`` passes and an ``astype`` -- four
    32 MB temporaries per policy.  Cleaning the small TF array first and doing
    one gather produces bit-identical values.
    """
    # A run samples ATR periods from a handful of values, so the gathered map
    # for a period is reused by every later attempt that picks it again.  The
    # arrays are read-only for callers (they multiply into a new array).
    memo = getattr(ctx, "_atr_m1_memo", None)
    if memo is None:
        memo = ctx._atr_m1_memo = {}
    cached = memo.pop(period, None)
    if cached is not None:
        memo[period] = cached          # LRU: freshly used goes to the end
        return cached

    atr = cache.get("SqATR", {"period": period}, ctx.tf_df)["atr"]
    atr = np.nan_to_num(np.asarray(atr, dtype=np.float64), nan=0.0,
                        posinf=0.0, neginf=0.0)
    safe, before = _m1_index(ctx)
    out = atr[safe]
    if before is not None:
        out[before] = 0.0
    out.flags.writeable = False
    memo[period] = out
    while len(memo) > _ATR_MEMO_MAX:
        memo.pop(next(iter(memo)))
    return out


# -------------------------------------------------------------------- simulation
@njit(cache=True, nogil=True)
def _simulate(
    op, hi, lo, cl, day_id, n_days,
    entry_long, entry_short, exit_long, exit_short,
    entry_ok, trade_ok, force_close, swap_factor, split_idx,
    sl_atr, tp_atr, trail_atr,
    sl_mode, sl_fixed, tp_mode, tp_fixed, trail_mode,
    lots, sizing_mode, sizing_value, leverage, contract, pip, inverse_quote,
    spread_arr, slippage, commission, swap_long, swap_short,
    opposite_reverse, max_bars, cooldown_bars, balance,
    daily_eq, t_entry_i, t_exit_i, t_side, t_entry_px, t_exit_px,
    t_pnl, t_reason,
    skip_entry, skip_exit, random_close,
    order_types, order_dists, order_expiry,
    gap_fill,
    lot_step, min_lot, free_margin_pct,
):
    n = cl.shape[0]
    eq = balance
    peak = balance
    maxdd = 0.0
    pos = 0
    entry_px = 0.0
    entry_i = 0
    lots_cur = 0.0
    sl = 0.0
    tp = 0.0
    trail = 0.0
    trade_n = 0
    cooldown_until = -1
    swap_acc = 0.0
    pending_exit = 0
    max_trades = t_pnl.shape[0]
    n_orders = order_types.shape[0]
    pending_side = np.zeros(n_orders, dtype=np.int64)
    pending_px = np.zeros(n_orders, dtype=np.float64)
    pending_until = np.zeros(n_orders, dtype=np.int64)
    has_pending = False

    for d in range(n_days):
        daily_eq[d] = balance

    for i in range(n):
        # overnight swap charge on the first bar of a new trading day
        if pos != 0 and swap_factor[i] != 0 and i > entry_i:
            sw = (swap_long if pos == 1 else swap_short) * swap_factor[i] * lots_cur
            eq += sw
            swap_acc += sw

        # First tick of the bar: fill an exit blocked by a closed session,
        # otherwise let a broker-side stop or target touched by the open tick
        # execute before the EA handles the new bar's signal exits.  The MT5
        # 1 minute OHLC tester fills such a stop at its level, not at the open.
        early_reason = 0
        early_px = 0.0
        if pos != 0 and pending_exit != 0 and trade_ok[i] == 1:
            early_reason = pending_exit
            early_px = (op[i] - slippage if pos == 1 else
                        op[i] + spread_arr[i] + slippage)
        if early_reason == 0 and pos != 0 and trade_ok[i] == 1:
            stop_lvl = 0.0
            stop_rsn = 0
            if pos == 1:
                if (trail_mode != 0 and i > entry_i and trail > 0.0
                        and (sl_mode == 0 or trail > sl)):
                    stop_lvl = trail
                    stop_rsn = 3
                elif sl_mode != 0:
                    stop_lvl = sl
                    stop_rsn = 1
                px_open = op[i] - slippage
                if stop_rsn != 0 and px_open <= stop_lvl:
                    early_px = px_open if gap_fill == 1 else stop_lvl
                    early_reason = stop_rsn
                elif tp_mode != 0 and px_open >= tp:
                    early_px = tp
                    early_reason = 2
            else:
                if (trail_mode != 0 and i > entry_i and trail > 0.0
                        and (sl_mode == 0 or trail < sl)):
                    stop_lvl = trail
                    stop_rsn = 3
                elif sl_mode != 0:
                    stop_lvl = sl
                    stop_rsn = 1
                px_open = op[i] + spread_arr[i] + slippage
                if stop_rsn != 0 and px_open >= stop_lvl:
                    early_px = px_open if gap_fill == 1 else stop_lvl
                    early_reason = stop_rsn
                elif tp_mode != 0 and px_open <= tp:
                    early_px = tp
                    early_reason = 2
        if pos != 0 and early_reason != 0:
            reason = early_reason
            exit_px = early_px
            if pos == 1:
                pnl = (exit_px - entry_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
            else:
                pnl = (entry_px - exit_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
            eq += pnl - commission * lots_cur
            if trade_n < max_trades:
                t_entry_i[trade_n] = entry_i
                t_exit_i[trade_n] = i
                t_side[trade_n] = pos
                t_entry_px[trade_n] = entry_px
                t_exit_px[trade_n] = exit_px
                t_pnl[trade_n] = pnl - 2.0 * commission * lots_cur + swap_acc
                t_reason[trade_n] = reason
                trade_n += 1
                cooldown_until = i + cooldown_bars
            pos = 0
            pending_exit = 0
            swap_acc = 0.0

        # forced exits at the bar open
        if pos != 0:
            reason = 0
            raw = 0.0
            if force_close[i] or i == split_idx:
                reason = 6 if force_close[i] else 8
                raw = op[i]
            elif max_bars > 0 and (i - entry_i) >= max_bars:
                reason = 7
                raw = op[i]
            elif random_close[i] == 1 and i > entry_i:
                reason = 10
                raw = op[i]
            if reason != 0:
                if trade_ok[i] == 0:
                    if pending_exit == 0:
                        pending_exit = reason
                else:
                    if pos == 1:
                        exit_px = raw - slippage
                        pnl = (exit_px - entry_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
                    else:
                        exit_px = raw + spread_arr[i] + slippage
                        pnl = (entry_px - exit_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
                    eq += pnl - commission * lots_cur
                    if trade_n < max_trades:
                        t_entry_i[trade_n] = entry_i
                        t_exit_i[trade_n] = i
                        t_side[trade_n] = pos
                        t_entry_px[trade_n] = entry_px
                        t_exit_px[trade_n] = exit_px
                        t_pnl[trade_n] = pnl - 2.0 * commission * lots_cur + swap_acc
                        t_reason[trade_n] = reason
                        trade_n += 1
                        cooldown_until = i + cooldown_bars
                    pos = 0
                    swap_acc = 0.0

        # indicator exit at the open
        if pos != 0:
            if skip_exit[i] == 0 and ((pos == 1 and exit_long[i]) or (pos == -1 and exit_short[i])):
                if trade_ok[i] == 0:
                    pending_exit = 4
                else:
                    raw = op[i]
                    if pos == 1:
                        exit_px = raw - slippage
                        pnl = (exit_px - entry_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
                    else:
                        exit_px = raw + spread_arr[i] + slippage
                        pnl = (entry_px - exit_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
                    eq += pnl - commission * lots_cur
                    if trade_n < max_trades:
                        t_entry_i[trade_n] = entry_i
                        t_exit_i[trade_n] = i
                        t_side[trade_n] = pos
                        t_entry_px[trade_n] = entry_px
                        t_exit_px[trade_n] = exit_px
                        t_pnl[trade_n] = pnl - 2.0 * commission * lots_cur + swap_acc
                        t_reason[trade_n] = 4
                        trade_n += 1
                        cooldown_until = i + cooldown_bars
                    pos = 0
                    swap_acc = 0.0

        # opposite signal reversal / close at open
        if pos != 0 and opposite_reverse == 1 and entry_ok[i] == 1 and trade_ok[i] == 1 and skip_exit[i] == 0:
            do_rev = (pos == 1 and entry_short[i] == 1) or (pos == -1 and entry_long[i] == 1)
            if do_rev:
                raw = op[i]
                if pos == 1:
                    exit_px = raw - slippage
                    pnl = (exit_px - entry_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
                else:
                    exit_px = raw + spread_arr[i] + slippage
                    pnl = (entry_px - exit_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
                eq += pnl - commission * lots_cur
                if trade_n < max_trades:
                    t_entry_i[trade_n] = entry_i
                    t_exit_i[trade_n] = i
                    t_side[trade_n] = pos
                    t_entry_px[trade_n] = entry_px
                    t_exit_px[trade_n] = exit_px
                    t_pnl[trade_n] = pnl - 2.0 * commission * lots_cur + swap_acc
                    t_reason[trade_n] = 5
                    trade_n += 1
                    # allow the reverse entry on this same bar
                    cooldown_until = i - 1
                pos = 0
                swap_acc = 0.0

        # pending limit/stop orders trigger when price reaches the level
        pending_fill_side = 0
        pending_fill_px = 0.0
        if pos == 0 and has_pending and entry_ok[i] == 1 and skip_entry[i] == 0:
            for k in range(n_orders):
                if pending_side[k] == 0:
                    continue
                if pending_until[k] >= 0 and i > pending_until[k]:
                    pending_side[k] = 0
                    continue
                typ = order_types[k]
                px = pending_px[k]
                hit = False
                fill = 0.0
                if typ == 1 and pending_side[k] == 1 and lo[i] <= px:
                    fill = min(op[i], px)
                    hit = True
                elif typ == 1 and pending_side[k] == -1 and hi[i] >= px:
                    fill = max(op[i], px)
                    hit = True
                elif typ == 2 and pending_side[k] == 1 and hi[i] >= px:
                    fill = max(op[i], px)
                    hit = True
                elif typ == 2 and pending_side[k] == -1 and lo[i] <= px:
                    fill = min(op[i], px)
                    hit = True
                if hit:
                    pending_fill_side = pending_side[k]
                    pending_fill_px = fill
                    break
            still_pending = 0
            for k in range(n_orders):
                if pending_side[k] != 0:
                    still_pending += 1
            if pending_fill_side != 0:
                for k in range(n_orders):
                    pending_side[k] = 0
                has_pending = False
            elif still_pending == 0:
                has_pending = False

        # pending fills and fresh entries
        if pos == 0 and i > cooldown_until and skip_entry[i] == 0:
            side = 0
            raw = 0.0
            if pending_fill_side != 0:
                side = pending_fill_side
                raw = pending_fill_px
            elif entry_ok[i] == 1:
                if entry_long[i] == 1 and entry_short[i] == 1:
                    side = 1
                elif entry_long[i] == 1:
                    side = 1
                elif entry_short[i] == 1:
                    side = -1
                if side != 0:
                    # a fresh signal replaces any still-pending orders
                    for k in range(n_orders):
                        pending_side[k] = 0
                    has_pending = False
                    has_market = False
                    for k in range(n_orders):
                        if order_types[k] == 0:
                            has_market = True
                    if has_market:
                        raw = op[i]
                    else:
                        placed = 0
                        for k in range(n_orders):
                            d = order_dists[k, i]
                            if d <= 0:
                                continue
                            if order_types[k] == 1:
                                pending_px[k] = op[i] - d if side == 1 else op[i] + d
                            else:
                                pending_px[k] = op[i] + d if side == 1 else op[i] - d
                            pending_side[k] = side
                            pending_until[k] = (i + order_expiry
                                                if order_expiry > 0 else -1)
                            placed += 1
                        if placed > 0:
                            has_pending = True
                            side = 0
                        else:
                            # no usable distance: fall back to a market fill
                            raw = op[i]
            if side != 0:
                # A disabled policy gets an empty array: never read it.
                dist_sl = sl_fixed if sl_mode == 1 else (sl_atr[i] if sl_mode == 2 else 0.0)
                dist_tp = tp_fixed if tp_mode == 1 else (tp_atr[i] if tp_mode == 2 else 0.0)
                dist_tr = trail_atr[i] if trail_mode != 0 else 0.0
                if side == 1:
                    entry_px = raw + spread_arr[i] + slippage
                    if sl_mode != 0 and dist_sl <= 0:
                        side = 0
                    if tp_mode != 0 and dist_tp <= 0:
                        side = 0
                    if trail_mode != 0 and dist_tr <= 0:
                        side = 0
                    if side != 0:
                        sl = entry_px - dist_sl if sl_mode != 0 else 0.0
                        tp = entry_px + dist_tp if tp_mode != 0 else 0.0
                        trail = entry_px - dist_tr if trail_mode != 0 else 0.0
                else:
                    entry_px = raw - slippage
                    if sl_mode != 0 and dist_sl <= 0:
                        side = 0
                    if tp_mode != 0 and dist_tp <= 0:
                        side = 0
                    if trail_mode != 0 and dist_tr <= 0:
                        side = 0
                    if side != 0:
                        sl = entry_px + dist_sl if sl_mode != 0 else 0.0
                        tp = entry_px - dist_tp if tp_mode != 0 else 0.0
                        trail = entry_px + dist_tr if trail_mode != 0 else 0.0
                if side != 0:
                    if sizing_mode == 1 and sl_mode != 0:
                        risk_money = eq * sizing_value / 100.0
                        # pip value per lot in account currency
                        pv = (pip * contract
                              * (1.0 / entry_px if inverse_quote == 1 else 1.0)
                              ) if entry_px > 0 else 0.0
                        sl_pips = abs(entry_px - sl) / pip if pip > 0 else 0.0
                        if sl_pips > 0 and pv > 0:
                            lots_cur = risk_money / (sl_pips * pv)
                        else:
                            lots_cur = lots
                    elif sizing_mode == 2:
                        # lot_per_10k: lots per 10,000 of current balance
                        if eq > 0:
                            lots_cur = sizing_value * eq / 10000.0
                        else:
                            lots_cur = lots
                    elif sizing_mode == 3 and sl_mode != 0:
                        # fixed_risk: constant money risked at the stop
                        pv = (pip * contract
                              * (1.0 / entry_px if inverse_quote == 1 else 1.0)
                              ) if entry_px > 0 else 0.0
                        sl_pips = abs(entry_px - sl) / pip if pip > 0 else 0.0
                        if sl_pips > 0 and pv > 0:
                            lots_cur = sizing_value / (sl_pips * pv)
                        else:
                            lots_cur = lots
                    else:
                        lots_cur = lots
                    max_lots = (eq * leverage / (contract * entry_px
                                * (1.0 / entry_px if inverse_quote == 1 else 1.0))
                                if contract > 0 else 0.0)
                    if free_margin_pct < 1.0:
                        max_lots = max_lots * free_margin_pct
                    if lot_step > 0.0 and lots_cur > 0.0:
                        lots_cur = math.floor(lots_cur / lot_step + 1e-9) * lot_step
                    if min_lot > 0.0 and lots_cur > 0.0 and lots_cur < min_lot - 1e-12:
                        lots_cur = 0.0
                    if lots_cur > max_lots:
                        if lot_step > 0.0:
                            lots_cur = math.floor(max_lots / lot_step + 1e-9) * lot_step
                        else:
                            lots_cur = max_lots
                        if min_lot > 0.0 and lots_cur < min_lot - 1e-12:
                            lots_cur = 0.0
                    if lots_cur > 0:
                        pos = side
                        entry_i = i
                        swap_acc = 0.0
                        pending_exit = 0
                        eq -= commission * lots_cur
                    else:
                        pos = 0

        # Intrabar exits on MT5's 1 minute OHLC tick path.  A bullish M1 bar
        # walks Open -> Low -> High -> Close; a bearish bar walks
        # Open -> High -> Low -> Close.  This decides whether a stop or a
        # target on the same bar is reached first.  The trailing stop is only
        # moved to the broker after the entry bar closes, so it cannot exit
        # on the entry bar.
        if pos != 0 and trade_ok[i] == 1:
            reason = 0
            exit_px = 0.0
            stop_lvl = 0.0
            stop_rsn = 0
            if pos == 1:
                if (trail_mode != 0 and i > entry_i and trail > 0.0
                        and (sl_mode == 0 or trail > sl)):
                    stop_lvl = trail
                    stop_rsn = 3
                elif sl_mode != 0:
                    stop_lvl = sl
                    stop_rsn = 1
            else:
                if (trail_mode != 0 and i > entry_i and trail > 0.0
                        and (sl_mode == 0 or trail < sl)):
                    stop_lvl = trail
                    stop_rsn = 3
                elif sl_mode != 0:
                    stop_lvl = sl
                    stop_rsn = 1
            bull = cl[i] >= op[i]
            for k in range(4):
                if k == 0:
                    tick = op[i]
                elif bull:
                    if k == 1:
                        tick = lo[i]
                    elif k == 2:
                        tick = hi[i]
                    else:
                        tick = cl[i]
                else:
                    if k == 1:
                        tick = hi[i]
                    elif k == 2:
                        tick = lo[i]
                    else:
                        tick = cl[i]
                if pos == 1:
                    px = tick - slippage
                    if stop_rsn != 0 and px <= stop_lvl:
                        exit_px = (px if (gap_fill == 1 and k == 0)
                                   else stop_lvl)
                        reason = stop_rsn
                        break
                    if tp_mode != 0 and px >= tp:
                        exit_px = tp
                        reason = 2
                        break
                else:
                    px = tick + spread_arr[i] + slippage
                    if stop_rsn != 0 and px >= stop_lvl:
                        exit_px = (px if (gap_fill == 1 and k == 0)
                                   else stop_lvl)
                        reason = stop_rsn
                        break
                    if tp_mode != 0 and px <= tp:
                        exit_px = tp
                        reason = 2
                        break
            if reason != 0:
                if pos == 1:
                    pnl = (exit_px - entry_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
                else:
                    pnl = (entry_px - exit_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
                eq += pnl - commission * lots_cur
                if trade_n < max_trades:
                    t_entry_i[trade_n] = entry_i
                    t_exit_i[trade_n] = i
                    t_side[trade_n] = pos
                    t_entry_px[trade_n] = entry_px
                    t_exit_px[trade_n] = exit_px
                    t_pnl[trade_n] = pnl - 2.0 * commission * lots_cur + swap_acc
                    t_reason[trade_n] = reason
                    trade_n += 1
                    cooldown_until = i + cooldown_bars
                pos = 0
                swap_acc = 0.0
            if pos != 0 and trail_mode != 0:
                if pos == 1:
                    cand = cl[i] - slippage - trail_atr[i]
                    if cand > trail:
                        trail = cand
                    if trail < sl and sl_mode != 0:
                        trail = sl
                else:
                    cand = cl[i] + spread_arr[i] + slippage + trail_atr[i]
                    if trail == 0.0 or cand < trail:
                        trail = cand
                    if trail > sl and sl_mode != 0:
                        trail = sl

        # mark to market
        if pos == 1:
            eq_mark = eq + (cl[i] - entry_px) * contract * lots_cur * (1.0 / cl[i] if inverse_quote == 1 else 1.0)
        elif pos == -1:
            ask_close = cl[i] + spread_arr[i]
            eq_mark = eq + (entry_px - ask_close) * contract * lots_cur * (1.0 / ask_close if inverse_quote == 1 else 1.0)
        else:
            eq_mark = eq
        daily_eq[day_id[i]] = eq_mark
        if eq_mark > peak:
            peak = eq_mark
        dd = (peak - eq_mark) / peak if peak > 0 else 0.0
        if dd > maxdd:
            maxdd = dd

    if pos != 0:
        i = n - 1
        if pos == 1:
            exit_px = cl[i] - slippage
            pnl = (exit_px - entry_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
        else:
            exit_px = cl[i] + spread_arr[i] + slippage
            pnl = (entry_px - exit_px) * contract * lots_cur * (1.0 / exit_px if inverse_quote == 1 else 1.0)
        eq += pnl - commission * lots_cur
        if trade_n < max_trades:
            t_entry_i[trade_n] = entry_i
            t_exit_i[trade_n] = i
            t_side[trade_n] = pos
            t_entry_px[trade_n] = entry_px
            t_exit_px[trade_n] = exit_px
            t_pnl[trade_n] = pnl - 2.0 * commission * lots_cur + swap_acc
            t_reason[trade_n] = 9
            trade_n += 1
        daily_eq[day_id[i]] = eq

    return eq, maxdd, trade_n


def _simulate_dispatch(*args, gap_fill=0, lot_step=0.0, min_lot=0.0,
                       free_margin_pct=1.0):
    """Call the compiled kernel: Rust when built, numba otherwise.

    The last argument is the optional event list, which only the Rust kernel
    understands; the numba fallback always walks every bar.  Gap-through-stop
    fills and lot/margin checks use the numba kernel until the Rust binary
    includes the same options.
    """
    advanced = bool(gap_fill) or lot_step > 0.0 or min_lot > 0.0 or free_margin_pct < 1.0
    if _HAS_RUST and not advanced:
        return _sqx_core.simulate(*args)
    return _simulate(*args[:-1], int(gap_fill), float(lot_step),
                     float(min_lot), float(free_margin_pct))


# ---------------------------------------------------------------------- metrics
def _max_dd(eq: np.ndarray) -> float:
    if len(eq) < 2:
        return 0.0
    peak = np.maximum.accumulate(eq)
    dd = np.where(peak > 0, (peak - eq) / peak, 0.0)
    return float(dd.max())


def _t_score(values: np.ndarray) -> float:
    """One-sample t-statistic: mean / (sample std / sqrt(n))."""
    arr = np.asarray(values, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n < 2:
        return 0.0
    sd = float(arr.std(ddof=1))
    if not np.isfinite(sd) or sd <= 1e-12:
        return 0.0
    return float(arr.mean() / (sd / math.sqrt(n)))


def segment_metrics(eq_segment: np.ndarray, base: float, day_ts: np.ndarray,
                    trade_pnls: np.ndarray, trades: int,
                    entry_edges: np.ndarray | None = None,
                    exit_edges: np.ndarray | None = None) -> dict[str, Any]:
    if len(eq_segment) == 0:
        return {"trades": 0, "net_return": 0.0, "max_dd": 0.0, "return_dd": 0.0,
                "sharpe": 0.0, "stagnation_days": 0, "profit_factor": 0.0,
                "win_rate": 0.0, "avg_trade": 0.0,
                "t_score": 0.0, "t_entry": 0.0, "t_exit": 0.0}
    eq = np.concatenate(([base], eq_segment.astype(np.float64)))
    rets = np.diff(eq) / np.where(eq[:-1] == 0, np.nan, eq[:-1])
    rets = rets[np.isfinite(rets)]
    sharpe = 0.0
    if len(rets) > 2 and rets.std(ddof=1) > 0:
        sharpe = float(rets.mean() / rets.std(ddof=1) * np.sqrt(252))
    mdd = _max_dd(eq)
    net = float(eq[-1] / base - 1) if base > 0 else 0.0
    retdd = (net * 100 / (mdd * 100)) if mdd > 0 else (999.0 if net > 0 else 0.0)
    # stagnation: longest calendar-day gap without a new equity high (vectorized)
    day_arr = np.asarray(day_ts, dtype=np.int64)
    running_peak = np.maximum.accumulate(eq)
    high_mask = np.zeros(len(eq), dtype=bool)
    high_mask[0] = True
    if len(eq) > 1:
        high_mask[1:] = eq[1:] > running_peak[:-1]
    post = np.nonzero(high_mask)[0]
    post = post[post >= 1]
    if len(post) == 0:
        stag = int((day_arr[-1] - day_arr[0]) / 86400) if len(day_arr) else 0
    else:
        high_days = day_arr[post - 1]
        gaps = np.diff(high_days)
        stag = int(gaps.max() / 86400) if gaps.size else 0
        trail = int((day_arr[-1] - high_days[-1]) / 86400)
        stag = max(stag, trail)
    pnl = trade_pnls
    wins = pnl[pnl > 0]
    losses = pnl[pnl < 0]
    pf = float(wins.sum() / abs(losses.sum())) if len(losses) and losses.sum() != 0 else (
        999.0 if len(wins) else 0.0)
    return {
        "trades": int(trades),
        "net_return": round(net * 100, 4),
        "max_dd": round(mdd * 100, 4),
        "return_dd": round(float(retdd), 4),
        "sharpe": round(sharpe, 4),
        "stagnation_days": int(stag),
        "profit_factor": round(pf, 4),
        "win_rate": round(float(len(wins) / len(pnl) * 100), 2) if len(pnl) else 0.0,
        "avg_trade": round(float(pnl.mean()), 4) if len(pnl) else 0.0,
        "t_score": round(_t_score(pnl), 3),
        "t_entry": round(_t_score(entry_edges if entry_edges is not None
                                  else np.array([])), 3),
        "t_exit": round(_t_score(exit_edges if exit_edges is not None
                                 else np.array([])), 3),
    }


def passes(metrics: dict[str, Any], gates: dict[str, Any]) -> tuple[bool, str]:
    if metrics["trades"] < gates["min_trades"]:
        return False, "min_trades"
    if metrics["sharpe"] < gates["min_sharpe"]:
        return False, "min_sharpe"
    if metrics["stagnation_days"] > gates["max_stagnation_days"]:
        return False, "stagnation"
    if metrics["return_dd"] < gates["min_return_dd"]:
        return False, "return_dd"
    if metrics["max_dd"] > gates["max_drawdown_pct"]:
        return False, "max_dd"
    if metrics["profit_factor"] < gates["min_profit_factor"]:
        return False, "profit_factor"
    if metrics["win_rate"] < gates["min_win_rate"]:
        return False, "win_rate"
    return True, ""


# ------------------------------------------------------------------- public run
def _opt_mask(opts: dict[str, Any], key: str, n: int) -> np.ndarray:
    arr = opts.get(key)
    if arr is None:
        return np.zeros(n, dtype=np.uint8)
    return arr


def pack_trades(ctx: Context, arrays: tuple[Any, ...]) -> list[dict[str, Any]]:
    """Turn the kernel's per-trade arrays into the dicts the API and the
    parquet write use.  Kept separate so an attempt can skip it entirely."""
    entries, exits, sides, epx, xpx, pnls, reasons = arrays
    m1_ts = ctx.m1_ts
    return [
        {
            "entry_ts": str(pd.Timestamp(int(m1_ts[entries[k]]), unit="s")),
            "exit_ts": str(pd.Timestamp(int(m1_ts[exits[k]]), unit="s")),
            "side": "long" if sides[k] == 1 else "short",
            "entry": round(float(epx[k]), 5),
            "exit": round(float(xpx[k]), 5),
            "pnl": round(float(pnls[k]), 2),
            "reason": int(reasons[k]),
        }
        for k in range(len(pnls))
    ]


def _trade_price_edges(ctx: Context, entries: np.ndarray, exits: np.ndarray,
                       sides: np.ndarray, entry_px: np.ndarray,
                       exit_px: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Split each trade's price move into entry and exit timing edges.

    The reference price is the average M1 typical price during the trade.
    For a long, entry edge is ``(avg - entry) / entry`` and exit edge is
    ``(exit - avg) / avg``; shorts get the opposite sign.  A prefix sum is
    cached on the context once so repeated generation attempts stay cheap.
    """
    n = len(entries)
    if n == 0:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)
    prefix = getattr(ctx, "_m1_typ_prefix", None)
    if prefix is None:
        typ = (np.asarray(ctx.m1_high, dtype=np.float64)
               + np.asarray(ctx.m1_low, dtype=np.float64)
               + np.asarray(ctx.m1_close, dtype=np.float64)) / 3.0
        if not np.isfinite(typ).all():
            typ = np.nan_to_num(typ, nan=0.0, posinf=0.0, neginf=0.0)
        prefix = np.empty(len(typ) + 1, dtype=np.float64)
        prefix[0] = 0.0
        np.cumsum(typ, out=prefix[1:])
        ctx._m1_typ_prefix = prefix
    lo = np.minimum(entries, exits).astype(np.int64)
    hi = np.maximum(entries, exits).astype(np.int64)
    span = (hi - lo + 1).astype(np.float64)
    avg = (prefix[hi + 1] - prefix[lo]) / span
    side = sides.astype(np.float64)
    entry_edge = side * (avg - entry_px) / entry_px
    exit_edge = side * (exit_px - avg) / avg
    return entry_edge, exit_edge


def run_backtest(spec: dict[str, Any], ctx: Context, cache: IndicatorCache,
                 options: dict[str, Any] | None = None) -> dict[str, Any]:
    opts = options or {}
    entry = spec["entry"]
    ex = spec["exit"]
    risk = spec["risk"]
    entry_long_tf = build_tf_signal(entry.get("long", []), cache, ctx)
    entry_short_tf = build_tf_signal(entry.get("short", []), cache, ctx)
    long_sig = _to_m1(entry_long_tf, ctx)
    short_sig = _to_m1(entry_short_tf, ctx)
    exit_long = _to_m1(build_tf_signal(exit_conditions(ex, "long"), cache, ctx), ctx)
    exit_short = _to_m1(build_tf_signal(exit_conditions(ex, "short"), cache, ctx), ctx)

    # Contract economics come from the symbol's instrument record, not from a
    # 100 000-unit FX assumption.  ``static`` conversion folds the quote-to-
    # account rate into the contract size; ``inverse_price`` divides by the
    # trade's own price inside the kernel.
    # Stop, target, trailing and pending-order distances are often all ATR
    # policies on the same period; each map is a 4M-element gather, so build
    # one per distinct period and share it.
    atr_cache: dict[int, np.ndarray] = {}

    def atr_m1(period: int) -> np.ndarray:
        arr = atr_cache.get(period)
        if arr is None:
            arr = _atr_m1(period, cache, ctx)
            atr_cache[period] = arr
        return arr

    inst = get_instrument(ctx.symbol)
    instrument_pip = float(inst["pip_size"])
    instrument_contract = float(inst["contract_size"])
    if inst.get("conversion") == "static":
        instrument_contract *= float(inst.get("conversion_rate") or 1.0)
    inverse_quote = 1 if inst.get("conversion") == "inverse_price" else 0

    # Disabled policies get an empty series: the kernel never reads it (a
    # 33 MB block of zeros per policy per attempt is pure allocation cost).
    sl = ex["stop_loss"]
    tp = ex["take_profit"]
    tr = ex["trailing"]
    if sl.get("mode") == "none":
        sl_mode, sl_fixed, sl_arr = 0, 0.0, _NO_M1
    elif sl.get("type") == "fixed":
        sl_mode, sl_fixed = 1, float(sl["pips"]) * instrument_pip
        sl_arr = _NO_M1
    else:
        sl_mode, sl_fixed = 2, 0.0
        sl_arr = atr_m1(int(sl["atr_period"])) * float(sl["atr_mult"])
    if tp.get("mode") == "none":
        tp_mode, tp_fixed, tp_arr = 0, 0.0, _NO_M1
    elif tp.get("type") == "fixed":
        tp_mode, tp_fixed = 1, float(tp["pips"]) * instrument_pip
        tp_arr = _NO_M1
    else:
        tp_mode, tp_fixed = 2, 0.0
        tp_arr = atr_m1(int(tp["atr_period"])) * float(tp["atr_mult"])
    if tr.get("mode") == "none":
        trail_mode, trail_arr = 0, _NO_M1
    else:
        trail_mode = 1
        trail_arr = atr_m1(int(tr["atr_period"])) * float(tr["atr_mult"])

    n_m1 = len(ctx.m1_ts)

    # Explicit execution model options.  Defaults keep MT5 1-minute parity.
    def _clamp_num(key: str, default: float, lo: float, hi: float) -> float:
        try:
            return max(lo, min(hi, float(opts.get(key, default) or default)))
        except (TypeError, ValueError):
            return default

    try:
        latency_bars = max(0, min(500, int(opts.get("latency_bars", 0) or 0)))
    except (TypeError, ValueError):
        latency_bars = 0
    reject_rate = _clamp_num("reject_rate", 0.0, 0.0, 0.99)
    try:
        reject_seed = int(opts.get("reject_seed", 0) or 0)
    except (TypeError, ValueError):
        reject_seed = 0
    partial_fill = _clamp_num("partial_fill_pct", 1.0, 0.01, 1.0)
    free_margin_pct = _clamp_num("free_margin_pct", 1.0, 0.01, 1.0)
    round_lots = bool(opts.get("round_lots", False)) or (
        opts.get("lot_step") is not None or opts.get("min_lot") is not None)
    if round_lots:
        lot_step = _clamp_num("lot_step", float(inst.get("lot_step") or 0.01),
                              0.0, 1000000.0)
        min_lot = _clamp_num("min_lot", float(inst.get("min_lot") or 0.01),
                             0.0, 1000000.0)
    else:
        lot_step = 0.0
        min_lot = 0.0
    if latency_bars > 0:
        lag = min(latency_bars, n_m1)
        delayed_long = np.zeros_like(long_sig)
        delayed_short = np.zeros_like(short_sig)
        if lag < n_m1:
            delayed_long[lag:] = long_sig[:-lag]
            delayed_short[lag:] = short_sig[:-lag]
        long_sig = delayed_long
        short_sig = delayed_short
    if reject_rate > 0.0 and n_m1 > 0:
        rng_reject = np.random.default_rng(reject_seed)
        reject_mask = rng_reject.random(n_m1) < reject_rate
        long_sig = np.where(reject_mask, 0, long_sig).astype(long_sig.dtype)
        short_sig = np.where(reject_mask, 0, short_sig).astype(short_sig.dtype)

    # In-sample pre-gate: simulate only up to the split and skip the OOS
    # metrics.  A candidate that cannot reach the trade minimum in-sample can
    # never be accepted, so its out-of-sample half is never simulated.
    is_only = bool(opts.get("is_only"))
    cut = min(int(ctx.split_idx), n_m1) if is_only else n_m1
    # The bars just before the split can already belong to the split's day, so
    # the in-sample window needs one slot past ``split_day``.
    n_days = int(ctx.split_day) + 1 if is_only else len(ctx.day_ts)

    def _win(arr):
        """The bars the kernel should see (IS-only truncates at the split)."""
        if not is_only or arr is None or getattr(arr, "ndim", 0) != 1:
            return arr
        return arr[:cut]

    execution = spec.get("execution") or {}
    raw_orders = execution.get("orders") or [{"type": "market"}]
    if not raw_orders:
        raw_orders = [{"type": "market"}]
    order_types = np.zeros(len(raw_orders), dtype=np.int64)
    pip = instrument_pip
    # Market orders never read their distance series, so a single column is
    # enough; only pending orders need the full per-bar distance.
    all_market = all((o.get("type", "market") == "market") for o in raw_orders)
    order_dists = np.zeros((len(raw_orders), 1 if all_market else n_m1),
                           dtype=np.float64)
    for k, order in enumerate(raw_orders):
        typ = order.get("type", "market")
        if typ == "market":
            order_types[k] = 0
            continue
        order_types[k] = 1 if typ == "limit" else 2
        if order.get("distance_type", "fixed") == "fixed":
            order_dists[k, :] = float(order.get("pips", 0.0)) * pip
        else:
            order_dists[k, :] = atr_m1(
                int(order.get("atr_period", 14))) * float(
                    order.get("atr_mult", 0.5))
    order_expiry = int(execution.get("expiry_bars", 0) or 0)

    daily_eq = np.zeros(n_days, dtype=np.float64)
    max_trades = 100_000
    t_entry_i = np.zeros(max_trades, dtype=np.int64)
    t_exit_i = np.zeros(max_trades, dtype=np.int64)
    t_side = np.zeros(max_trades, dtype=np.int64)
    t_entry_px = np.zeros(max_trades, dtype=np.float64)
    t_exit_px = np.zeros(max_trades, dtype=np.float64)
    t_pnl = np.zeros(max_trades, dtype=np.float64)
    t_reason = np.zeros(max_trades, dtype=np.int64)

    # ``start_bar`` suppresses entries before an M1 bar, so a strategy can be
    # re-run from a later start (the starting-bar cross-check).  Entries are only
    # suppressed; fills and exits keep their normal semantics.
    entry_ok = ctx.entry_ok
    start_bar = int(opts.get("start_bar", 0) or 0)
    if start_bar > 0:
        entry_ok = np.array(ctx.entry_ok, dtype=np.uint8, copy=True)
        entry_ok[:min(start_bar, len(entry_ok))] = 0

    # Bars on which an entry can fire.  While the strategy is flat with no
    # pending order the kernel has nothing to do on the other bars, so it jumps
    # over them (see ``sqx_core.simulate``); equity, peak and drawdown are
    # constant there, so the skip is exact.  Built from the signal-frame hits
    # (140k bars) rather than scanning 4M M1 bars.
    events: np.ndarray | None = None
    if (_HAS_RUST and latency_bars == 0 and reject_rate == 0.0
            and not any(k in opts for k in ("skip_entry", "skip_exit",
                                            "random_close", "events"))):
        hits = entry_long_tf | entry_short_tf
        idx = ctx.tf_to_m1[hits]
        idx = idx[(idx >= 0) & (idx < len(entry_ok))]
        idx = idx[entry_ok[idx] != 0]
        events = np.ascontiguousarray(idx, dtype=np.int64)

    order_dists_win = order_dists[:, :cut] if is_only else order_dists
    events_win = None if events is None else events[events < cut]

    # Trading-session mask for exits: MT5 rejects a close while the symbol's
    # trading session is closed, so a pending exit fills at the first open bar.
    hours = inst.get("market_hours")
    if hours is None:
        trade_ok = np.ones(n_m1, dtype=np.uint8)
    else:
        trade_ok = _market_open_mask(ctx.m1_ts, hours).astype(np.uint8)

    # Swap charge at the first bar of each trading day.  MT5 swaps are charged
    # per rollover at 00:00; weekends are skipped and one weekday is triple.
    def _opt_num(key: str, default: Any) -> float:
        value = opts.get(key)
        return float(default if value is None else value)

    swap_long = _opt_num("swap_long_per_lot", inst.get("swap_long_per_lot", 0.0))
    swap_short = _opt_num("swap_short_per_lot", inst.get("swap_short_per_lot", 0.0))
    triple = opts.get("swap_triple_day")
    triple_day = int(inst.get("swap_triple_day", 2) if triple is None else triple)
    swap_factor = np.zeros(n_m1, dtype=np.uint8)
    if n_m1 > 1 and (swap_long != 0.0 or swap_short != 0.0):
        changes = np.nonzero(ctx.m1_day_id[1:] != ctx.m1_day_id[:-1])[0] + 1
        for j in changes:
            wd = int(((int(ctx.m1_ts[j]) // 86400) + 3) % 7)
            if wd <= 4:                 # Monday..Friday rollover
                swap_factor[j] = 3 if wd == ((triple_day + 1) % 7) else 1

    sizing_mode = str(risk.get("sizing") or "fixed_lot").strip().lower()
    mode_code = {"fixed_lot": 0, "risk_percent": 1, "lot_per_10k": 2,
                 "fixed_risk": 3}.get(sizing_mode, 0)
    if mode_code == 1:
        sizing_value = float(risk.get("risk_percent", 1.0) or 1.0)
    elif mode_code == 2:
        sizing_value = float(risk.get("lot_per_10k", 0.1) or 0.1)
    elif mode_code == 3:
        sizing_value = float(risk.get("fixed_risk_money", 100.0) or 100.0)
    else:
        sizing_value = 0.0

    gap_raw = opts.get("gap_fill", False)
    gap_fill = 1 if (gap_raw is True or str(gap_raw).strip().lower()
                     in ("1", "true", "yes", "gap")) else 0
    base_spread_pips = float(opts.get("spread_pips", risk["spread_pips"]))
    base_spread = base_spread_pips * instrument_pip
    has_data_spread = (ctx.m1_spread is not None and ctx.m1_spread.size
                       and bool(np.any(ctx.m1_spread != 0)))
    spread_model = str(opts.get("spread_model") or "flat").strip().lower()
    if has_data_spread:
        spread_full = np.asarray(ctx.m1_spread, dtype=np.float64)
        spread_source = "data"
    elif spread_model in ("volatility", "vol"):
        n_bars = len(ctx.m1_close)
        spread_full = np.full(n_bars, base_spread, dtype=np.float64)
        if n_bars:
            rng_bar = np.nan_to_num(
                np.asarray(ctx.m1_high, dtype=np.float64)
                - np.asarray(ctx.m1_low, dtype=np.float64),
                nan=0.0, posinf=0.0, neginf=0.0)
            cs = np.concatenate(([0.0], np.cumsum(rng_bar)))
            idx_bar = np.arange(n_bars)
            lo_bar = np.maximum(0, idx_bar - 59)
            avg_range = ((cs[idx_bar + 1] - cs[lo_bar])
                         / (idx_bar - lo_bar + 1))
            ratio = np.ones(n_bars, dtype=np.float64)
            np.divide(rng_bar, avg_range, out=ratio,
                      where=avg_range > 1e-12)
            mult = np.clip(0.5 + 0.5 * ratio, 0.5, 2.5)
            hours = ((ctx.m1_ts % 86400) // 3600)
            session = np.where((hours <= 1) | (hours >= 22), 1.25, 1.0)
            spread_full = base_spread * mult * session
        spread_source = "volatility_model"
    else:
        spread_full = np.full(len(ctx.m1_ts), base_spread, dtype=np.float64)
        spread_source = "flat_model"
    spread_arr = _win(spread_full)

    final_eq, maxdd, trade_n = _simulate_dispatch(
        _win(ctx.m1_open), _win(ctx.m1_high), _win(ctx.m1_low), _win(ctx.m1_close),
        _win(ctx.m1_day_id),
        n_days, _win(long_sig), _win(short_sig), _win(exit_long), _win(exit_short),
        _win(entry_ok), _win(trade_ok), _win(ctx.force_close), _win(swap_factor),
        (cut if is_only else ctx.split_idx),
        _win(sl_arr), _win(tp_arr), _win(trail_arr),
        sl_mode, sl_fixed, tp_mode, tp_fixed, trail_mode,
        float(risk["fixed_lot"]) * partial_fill,
        mode_code, sizing_value * partial_fill,
        float(risk["leverage"]),
        instrument_contract, instrument_pip, inverse_quote,
        spread_arr,
        float(opts.get("slippage_pips", risk["slippage_pips"])) * instrument_pip / 2.0,
        float(opts.get("commission_per_lot", risk["commission_per_lot"])),
        swap_long, swap_short,
        1 if ex["opposite_signal"] == "reverse" else 0,
        int(ex["max_bars_in_trade"]), int(ex.get("cooldown_bars", 0)),
        float(risk["balance"]),
        daily_eq, t_entry_i, t_exit_i, t_side, t_entry_px, t_exit_px,
        t_pnl, t_reason,
        _opt_mask(opts, "skip_entry", cut),
        _opt_mask(opts, "skip_exit", cut),
        _opt_mask(opts, "random_close", cut),
        order_types, order_dists_win, order_expiry, events_win,
        gap_fill=gap_fill, lot_step=lot_step, min_lot=min_lot,
        free_margin_pct=free_margin_pct,
    )

    trade_n = min(int(trade_n), max_trades)
    entries = t_entry_i[:trade_n]
    exits = t_exit_i[:trade_n]
    sides = t_side[:trade_n]
    epx = t_entry_px[:trade_n]
    xpx = t_exit_px[:trade_n]
    pnls = t_pnl[:trade_n]
    reasons = t_reason[:trade_n]
    exit_days = ctx.m1_day_id[exits] if trade_n else np.array([], dtype=np.int64)
    entry_days = ctx.m1_day_id[entries] if trade_n else np.array([], dtype=np.int64)
    split_day = ctx.split_day

    entry_edges, exit_edges = _trade_price_edges(
        ctx, entries, exits, sides, epx, xpx)

    is_mask = entry_days < split_day
    oos_mask = entry_days >= split_day
    is_eq = daily_eq[:split_day]
    oos_eq = daily_eq[split_day:]
    base = float(risk["balance"])
    is_metrics = segment_metrics(is_eq, base, ctx.day_ts[:split_day],
                                 pnls[is_mask], int(is_mask.sum()),
                                 entry_edges[is_mask], exit_edges[is_mask])
    if is_only:
        # Only the in-sample verdict matters here: the gate rejects on it, and
        # a survivor is re-run in full by the caller.
        oos_metrics: dict[str, Any] = {}
        all_metrics: dict[str, Any] = {}
    else:
        oos_base = daily_eq[split_day - 1] if split_day > 0 else base
        oos_metrics = segment_metrics(oos_eq, float(oos_base), ctx.day_ts[split_day:],
                                      pnls[oos_mask], int(oos_mask.sum()),
                                      entry_edges[oos_mask], exit_edges[oos_mask])
        all_metrics = segment_metrics(daily_eq, base, ctx.day_ts, pnls, trade_n,
                                      entry_edges, exit_edges)

    # A rejected candidate's trade list is never read, and packing it costs six
    # ``round()`` calls plus two pandas timestamps per trade (thousands on M1
    # fills), so the runner asks for the raw arrays and packs only survivors.
    trade_arrays = (entries, exits, sides, epx, xpx, pnls, reasons)
    trades = (pack_trades(ctx, trade_arrays)
              if opts.get("pack_trades", True) else [])

    return {
        "metrics_is": is_metrics,
        "metrics_oos": oos_metrics,
        "metrics_all": all_metrics,
        "daily_eq": daily_eq,
        "day_ts": ctx.day_ts,
        "trades": trades,
        "trade_arrays": trade_arrays,
        "final_equity": float(final_eq),
        "max_dd_m1": float(maxdd * 100),
        "split_day": int(split_day),
        "is_only": is_only,
        "fill_mode": "gap" if gap_fill else "mt5_1min",
        "execution_model": {
            "latency_bars": latency_bars,
            "reject_rate": round(reject_rate, 4),
            "reject_seed": reject_seed,
            "partial_fill_pct": round(partial_fill, 4),
            "round_lots": bool(round_lots),
            "lot_step": lot_step,
            "min_lot": min_lot,
            "free_margin_pct": round(free_margin_pct, 4),
        },
        "cost_model": {
            "version": "1",
            "spread_source": spread_source,
            "spread_pips": base_spread_pips,
            "slippage_pips": float(opts.get("slippage_pips", risk["slippage_pips"])),
            "commission_per_lot": float(opts.get("commission_per_lot", risk["commission_per_lot"])),
        },
        "signal_counts": {
            "long": int(long_sig.sum()), "short": int(short_sig.sum()),
            "exit": int(exit_long.sum()),
            "exit_short": int(exit_short.sum()),
        },
    }
