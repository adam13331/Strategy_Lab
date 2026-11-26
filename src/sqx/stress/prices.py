"""Synthetic price paths and price/cost transforms."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, replace
from typing import Any

import numpy as np
import pandas as pd
from numba import njit

from ..engine import Context
from .tools import *  # noqa: F401,F403

__all__ = [
    "perturb_parameters",
    "perturb_price_noise",
    "_PriceShape",
    "price_shape",
    "synthetic_context",
    "block_bootstrap_returns",
    "_garch_loop",
    "garch_returns",
    "shuffled_max_drawdowns",
]

# ----------------------------------------------------------- price transforms
def perturb_parameters(spec: dict[str, Any], pct: float,
                       rng: np.random.Generator) -> dict[str, Any]:
    """Jitter indicator/ATR parameters plus fixed-pip and trade-length limits."""
    out = jitter_spec(spec, pct, rng)
    ex = out.get("exit", {})
    for key in ("stop_loss", "take_profit"):
        block = ex.get(key)
        if not isinstance(block, dict) or block.get("mode") == "none":
            continue
        if block.get("type") == "fixed" and block.get("pips") is not None:
            factor = 1.0 + rng.uniform(-pct / 100.0, pct / 100.0)
            block["pips"] = max(0.1, float(block["pips"]) * factor)
    if int(ex.get("max_bars_in_trade", 0)) > 0:
        factor = 1.0 + rng.uniform(-pct / 100.0, pct / 100.0)
        ex["max_bars_in_trade"] = max(1, int(round(
            float(ex["max_bars_in_trade"]) * factor)))
    if int(ex.get("cooldown_bars", 0)) > 0:
        factor = 1.0 + rng.uniform(-pct / 100.0, pct / 100.0)
        ex["cooldown_bars"] = max(0, int(round(
            float(ex["cooldown_bars"]) * factor)))
    execution = out.get("execution") or {}
    for order in execution.get("orders", []):
        if order.get("type") == "market":
            continue
        factor = 1.0 + rng.uniform(-pct / 100.0, pct / 100.0)
        if order.get("distance_type") == "fixed" and order.get("pips"):
            order["pips"] = max(0.1, float(order["pips"]) * factor)
        elif order.get("atr_mult"):
            order["atr_mult"] = max(0.05, float(order["atr_mult"]) * factor)
            if order.get("atr_period"):
                order["atr_period"] = max(
                    2, int(round(float(order["atr_period"]) * factor)))
    if int(execution.get("expiry_bars", 0) or 0) > 0:
        factor = 1.0 + rng.uniform(-pct / 100.0, pct / 100.0)
        execution["expiry_bars"] = max(1, int(round(
            float(execution["expiry_bars"]) * factor)))
    return out


def perturb_price_noise(ctx: Context, rng: np.random.Generator,
                        sigma: float) -> Context:
    """Add multiplicative Gaussian noise to the H/L/C series.

    ``sigma`` is a fraction, e.g. ``0.0008`` for 0.08%.  Open prices are left
    untouched; high/low are re-clamped so the stressed bars stay valid OHLC.
    """
    sigma = max(0.0, float(sigma))

    def noisy(values: np.ndarray) -> np.ndarray:
        return values * (1.0 + rng.normal(0.0, sigma, len(values)))

    tf = ctx.tf_df.copy()
    m1_high = noisy(ctx.m1_high)
    m1_low = noisy(ctx.m1_low)
    m1_close = noisy(ctx.m1_close)
    tf["high"] = noisy(tf["high"].to_numpy(dtype=np.float64))
    tf["low"] = noisy(tf["low"].to_numpy(dtype=np.float64))
    tf["close"] = noisy(tf["close"].to_numpy(dtype=np.float64))

    m1_high = np.maximum(m1_high, np.maximum(ctx.m1_open, m1_close))
    m1_low = np.minimum(m1_low, np.minimum(ctx.m1_open, m1_close))
    tf["high"] = np.maximum(tf["high"], np.maximum(tf["open"], tf["close"]))
    tf["low"] = np.minimum(tf["low"], np.minimum(tf["open"], tf["close"]))

    return replace(ctx, tf_df=tf, m1_high=m1_high, m1_low=m1_low,
                   m1_close=m1_close)


@dataclass
class _PriceShape:
    log_returns: np.ndarray
    open_gap: np.ndarray
    high_ratio: np.ndarray
    low_ratio: np.ndarray
    first_close: float
    n_tf: int
    starts_v: np.ndarray
    ends_v: np.ndarray
    valid_mask: np.ndarray
    fill_pos: np.ndarray


def price_shape(ctx: Context) -> _PriceShape:
    """Precompute the invariant pieces used by Monte Carlo path synthesis."""
    close = ctx.m1_close
    first = float(close[0]) if len(close) else 1.0
    prev = np.empty_like(close)
    prev[0] = first
    prev[1:] = close[:-1]
    safe_prev = np.where(prev == 0, first, prev)
    safe_close = np.where(close == 0, first, close)
    idx = ctx.m1_tf_idx
    n_tf = len(ctx.tf_ts)
    starts = np.searchsorted(idx, np.arange(n_tf), side="left")
    ends = np.searchsorted(idx, np.arange(n_tf), side="right")
    valid = ends > starts
    starts_v = starts[valid]
    ends_v = ends[valid]
    valid_idx = np.flatnonzero(valid)
    if len(valid_idx):
        pos = np.searchsorted(valid_idx, np.arange(n_tf), side="right") - 1
        pos = np.clip(pos, 0, len(valid_idx) - 1)
        fill_pos = valid_idx[pos]
    else:
        fill_pos = np.zeros(n_tf, dtype=np.int64)
    log_returns = np.nan_to_num(
        np.diff(np.log(np.where(close > 0, close, np.nan))),
        nan=0.0, posinf=0.0, neginf=0.0)
    return _PriceShape(
        log_returns=log_returns,
        open_gap=ctx.m1_open / safe_prev,
        high_ratio=ctx.m1_high / safe_close,
        low_ratio=ctx.m1_low / safe_close,
        first_close=first,
        n_tf=n_tf,
        starts_v=starts_v,
        ends_v=ends_v,
        valid_mask=valid,
        fill_pos=fill_pos,
    )


def synthetic_context(ctx: Context, shape: _PriceShape,
                      log_returns: np.ndarray) -> Context:
    """Build a Context whose M1 prices follow ``log_returns``.

    The original intrabar shape (open gap, high/close, low/close) is preserved,
    so indicators see a coherent synthetic market and execution still walks
    realistic M1 highs and lows.
    """
    n = len(ctx.m1_close)
    if n == 0:
        return ctx
    close = np.empty(n, dtype=np.float64)
    close[0] = shape.first_close
    if n > 1:
        r = np.asarray(log_returns, dtype=np.float64)[:n - 1]
        if len(r) < n - 1:
            r = np.resize(r, n - 1)
        close[1:] = shape.first_close * np.exp(np.cumsum(r))
    prev = np.empty_like(close)
    prev[0] = close[0]
    prev[1:] = close[:-1]
    open_ = prev * shape.open_gap
    high = close * shape.high_ratio
    low = close * shape.low_ratio
    high = np.maximum(high, np.maximum(open_, close))
    low = np.minimum(low, np.minimum(open_, close))

    if len(shape.starts_v):
        tf_open_v = open_[shape.starts_v]
        tf_close_v = close[shape.ends_v - 1]
        tf_high_v = np.maximum.reduceat(high, shape.starts_v)
        tf_low_v = np.minimum.reduceat(low, shape.starts_v)
    else:
        tf_open_v = np.array([close[-1]])
        tf_close_v = np.array([close[-1]])
        tf_high_v = np.array([close[-1]])
        tf_low_v = np.array([close[-1]])
    fill = shape.fill_pos
    tf_open = tf_open_v[fill][:shape.n_tf]
    tf_close = tf_close_v[fill][:shape.n_tf]
    tf_high = tf_high_v[fill][:shape.n_tf]
    tf_low = tf_low_v[fill][:shape.n_tf]
    tf_df = pd.DataFrame({
        "open": tf_open, "high": tf_high, "low": tf_low,
        "close": tf_close, "volume": np.ones(shape.n_tf, dtype=np.float64),
    })
    return replace(ctx, tf_df=tf_df, m1_open=open_, m1_high=high,
                   m1_low=low, m1_close=close)


def block_bootstrap_returns(shape: _PriceShape, rng: np.random.Generator,
                            block_size: int) -> np.ndarray:
    r = shape.log_returns
    n = len(r)
    if n == 0:
        return r
    block = max(1, min(int(block_size), n))
    blocks = int(math.ceil(n / block))
    high = n - block
    starts = (rng.integers(0, high + 1, blocks) if high > 0
              else np.zeros(blocks, dtype=np.int64))
    parts = [r[int(s):int(s) + block] for s in starts]
    return np.concatenate(parts)[:n]


@njit(cache=True, nogil=True)
def _garch_loop(normals: np.ndarray, omega: float, alpha: float,
                beta: float, var0: float) -> np.ndarray:
    out = np.empty_like(normals)
    var = max(var0, 1e-12)
    for i in range(len(normals)):
        shock = math.sqrt(var) * normals[i]
        out[i] = shock
        var = omega + alpha * shock * shock + beta * var
        if var < 1e-12:
            var = 1e-12
    return out


def garch_returns(shape: _PriceShape, rng: np.random.Generator) -> np.ndarray:
    """Simple GARCH(1,1) synthetic returns with fixed, stable coefficients.

    The fit is variance-targeted; alpha/beta are deliberately conservative
    because the purpose is stress generation, not volatility forecasting.
    """
    r = shape.log_returns[np.isfinite(shape.log_returns)]
    if len(r) == 0:
        return shape.log_returns
    mean = float(r.mean())
    eps = r - mean
    var = float(eps.var())
    alpha, beta = 0.08, 0.90
    omega = max(var * (1.0 - alpha - beta), 1e-12)
    normals = rng.standard_normal(len(shape.log_returns))
    shocks = _garch_loop(normals, omega, alpha, beta, var)
    return mean + shocks


def shuffled_max_drawdowns(pnls: np.ndarray, balance: float,
                           rounds: int, rng: np.random.Generator) -> np.ndarray:
    """Max drawdown (%) for ``rounds`` random permutations of trade returns."""
    pnls = np.asarray(pnls, dtype=np.float64)
    if len(pnls) < 2:
        return np.zeros(rounds, dtype=np.float64)
    prior = np.concatenate(([0.0], np.cumsum(pnls)[:-1]))
    equity_before = balance + prior
    returns = np.divide(pnls, equity_before,
                        out=np.zeros_like(pnls),
                        where=np.abs(equity_before) > 1e-9)
    draws = rng.permuted(np.tile(returns, (rounds, 1)), axis=1)
    equity = balance * np.cumprod(1.0 + draws, axis=1)
    curve = np.concatenate(
        (np.full((rounds, 1), balance, dtype=np.float64), equity), axis=1)
    peak = np.maximum.accumulate(curve, axis=1)
    dd = np.divide(peak - curve, peak, out=np.zeros_like(curve),
                   where=peak > 0)
    return dd.max(axis=1) * 100.0
