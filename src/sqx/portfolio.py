"""Institutional-style portfolio composer for stress-tested strategy banks.

Strategies are selected with a monthly P&L correlation limit. Candidate
weights are then built from an equal baseline, bounded risk parity, constrained
minimum variance and maximum Sharpe optimizers, and bounded weight shuffles.
The covariance matrix is shrunk toward its diagonal to reduce estimation noise.
Every candidate is evaluated on full history and on a held-out out-of-sample
tail, with optional volatility targeting, trade-shuffle drawdown, prop-firm
simulation and risk-contribution reporting.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from .bars import BARS
from .instruments import infer as infer_instrument
from .settings import bank_dir
from .statistics import alpha_beta, block_bootstrap_drawdown
from .store import store

TRADING_DAYS = 252
MAX_LEVERAGE = 2.0
MAX_STRATEGIES = 200
DEFAULT_BASE = 10000.0
DAILY_CORR_MIN_OBS = 60


# ------------------------------------------------------------------ data load
def _daily_returns(bank_id: str, strategy_id: str, base: float) -> pd.Series | None:
    path = bank_dir(bank_id) / f"{strategy_id}_equity.parquet"
    if not path.exists():
        return None
    try:
        df = pd.read_parquet(path)
    except Exception:  # noqa: BLE001
        return None
    if df.empty or "equity" not in df.columns or "ts" not in df.columns:
        return None
    eq = df.assign(ts=pd.to_datetime(df["ts"])) \
           .set_index("ts")["equity"].astype(float).sort_index()
    eq = eq[~eq.index.duplicated(keep="last")]
    if len(eq) < 5:
        return None
    rets = eq.pct_change()
    if base > 0:
        rets.iloc[0] = eq.iloc[0] / base - 1.0
    return rets.replace([np.inf, -np.inf], np.nan).dropna()


def _monthly(returns: pd.Series) -> pd.Series:
    return (1.0 + returns).groupby(returns.index.to_period("M")).prod() - 1.0


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


def _symbol_daily_frame(symbol: str) -> pd.DataFrame | None:
    """Daily OHLCV for a symbol: D1 bars if present, else M1 summed by day."""
    if not symbol:
        return None
    frame = None
    tf = "D1"
    for tf in ("D1", "M1"):
        try:
            frame = BARS.read(symbol, tf)
            break
        except Exception:  # noqa: BLE001 - optional external data
            frame = None
    if (frame is None or frame.empty or "ts" not in frame.columns
            or "close" not in frame.columns):
        return None
    out = frame.copy()
    out["ts"] = pd.to_datetime(out["ts"])
    out = out.set_index("ts").sort_index()
    if tf != "D1":
        agg = out[["open", "high", "low", "close"]].resample("1D").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last"})
        if "volume" in out.columns:
            agg["volume"] = pd.to_numeric(out["volume"], errors="coerce") \
                .resample("1D").sum()
        out = agg.dropna(subset=["close"])
    out.index = pd.to_datetime(out.index).normalize()
    return out[~out.index.duplicated(keep="last")]


def _benchmark_series(symbol: str, index: pd.Index) -> pd.Series | None:
    if not symbol:
        return None
    frame = _symbol_daily_frame(symbol)
    if frame is None:
        return None
    close = pd.to_numeric(frame["close"], errors="coerce").dropna()
    rets = close.pct_change().dropna()
    target = pd.to_datetime(index).normalize()
    aligned = rets.reindex(target)
    if int(aligned.notna().sum()) < 20:
        return None
    aligned = aligned.fillna(0.0)
    aligned.index = index
    return aligned


def _capacity_estimate(symbols: list[str],
                       participation_rate: float = 0.01) -> dict[str, Any]:
    """Simple liquidity capacity from average daily volume.

    Volume is treated in instrument volume units.  The estimate is
    ``ADV * participation_rate`` converted to account-currency notional via
    contract size and last close.  It is a screening estimate, not a full
    market-impact model.
    """
    rate = max(0.0001, min(0.5, float(participation_rate or 0.01)))
    base = {"valid": False, "participation_rate": rate, "limited_by": None,
            "capacity_volume": 0.0, "capacity_notional": 0.0,
            "symbols": {}, "reason": None}
    unique = sorted({str(s).upper() for s in symbols if str(s).strip()})
    if not unique:
        base["reason"] = "no symbols"
        return base
    details: dict[str, dict[str, float]] = {}
    candidates: list[tuple[float, str]] = []
    for sym in unique:
        frame = _symbol_daily_frame(sym)
        if frame is None or "volume" not in frame.columns:
            base["reason"] = f"no daily volume for {sym}"
            return base
        vol = pd.to_numeric(frame["volume"], errors="coerce").dropna()
        close = pd.to_numeric(frame["close"], errors="coerce").dropna()
        if vol.empty or float(vol.mean()) <= 0 or close.empty or float(close.iloc[-1]) <= 0:
            base["reason"] = f"no usable volume for {sym}"
            return base
        adv = float(vol.mean())
        price = float(close.iloc[-1])
        inst = infer_instrument(sym)
        contract = float(inst.get("contract_size") or 1.0)
        if inst.get("conversion") == "static":
            contract *= float(inst.get("conversion_rate") or 1.0)
        cap_volume = adv * rate
        cap_notional = cap_volume * contract * price
        details[sym] = {
            "avg_daily_volume": round(adv, 2),
            "last_price": round(price, 5),
            "capacity_volume": round(cap_volume, 2),
            "capacity_notional": round(cap_notional, 2),
        }
        candidates.append((cap_notional, sym))
    best_notional, limited = min(candidates)
    return {
        "valid": True,
        "participation_rate": rate,
        "limited_by": limited,
        "capacity_volume": details[limited]["capacity_volume"],
        "capacity_notional": round(best_notional, 2),
        "symbols": details,
        "reason": None,
    }


# ------------------------------------------------------------------- metrics
def _metrics(returns: pd.Series) -> dict[str, Any]:
    empty = {
        "net_return": 0.0, "ann_return": 0.0, "ann_vol": 0.0, "sharpe": 0.0,
        "sortino": 0.0, "max_dd": 0.0, "return_dd": 0.0, "calmar": 0.0,
        "monthly_win_rate": 0.0, "best_month": 0.0, "worst_month": 0.0,
        "max_daily_loss": 0.0, "var95_daily": 0.0, "var95_monthly": 0.0,
        "best_day_share": 100.0, "active_days": 0, "last_6m_return": 0.0,
        "max_dd_6m": 0.0, "underwater_days": 0, "risk_stability": 0.0,
        "expected_shortfall_daily": 0.0, "worst_window_60d": 0.0,
        "months": 0, "exposure": 1.0, "avg_corr": 0.0,
    }
    if len(returns) < 2:
        return empty
    equity = (1.0 + returns).cumprod()
    net = float(equity.iloc[-1] - 1.0)
    years = max(len(returns) / TRADING_DAYS, 1.0 / TRADING_DAYS)
    ann = (1.0 + net) ** (1.0 / years) - 1.0 if net > -1.0 else -1.0
    std = float(returns.std(ddof=1))
    vol = std * np.sqrt(TRADING_DAYS)
    sharpe = (float(returns.mean()) / std * np.sqrt(TRADING_DAYS)) if std > 0 else 0.0
    downside = returns[returns < 0]
    dstd = float(downside.std(ddof=1)) if len(downside) > 1 else 0.0
    sortino = (float(returns.mean()) / dstd * np.sqrt(TRADING_DAYS)) if dstd > 0 else 0.0
    dd = 1.0 - equity / equity.cummax()
    max_dd = float(dd.max())
    retdd = (net / max_dd) if max_dd > 0 else (999.0 if net > 0 else 0.0)
    calmar = (ann / max_dd) if max_dd > 0 else (999.0 if ann > 0 else 0.0)
    monthly = _monthly(returns)

    # Prop-firm / Darwinex style tail and consistency measures.
    max_daily_loss = max(0.0, -float(returns.min())) * 100.0
    var95_daily = max(0.0, -float(np.percentile(returns.to_numpy(), 5))) * 100.0
    var95_monthly = (max(0.0, -float(np.percentile(monthly.to_numpy(), 5))) * 100.0
                     if len(monthly) > 1 else 0.0)
    tail_cut = float(np.percentile(returns.to_numpy(), 5))
    tail = returns[returns <= tail_cut]
    expected_shortfall = (max(0.0, -float(tail.mean())) * 100.0
                          if len(tail) else 0.0)
    if len(returns) > 60:
        eqv = (1.0 + returns).cumprod().to_numpy()
        base_window = np.where(eqv[:-60] == 0, np.nan, eqv[:-60])
        ratios = eqv[60:] / base_window - 1.0
        finite = ratios[np.isfinite(ratios)]
        worst_window = (float(finite.min()) * 100.0 if finite.size
                        else net * 100.0)
    else:
        worst_window = net * 100.0
    gross_profit = float(returns[returns > 0].sum())
    best_day_share = (float(returns.max()) / gross_profit * 100.0
                      if gross_profit > 1e-12 else 100.0)
    active_days = int((returns.abs() > 1e-9).sum())

    cutoff = returns.index.max() - pd.DateOffset(months=6)
    recent = returns[returns.index > cutoff]
    if len(recent) > 1:
        eq6 = (1.0 + recent).cumprod()
        max_dd_6m = float((1.0 - eq6 / eq6.cummax()).max()) * 100.0
        last_6m = float(eq6.iloc[-1] - 1.0) * 100.0
    else:
        max_dd_6m = max_dd * 100.0
        last_6m = 0.0

    peak = float(equity.iloc[0])
    last_high = equity.index[0]
    underwater = 0
    for ts, value in equity.items():
        if float(value) >= peak:
            peak = float(value)
            last_high = ts
        else:
            underwater = max(underwater, (ts - last_high).days)

    rolling = returns.rolling(63).std().dropna()
    if len(rolling) > 2 and float(rolling.mean()) > 1e-12:
        stability = _clamp(1.0 - float(rolling.std(ddof=1)) / float(rolling.mean())) * 100.0
    else:
        stability = 0.0

    return {
        "net_return": round(net * 100, 2),
        "ann_return": round(float(ann) * 100, 2),
        "ann_vol": round(float(vol) * 100, 2),
        "sharpe": round(float(sharpe), 3),
        "sortino": round(float(sortino), 3),
        "max_dd": round(max_dd * 100, 2),
        "return_dd": round(float(retdd), 3),
        "calmar": round(float(calmar), 3),
        "monthly_win_rate": round(float((monthly > 0).mean()) * 100, 1)
        if len(monthly) else 0.0,
        "best_month": round(float(monthly.max()) * 100, 2) if len(monthly) else 0.0,
        "worst_month": round(float(monthly.min()) * 100, 2) if len(monthly) else 0.0,
        "max_daily_loss": round(max_daily_loss, 2),
        "var95_daily": round(var95_daily, 2),
        "var95_monthly": round(var95_monthly, 2),
        "expected_shortfall_daily": round(expected_shortfall, 2),
        "worst_window_60d": round(worst_window, 2),
        "best_day_share": round(best_day_share, 1),
        "active_days": active_days,
        "last_6m_return": round(last_6m, 2),
        "max_dd_6m": round(max_dd_6m, 2),
        "underwater_days": int(underwater),
        "risk_stability": round(stability, 1),
        "months": int(len(monthly)),
        "exposure": 1.0,
        "avg_corr": 0.0,
    }


def _avg_pair_corr(corr: pd.DataFrame, ids: list[str]) -> float:
    vals = []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if a in corr.index and b in corr.columns:
                c = corr.loc[a, b]
                if np.isfinite(c):
                    vals.append(float(c))
    return float(np.mean(vals)) if vals else 0.0


def _shrunk_cov(sub: pd.DataFrame) -> tuple[np.ndarray, float]:
    """Annualised Ledoit-Wolf covariance matrix shrunk toward its diagonal.

    Returns ``(covariance, shrinkage)``.  Shrinkage keeps the optimizer and
    risk contribution numbers stable when strategies are correlated or the
    history is short.
    """
    ids = list(sub.columns)
    n = len(ids)
    if n == 0:
        return np.zeros((0, 0), dtype=float), 0.0
    x = np.nan_to_num(sub[ids].to_numpy(dtype=float), nan=0.0,
                      posinf=0.0, neginf=0.0)
    t = x.shape[0]
    if t < 2:
        return np.eye(n, dtype=float) * 1e-8, 1.0
    xc = x - x.mean(axis=0)
    sample = (xc.T @ xc) / float(t)
    mu = float(np.trace(sample)) / n
    target = mu * np.eye(n, dtype=float)
    x2 = xc * xc
    phi_mat = (x2.T @ x2) / float(t) - sample * sample
    pi = float(np.sum(phi_mat))
    rho = float(np.sum(np.diag(phi_mat)))
    gamma = float(np.sum((target - sample) ** 2))
    if gamma <= 1e-18:
        shrink = 0.0
    else:
        shrink = max(0.0, min(1.0, (pi - rho) / (float(t) * gamma)))
    cov = (1.0 - shrink) * sample + shrink * target
    cov = 0.5 * (cov + cov.T)
    return cov * TRADING_DAYS, shrink


def _objective_score(w: np.ndarray, mu: np.ndarray, cov: np.ndarray,
                     objective: str) -> float:
    variance = float(w @ cov @ w)
    if objective == "min_variance":
        return -max(variance, 0.0)
    vol = float(np.sqrt(max(variance, 1e-18)))
    return float(w @ mu) / vol


def _optimize_weights(sub: pd.DataFrame, bounds: dict[str, tuple[float, float]],
                      objective: str,
                      groups: dict[str, str] | None = None,
                      group_caps: dict[str, float] | None = None
                      ) -> dict[str, float]:
    """Projected-gradient optimizer with hard weight bounds and full investment."""
    ids = list(sub.columns)
    n = len(ids)
    if n == 0:
        return {}
    if n == 1:
        if (group_caps and groups
                and group_caps.get(groups.get(ids[0], ""), 1.0) < 1.0 - 1e-9):
            raise ValueError("A single strategy cannot meet the symbol weight cap")
        return {ids[0]: 1.0}
    cov, _ = _shrunk_cov(sub)
    x = np.nan_to_num(sub[ids].to_numpy(dtype=float), nan=0.0,
                      posinf=0.0, neginf=0.0)
    mu = x.mean(axis=0) * TRADING_DAYS
    w = np.array(_project_weights(
        ids, {sid: 1.0 / n for sid in ids}, bounds, groups, group_caps),
        dtype=float)

    def project(values: np.ndarray) -> np.ndarray:
        raw = {ids[i]: float(max(0.0, values[i])) for i in range(n)}
        return np.array(_project_weights(
            ids, raw, bounds, groups, group_caps), dtype=float)

    def gradient(vec: np.ndarray) -> np.ndarray:
        variance = max(float(vec @ cov @ vec), 1e-18)
        if objective == "min_variance":
            return -2.0 * (cov @ vec)
        vol = float(np.sqrt(variance))
        mean = float(vec @ mu)
        return mu / vol - mean * (cov @ vec) / (vol ** 3)

    current = _objective_score(w, mu, cov, objective)
    scale = max(1e-6, float(np.max(np.abs(np.diag(cov)))),
                float(np.max(np.abs(mu))))
    step = 0.25 / scale
    for _ in range(220):
        grad = gradient(w)
        if float(np.max(np.abs(grad))) < 1e-10:
            break
        improved = False
        trial_step = step
        for _ in range(18):
            candidate = project(w + trial_step * grad)
            score = _objective_score(candidate, mu, cov, objective)
            if score > current + 1e-12:
                w, current = candidate, score
                step = min(trial_step * 1.15, 10.0 / scale)
                improved = True
                break
            trial_step *= 0.5
        if not improved:
            step *= 0.5
            if step < 1e-10 / scale:
                break
    return {sid: float(w[i]) for i, sid in enumerate(ids)}


def _risk_parity_weights(sub: pd.DataFrame,
                         bounds: dict[str, tuple[float, float]] | None = None,
                         groups: dict[str, str] | None = None,
                         group_caps: dict[str, float] | None = None
                         ) -> dict[str, float]:
    """Equal risk contribution weights from the shrunk covariance matrix."""
    ids = list(sub.columns)
    n = len(ids)
    if n == 0:
        return {}
    if n == 1:
        if (group_caps and groups
                and group_caps.get(groups.get(ids[0], ""), 1.0) < 1.0 - 1e-9):
            raise ValueError("A single strategy cannot meet the symbol weight cap")
        return {ids[0]: 1.0}
    cov, _ = _shrunk_cov(sub)
    diag = np.diag(cov)
    if np.all(diag <= 0):
        x = np.full(n, 1.0 / n)
    else:
        x = 1.0 / np.maximum(diag, 1e-18)
        x = x / x.sum()
        for _ in range(200):
            port_var = float(x @ cov @ x)
            if port_var <= 1e-18:
                break
            marginal = cov @ x
            contrib = x * marginal
            target = port_var / n
            x = x * np.sqrt(target / np.maximum(contrib, 1e-18))
            total = x.sum()
            if total <= 1e-18:
                break
            x = x / total
    if bounds:
        x = np.array(_project_weights(
            ids, {sid: float(x[i]) for i, sid in enumerate(ids)}, bounds,
            groups, group_caps))
    return {sid: float(w) for sid, w in zip(ids, x)}


def _risk_contributions(weights: dict[str, float],
                        daily: pd.DataFrame) -> dict[str, float]:
    """Share of portfolio variance contributed by each strategy."""
    ids = [sid for sid in weights if sid in daily.columns]
    if not ids:
        return {}
    w = np.array([float(weights[sid]) for sid in ids], dtype=float)
    cov, _ = _shrunk_cov(daily[ids])
    port_var = float(w @ cov @ w)
    if port_var <= 1e-18:
        return {sid: round(1.0 / len(ids), 4) for sid in ids}
    contrib = w * (cov @ w) / port_var
    total = float(contrib.sum())
    if abs(total) > 1e-12:
        contrib = contrib / total
    return {sid: round(float(v), 4) for sid, v in zip(ids, contrib)}


def _diversification_ratio(weights: dict[str, float],
                           daily: pd.DataFrame) -> float:
    ids = [sid for sid in weights if sid in daily.columns]
    if not ids:
        return 1.0
    w = np.array([float(weights[sid]) for sid in ids], dtype=float)
    cov, _ = _shrunk_cov(daily[ids])
    port_var = float(w @ cov @ w)
    if port_var <= 1e-18:
        return 1.0
    port_vol = float(np.sqrt(max(port_var, 1e-18)))
    weighted_vol = float(np.sum(np.abs(w) * np.sqrt(
        np.maximum(np.diag(cov), 0.0))))
    return weighted_vol / port_vol


def _inverse_vol_weights(ids: list[str], daily: pd.DataFrame) -> dict[str, float]:
    """Internal helper only: used to score how a candidate adds to a basket."""
    n = len(ids)
    vols = {sid: float(daily[sid].std(ddof=1)) for sid in ids}
    if all(v <= 1e-12 for v in vols.values()):
        return {sid: 1.0 / n for sid in ids}
    inv = {sid: (1.0 / vols[sid] if vols[sid] > 0 else 0.0) for sid in ids}
    total = sum(inv.values()) or n
    return {sid: (inv[sid] / total if total else 1.0 / n) for sid in ids}


def _normalize_bounds(ids: list[str],
                      raw: dict[str, Any] | None) -> dict[str, tuple[float, float]]:
    """Per-strategy minimum and maximum weight as fractions of 100%."""
    raw = raw or {}
    out: dict[str, tuple[float, float]] = {}
    for sid in ids:
        value = raw.get(sid)
        if isinstance(value, dict):
            try:
                lo = float(value.get("min", 0.0) or 0.0)
                hi = float(value.get("max", 1.0))
            except (TypeError, ValueError):
                lo, hi = 0.0, 1.0
        elif isinstance(value, (list, tuple)) and len(value) == 2:
            try:
                lo, hi = float(value[0]), float(value[1])
            except (TypeError, ValueError):
                lo, hi = 0.0, 1.0
        else:
            lo, hi = 0.0, 1.0
        lo = max(0.0, min(1.0, lo))
        hi = max(0.0, min(1.0, hi))
        if hi < lo:
            lo, hi = hi, lo
        out[sid] = (lo, hi)
    if ids:
        if sum(lo for lo, _ in out.values()) > 1.0 + 1e-9:
            raise ValueError(
                "The minimum weights add up to more than 100%. Lower the minimums.")
        if sum(hi for _, hi in out.values()) < 1.0 - 1e-9:
            raise ValueError(
                "The maximum weights add up to less than 100%. Raise the maximums.")
    return out


def _group_caps_ok(ids: list[str], weights: dict[str, float] | list[float],
                   groups: dict[str, str] | None,
                   group_caps: dict[str, float] | None) -> bool:
    if not groups or not group_caps:
        return True
    values = (weights if isinstance(weights, dict) else
              {sid: float(weights[i]) for i, sid in enumerate(ids)})
    totals: dict[str, float] = {}
    for sid in ids:
        g = groups.get(sid, "")
        totals[g] = totals.get(g, 0.0) + float(values.get(sid, 0.0))
    for g, cap in group_caps.items():
        if totals.get(g, 0.0) > cap + 1e-6:
            return False
    return True


def _enforce_group_caps(ids: list[str], w: list[float],
                        lo: list[float], hi: list[float],
                        groups: dict[str, str],
                        group_caps: dict[str, float]) -> list[float]:
    """Reduce over-cap groups and move the weight to strategies with room."""
    w = list(w)
    for _ in range(250):
        for g, cap in group_caps.items():
            members = [i for i, sid in enumerate(ids)
                       if groups.get(sid, "") == g]
            total = sum(w[i] for i in members)
            if total > cap + 1e-12:
                excess = total - cap
                rooms = [w[i] - lo[i] for i in members]
                room_total = sum(rooms)
                if room_total > 1e-12:
                    take = min(excess, room_total)
                    for i, room in zip(members, rooms):
                        if room > 0:
                            w[i] -= take * (room / room_total)
        diff = 1.0 - sum(w)
        if diff > 1e-12:
            for i, sid in enumerate(ids):
                if diff <= 1e-12:
                    break
                room = hi[i] - w[i]
                g = groups.get(sid, "")
                if g in group_caps:
                    used = sum(w[j] for j, other in enumerate(ids)
                               if groups.get(other, "") == g)
                    room = min(room, group_caps[g] - used)
                if room > 1e-12:
                    add = min(room, diff)
                    w[i] += add
                    diff -= add
        elif diff < -1e-12:
            for i in range(len(ids)):
                if diff >= -1e-12:
                    break
                room = w[i] - lo[i]
                if room > 1e-12:
                    take = min(room, -diff)
                    w[i] -= take
                    diff += take
        if (abs(1.0 - sum(w)) <= 1e-10
                and _group_caps_ok(ids, w, groups, group_caps)):
            break
    if not _group_caps_ok(ids, w, groups, group_caps):
        raise ValueError(
            "max_symbol_weight cannot be met with the selected strategies; "
            "raise it or add strategies from other symbols")
    total = sum(w)
    if total > 0 and abs(total - 1.0) > 1e-12:
        w = [value / total for value in w]
    return w


def _project_weights(ids: list[str], raw: dict[str, float],
                     bounds: dict[str, tuple[float, float]],
                     groups: dict[str, str] | None = None,
                     group_caps: dict[str, float] | None = None) -> list[float]:
    """Clamp and redistribute weights so they respect bounds and sum to 1."""
    n = len(ids)
    if not n:
        return []
    lo = [bounds[sid][0] for sid in ids]
    hi = [bounds[sid][1] for sid in ids]
    w = [max(lo[i], min(hi[i], float(raw.get(sid, 1.0 / n))))
         for i, sid in enumerate(ids)]
    for _ in range(80):
        diff = 1.0 - sum(w)
        if abs(diff) < 1e-12:
            break
        if diff > 0:
            room = [hi[i] - w[i] for i in range(n)]
        else:
            room = [w[i] - lo[i] for i in range(n)]
        total = sum(room)
        if total <= 1e-12:
            break
        for i in range(n):
            if room[i] > 0:
                w[i] += diff * (room[i] / total)
        w = [max(lo[i], min(hi[i], w[i])) for i in range(n)]
    diff = 1.0 - sum(w)
    if abs(diff) > 1e-12:
        order = range(n) if diff < 0 else range(n - 1, -1, -1)
        for i in order:
            if diff > 0 and w[i] < hi[i] - 1e-12:
                step = min(diff, hi[i] - w[i])
                w[i] += step
                diff -= step
            elif diff < 0 and w[i] > lo[i] + 1e-12:
                step = min(-diff, w[i] - lo[i])
                w[i] -= step
                diff += step
            if abs(diff) < 1e-12:
                break
    total = sum(w)
    if total > 0 and abs(total - 1.0) > 1e-12:
        w = [value / total for value in w]
    if groups and group_caps:
        w = _enforce_group_caps(ids, w, lo, hi, groups, group_caps)
    return w


def _equal_allowed(ids: list[str],
                   bounds: dict[str, tuple[float, float]],
                   groups: dict[str, str] | None = None,
                   group_caps: dict[str, float] | None = None) -> bool:
    if not ids:
        return False
    target = 1.0 / len(ids)
    if not all(lo - 1e-9 <= target <= hi + 1e-9
               for lo, hi in (bounds[sid] for sid in ids)):
        return False
    return _group_caps_ok(ids, {sid: target for sid in ids}, groups, group_caps)


def _next_shuffled_weights(ids: list[str], w: list[float],
                           bounds: dict[str, tuple[float, float]],
                           rng: np.random.Generator) -> list[float]:
    """Move weight between random pairs while staying inside every bound."""
    n = len(ids)
    if n < 2:
        return list(w)
    lo = [bounds[sid][0] for sid in ids]
    hi = [bounds[sid][1] for sid in ids]
    done = 0
    steps = max(12, n * 8)
    for _ in range(steps * 6):
        if done >= steps:
            break
        i, j = rng.choice(n, size=2, replace=False)
        if rng.random() < 0.5:
            i, j = j, i
        cap = min(w[i] - lo[i], hi[j] - w[j])
        if cap <= 1e-9:
            continue
        amount = float(rng.uniform(0.0, cap))
        if amount <= 1e-9:
            continue
        w[i] -= amount
        w[j] += amount
        done += 1
    return w


def _correlation_clusters(ids: list[str], corr: pd.DataFrame,
                          threshold: float) -> list[list[str]]:
    """Group strategies connected by strong absolute daily correlation."""
    parent = {sid: sid for sid in ids}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    limit = abs(float(threshold))
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if a in corr.index and b in corr.columns:
                c = corr.loc[a, b]
                if np.isfinite(c) and abs(float(c)) >= limit:
                    union(a, b)
    groups: dict[str, list[str]] = {}
    for sid in ids:
        groups.setdefault(find(sid), []).append(sid)
    return list(groups.values())


def _equity_points(returns: pd.Series) -> list[dict[str, Any]]:
    if returns.empty:
        return []
    equity = (1.0 + returns).cumprod() * 100.0
    monthly = equity.groupby(equity.index.to_period("M")).last().dropna()
    return [{"ts": ts.to_timestamp(how="end").strftime("%Y-%m-%d"),
             "equity": round(float(v), 2)}
            for ts, v in monthly.items()]


DEFAULT_PROP_RULES = {
    "profit_target_pct": 10.0,
    "max_daily_loss_pct": 5.0,
    "max_total_loss_pct": 10.0,
    "min_trading_days": 0,
    "max_days": 30,
    "rounds": 1000,
}


def normalize_prop_rules(rules: dict[str, Any] | None) -> dict[str, Any]:
    raw = rules or {}
    out = dict(DEFAULT_PROP_RULES)
    def number(key: str, lo: float, hi: float, integer: bool = False):
        try:
            value = float(raw.get(key, out[key]))
        except (TypeError, ValueError):
            return
        value = max(lo, min(hi, value))
        out[key] = int(round(value)) if integer else value
    number("profit_target_pct", 0.1, 1000.0)
    number("max_daily_loss_pct", 0.1, 100.0)
    number("max_total_loss_pct", 0.1, 100.0)
    number("min_trading_days", 0, 365, integer=True)
    number("max_days", 1, 1000, integer=True)
    number("rounds", 50, 20000, integer=True)
    return out


def _trade_shuffle(trades_by_id: dict[str, Any] | None,
                   ids: list[str], weights: dict[str, float],
                   exposure: float, base: float,
                   strategy_bases: dict[str, float] | None,
                   rounds: int, seed: int) -> dict[str, Any]:
    """Shuffle the portfolio's combined trades to estimate tail drawdown."""
    result = {"valid": False, "rounds": int(rounds), "trades": 0,
              "mean": 0.0, "median": 0.0, "p05": 0.0, "p95": 0.0,
              "p99": 0.0, "max": 0.0}
    if not trades_by_id:
        return result
    parts: list[np.ndarray] = []
    for sid in ids:
        values = trades_by_id.get(sid)
        if values is None:
            continue
        arr = np.asarray(values, dtype=np.float64)
        arr = arr[np.isfinite(arr)]
        if len(arr) == 0:
            continue
        scale = float(weights.get(sid, 0.0)) * float(exposure)
        sid_base = float((strategy_bases or {}).get(sid, base) or base)
        if base > 0 and sid_base > 0:
            scale *= base / sid_base
        parts.append(arr * scale)
    if not parts:
        return result
    pnls = np.concatenate(parts)
    result["trades"] = int(len(pnls))
    if len(pnls) < 2:
        return result
    from .stress.prices import shuffled_max_drawdowns
    n_rounds = max(50, min(20000, int(rounds or 2000)))
    rng = np.random.default_rng(int(seed or 2026))
    dds = shuffled_max_drawdowns(pnls, float(base), n_rounds, rng)
    return {
        "valid": True, "rounds": n_rounds, "trades": int(len(pnls)),
        "mean": round(float(dds.mean()), 4),
        "median": round(float(np.percentile(dds, 50)), 4),
        "p05": round(float(np.percentile(dds, 5)), 4),
        "p95": round(float(np.percentile(dds, 95)), 4),
        "p99": round(float(np.percentile(dds, 99)), 4),
        "max": round(float(dds.max()), 4),
    }


def simulate_prop(returns: pd.Series, balance: float,
                  rules: dict[str, Any] | None, seed: int = 2026) -> dict[str, Any]:
    """Bootstrap historical daily returns and test a prop-firm rule set."""
    cfg = normalize_prop_rules(rules)
    empty = {
        "valid": False, "rounds": int(cfg["rounds"]), "pass_rate": 0.0,
        "passed": 0, "failed_daily_loss": 0, "failed_total_loss": 0,
        "timeout": 0, "median_days_to_pass": None,
        **{k: cfg[k] for k in ("profit_target_pct", "max_daily_loss_pct",
                               "max_total_loss_pct", "min_trading_days",
                               "max_days")},
    }
    if returns is None or len(returns) < 2 or balance <= 0:
        return empty
    hist = pd.to_numeric(returns, errors="coerce").replace(
        [np.inf, -np.inf], np.nan).dropna().to_numpy(dtype=np.float64)
    if len(hist) < 2:
        return empty
    rounds = int(cfg["rounds"])
    max_days = int(cfg["max_days"])
    target_eq = float(balance) * (1.0 + float(cfg["profit_target_pct"]) / 100.0)
    total_floor = float(balance) * (1.0 - float(cfg["max_total_loss_pct"]) / 100.0)
    daily_lim = float(cfg["max_daily_loss_pct"]) / 100.0
    min_days = int(cfg["min_trading_days"])
    rng = np.random.default_rng(int(seed or 2026))
    path = rng.choice(hist, size=(rounds, max_days), replace=True)
    passed = 0
    failed_daily = 0
    failed_total = 0
    timeout = 0
    pass_days: list[int] = []
    for r in range(rounds):
        equity = float(balance)
        outcome = "timeout"
        for d in range(max_days):
            prev = equity
            equity = prev * (1.0 + float(path[r, d]))
            if prev > 0 and (equity - prev) / prev <= -daily_lim:
                outcome = "daily"
                break
            if equity <= total_floor:
                outcome = "total"
                break
            if equity >= target_eq and (d + 1) >= min_days:
                outcome = "passed"
                pass_days.append(d + 1)
                break
        if outcome == "passed":
            passed += 1
        elif outcome == "daily":
            failed_daily += 1
        elif outcome == "total":
            failed_total += 1
        else:
            timeout += 1
    return {
        "valid": True, "rounds": rounds,
        "pass_rate": round(100.0 * passed / rounds, 1),
        "passed": passed,
        "failed_daily_loss": failed_daily,
        "failed_total_loss": failed_total,
        "timeout": timeout,
        "median_days_to_pass": (round(float(np.median(pass_days)), 1)
                                if pass_days else None),
        **{k: cfg[k] for k in ("profit_target_pct", "max_daily_loss_pct",
                               "max_total_loss_pct", "min_trading_days",
                               "max_days")},
    }


# ------------------------------------------------------------------- compose
def _rebalance_cost(ddf: pd.DataFrame, weights: dict[str, float],
                    cost_bps: float) -> dict[str, float]:
    """Monthly rebalance turnover from weight drift, and its cost in percent."""
    bps = max(0.0, float(cost_bps or 0.0))
    base = {"annual_turnover": 0.0, "annual_cost_pct": 0.0,
            "monthly_turnover": 0.0, "cost_bps": bps}
    ids = [sid for sid in weights if sid in ddf.columns]
    if bps <= 0 or not ids or len(ddf) < 2:
        return base
    monthly = ((1.0 + ddf[ids]).groupby(ddf.index.to_period("M")).prod()
               - 1.0)
    if len(monthly) < 2:
        return base
    target = pd.Series({sid: float(weights[sid]) for sid in ids})
    turnover = 0.0
    months = 0
    for _, row in monthly.iterrows():
        grown = target * (1.0 + row.reindex(ids).fillna(0.0))
        total = float(grown.sum())
        if total <= 0:
            break
        turnover += float((grown / total - target).abs().sum() / 2.0)
        months += 1
    per_month = turnover / max(1, months)
    annual = per_month * 12.0
    return {
        "annual_turnover": round(annual, 4),
        "annual_cost_pct": round(annual * bps / 100.0, 4),
        "monthly_turnover": round(per_month, 4),
        "cost_bps": bps,
    }


def _build_portfolios(daily: dict[str, pd.Series],
                      monthly: dict[str, pd.Series],
                      info: dict[str, dict[str, Any]], base: float, *,
                      max_corr: float, vol_target: float, min_months: int,
                      min_strategies: int, max_strategies: int,
                      profile_rules: dict[str, Any] | None = None,
                      trades_by_id: dict[str, Any] | None = None,
                      strategy_bases: dict[str, float] | None = None,
                      shuffle_rounds: int = 2000,
                      seed: int = 2026,
                      prop_rules: dict[str, Any] | None = None,
                      weight_bounds: dict[str, Any] | None = None,
                      weight_shuffles: int = 30,
                      exposure: float = 1.0,
                      use_vol_target: bool = False,
                      max_p95_dd: float = 0.0,
                      max_symbol_weight: float = 1.0,
                      cost_bps: float = 0.0,
                      benchmark_symbol: str = "",
                      participation_rate: float = 0.01,
                      **_ignored: Any) -> dict[str, Any]:
    """Select low-correlation strategies and compare bounded weight sets."""
    if not daily:
        raise ValueError(
            "None of the selected strategies has enough monthly history to compose")

    ids_all = list(daily)
    mdf = pd.concat(monthly, axis=1)
    display_corr = mdf.corr(min_periods=min_months)
    selection_frame = pd.concat(daily, axis=1)
    min_daily_obs = max(10, min(DAILY_CORR_MIN_OBS,
                                max(10, len(selection_frame) // 2)))
    corr = selection_frame.corr(min_periods=min_daily_obs)

    def _corr(a: str, b: str) -> float:
        if a in corr.index and b in corr.columns:
            c = corr.loc[a, b]
            if np.isfinite(c):
                return float(c)
        return float("nan")

    def _strength(sid: str) -> float:
        return float(info[sid]["sharpe"] or 0.0)

    def _conflict(sid: str, chosen: list[str]) -> tuple[str, float] | None:
        for other in chosen:
            c = _corr(sid, other)
            if np.isfinite(c) and abs(c) > max_corr:
                return other, c
        return None

    daily_frame = selection_frame.fillna(0.0)

    # Correlation clusters: one leader per cluster first, then fill remaining
    # slots by marginal portfolio benefit (Sharpe + diversification ratio).
    cluster_threshold = max(0.0, min(0.8, float(max_corr)))
    clusters = _correlation_clusters(ids_all, corr, cluster_threshold)
    cluster_of = {sid: idx for idx, members in enumerate(clusters)
                  for sid in members}
    ordered = sorted(ids_all, key=_strength, reverse=True)
    selected: list[str] = []
    used_clusters: set[int] = set()
    for sid in ordered:
        if max_strategies and len(selected) >= max_strategies:
            break
        cid = cluster_of.get(sid)
        if cid in used_clusters:
            continue
        conflict = _conflict(sid, selected)
        if conflict:
            continue
        selected.append(sid)
        if cid is not None:
            used_clusters.add(cid)
        info[sid]["included"] = True
        info[sid]["reason"] = "cluster leader"

    remaining = [sid for sid in ordered if sid not in selected]

    def _marginal_gain(sid: str) -> float:
        trial = selected + [sid]
        weights = _inverse_vol_weights(trial, daily_frame)
        div = _diversification_ratio(weights, daily_frame)
        rets = (daily_frame[trial] * pd.Series(weights)).sum(axis=1)
        std = float(rets.std(ddof=1))
        sharpe = (float(rets.mean()) / std * np.sqrt(TRADING_DAYS)
                  if std > 1e-12 else -1e9)
        return sharpe + div

    while remaining and (not max_strategies or len(selected) < max_strategies):
        best, best_gain = None, None
        for sid in remaining[:80]:
            if _conflict(sid, selected) is not None:
                continue
            gain = _marginal_gain(sid)
            if best_gain is None or gain > best_gain:
                best, best_gain = sid, gain
        if best is None:
            break
        selected.append(best)
        remaining.remove(best)
        info[best]["included"] = True
        info[best]["reason"] = "marginal risk contribution"

    for sid in ordered:
        if sid in selected:
            continue
        if max_strategies and len(selected) >= max_strategies:
            info[sid]["reason"] = "max strategies reached"
            continue
        conflict = _conflict(sid, selected)
        if conflict:
            info[sid]["reason"] = (f"daily correlation {conflict[1]:.2f} "
                                   f"with {conflict[0]}")
        else:
            info[sid]["reason"] = "not selected"

    if not selected:
        raise ValueError("No strategy survived the correlation limit")
    if min_strategies and len(selected) < min_strategies:
        raise ValueError(
            f"Only {len(selected)} strategies selected, need at least {min_strategies}")

    ddf = pd.concat({sid: daily[sid] for sid in selected}, axis=1).fillna(0.0)
    selected_corr = corr.loc[selected, selected]
    avg_corr = _avg_pair_corr(selected_corr, selected)

    bounds = _normalize_bounds(selected, weight_bounds)
    try:
        exp = max(0.01, min(MAX_LEVERAGE, float(exposure or 1.0)))
    except (TypeError, ValueError):
        exp = 1.0
    try:
        target_vol = max(0.01, min(1.0, float(vol_target or 0.12)))
    except (TypeError, ValueError):
        target_vol = 0.12
    target_shuffles = max(1, min(200, int(weight_shuffles or 30)))
    try:
        limit_pct = max(0.0, min(100.0, float(max_p95_dd or 0.0)))
    except (TypeError, ValueError):
        limit_pct = 0.0
    try:
        limit_cost = max(0.0, min(1000.0, float(cost_bps or 0.0)))
    except (TypeError, ValueError):
        limit_cost = 0.0
    try:
        limit_symbol = max(0.0, min(1.0, float(
            1.0 if max_symbol_weight is None else max_symbol_weight)))
    except (TypeError, ValueError):
        limit_symbol = 1.0
    groups = {sid: str(info.get(sid, {}).get("symbol") or "")
              for sid in ids_all}
    group_caps = ({sym: limit_symbol for sym in set(groups.values()) if sym}
                  if 0.0 < limit_symbol < 1.0 - 1e-9 else {})
    benchmark_series = (_benchmark_series(str(benchmark_symbol), ddf.index)
                        if str(benchmark_symbol or "").strip() else None)
    benchmark = {
        "symbol": str(benchmark_symbol or "").strip().upper(),
        "valid": benchmark_series is not None,
        "reason": (None if benchmark_series is not None else
                   ("no daily bars" if str(benchmark_symbol or "").strip()
                    else "not set")),
    }
    capacity = _capacity_estimate([groups.get(sid, "") for sid in selected],
                                  participation_rate)

    # Fit risk models on the first 70% and keep the last 30% as a holdout.
    split_idx = max(1, int(len(ddf) * 0.7))
    train_ddf = ddf.iloc[:split_idx]
    oos_ddf = ddf.iloc[split_idx:] if len(ddf) - split_idx >= 10 else ddf.iloc[0:0]
    oos_start = str(oos_ddf.index[0].date()) if len(oos_ddf) else None
    fit_ddf = train_ddf if len(train_ddf) >= 2 else ddf
    _, shrink = _shrunk_cov(fit_ddf)

    def _entry(entry_id: str, label: str, method: str,
               weights: dict[str, float], exp_value: float) -> dict[str, Any]:
        base_rets = (ddf[selected] * pd.Series(weights)).sum(axis=1)
        exposure_use = float(exp_value)
        if use_vol_target:
            train_base = (fit_ddf[selected] * pd.Series(weights)).sum(axis=1)
            realized = float(train_base.std(ddof=1)) * np.sqrt(TRADING_DAYS)
            if realized > 1e-12:
                exposure_use = max(0.01, min(MAX_LEVERAGE,
                                           target_vol / realized))
        # Cap the risk percentages so the p95 drawdown stays inside the limit:
        # the trade-shuffle p95 is proportional to exposure, so scale exposure
        # (weights and risk percentages follow it) until it fits.
        shuffle: dict[str, Any] | None = None
        capped = False
        if limit_pct > 0:
            for _ in range(5):
                shuffle = _trade_shuffle(
                    trades_by_id, selected, weights, exposure_use, base,
                    strategy_bases, shuffle_rounds, seed)
                if shuffle["valid"] and float(shuffle["p95"]) > 0:
                    measure_pct = float(shuffle["p95"])
                else:
                    measure_pct = (float(_metrics(
                        base_rets * exposure_use)["max_dd"]) * 100.0)
                if measure_pct <= limit_pct:
                    break
                if exposure_use <= 0.01 + 1e-9:
                    break
                exposure_use = max(
                    0.01, exposure_use * (limit_pct / measure_pct) * 0.97)
                capped = True
                shuffle = None
            if shuffle is None:
                shuffle = _trade_shuffle(
                    trades_by_id, selected, weights, exposure_use, base,
                    strategy_bases, shuffle_rounds, seed)
        reb = _rebalance_cost(ddf[selected], weights, limit_cost)
        daily_cost = (reb["annual_cost_pct"] / 100.0 / TRADING_DAYS
                      if limit_cost > 0 else 0.0)
        rets = base_rets * exposure_use - daily_cost
        metrics = _metrics(rets)
        metrics["exposure"] = round(float(exposure_use), 3)
        if limit_cost > 0:
            metrics["annual_turnover"] = round(reb["annual_turnover"], 3)
            metrics["annual_cost_pct"] = round(reb["annual_cost_pct"], 3)
        metrics["trades"] = int(sum(
            (info[sid]["trades"] or 0) for sid in selected))
        metrics["avg_corr"] = round(avg_corr, 3)
        metrics["diversification_ratio"] = round(
            _diversification_ratio(weights, fit_ddf), 3)
        metrics["p95_limit"] = round(limit_pct, 2)
        metrics["p95_capped"] = bool(capped)
        if benchmark_series is not None:
            bm = alpha_beta(rets.to_numpy(),
                            benchmark_series.reindex(rets.index).fillna(0.0).to_numpy())
            if bm["valid"]:
                metrics["alpha"] = bm["alpha"]
                metrics["beta"] = bm["beta"]
                metrics["tracking_error"] = bm["tracking_error"]
                metrics["information_ratio"] = bm["information_ratio"]
        if use_vol_target:
            metrics["vol_target"] = round(target_vol * 100, 2)
        oos_metrics: dict[str, Any] = {}
        if len(oos_ddf) >= 10:
            oos_base = (oos_ddf[selected] * pd.Series(weights)).sum(axis=1)
            om = _metrics(oos_base * exposure_use - daily_cost)
            oos_metrics = {k: om[k] for k in (
                "net_return", "ann_return", "ann_vol", "sharpe", "sortino",
                "max_dd", "return_dd", "months")}
        if shuffle is None:
            shuffle = _trade_shuffle(
                trades_by_id, selected, weights, exposure_use, base,
                strategy_bases, shuffle_rounds, seed)
        return {
            "id": entry_id,
            "label": label,
            "method": method,
            "weights": {sid: round(float(w), 4) for sid, w in weights.items()},
            "risk_contribution": _risk_contributions(weights, fit_ddf),
            "metrics": metrics,
            "oos_metrics": oos_metrics,
            "equity": _equity_points(rets),
            "trade_shuffle": shuffle,
            "prop": simulate_prop(rets, base, prop_rules, seed),
            "capacity": capacity,
        }

    portfolios: list[dict[str, Any]] = []
    seen: set[tuple[float, ...]] = set()

    def add_weights(entry_id: str, label: str, method: str,
                    values: list[float]) -> None:
        values = [max(0.0, float(v)) for v in values]
        if sum(values) <= 0:
            return
        values = [v / sum(values) for v in values]
        key = tuple(round(v, 4) for v in values)
        if key in seen:
            return
        seen.add(key)
        weights = {sid: values[i] for i, sid in enumerate(selected)}
        portfolios.append(_entry(entry_id, label, method, weights, exp))

    base_weights = _project_weights(
        selected, {sid: 1.0 / len(selected) for sid in selected}, bounds,
        groups, group_caps)
    if _equal_allowed(selected, bounds, groups, group_caps):
        add_weights("equal", "Equal weight (baseline)", "equal", base_weights)

    rp = _risk_parity_weights(train_ddf, bounds, groups, group_caps)
    add_weights("risk_parity", "Risk parity (bounded)", "risk_parity",
                [rp.get(sid, 0.0) for sid in selected])
    mv = _optimize_weights(train_ddf, bounds, "min_variance",
                           groups, group_caps)
    add_weights("min_variance", "Minimum variance (constrained)", "min_variance",
                [mv.get(sid, 0.0) for sid in selected])
    ms = _optimize_weights(train_ddf, bounds, "max_sharpe",
                           groups, group_caps)
    add_weights("max_sharpe", "Maximum Sharpe (constrained)", "max_sharpe",
                [ms.get(sid, 0.0) for sid in selected])

    rng = np.random.default_rng(int(seed or 2026))
    current = list(base_weights)
    shuffle_count = 0
    attempts = 0
    max_attempts = max(40, target_shuffles * 20)
    while shuffle_count < target_shuffles and attempts < max_attempts:
        attempts += 1
        current = _next_shuffled_weights(selected, current, bounds, rng)
        values = [round(v, 4) for v in current]
        diff = round(1.0 - sum(values), 4)
        if abs(diff) > 1e-9:
            j = int(rng.integers(0, len(values)))
            values[j] = round(values[j] + diff, 4)
        ok = all(bounds[sid][0] - 1e-3 <= values[i]
                 <= bounds[sid][1] + 1e-3
                 for i, sid in enumerate(selected))
        if not ok or sum(values) <= 0:
            continue
        if not _group_caps_ok(selected, values, groups, group_caps):
            continue
        key = tuple(values)
        if key in seen:
            continue
        shuffle_count += 1
        seen.add(key)
        weights = {sid: values[i] for i, sid in enumerate(selected)}
        portfolios.append(_entry(
            f"shuffle_{shuffle_count}",
            f"Weight set {shuffle_count}", "shuffle", weights, exp))

    if not portfolios:
        raise ValueError(
            "No weight set meets the symbol weight cap; raise it or add "
            "strategies from other symbols")
    best = max(portfolios, key=lambda p: float(
        (p.get("metrics") or {}).get("sharpe") or -1e9))
    best_exp = float((best.get("metrics") or {}).get("exposure") or exp)
    best_rets = ((ddf[selected] * pd.Series(best["weights"])).sum(axis=1)
                 * best_exp)
    tail_risk = block_bootstrap_drawdown(
        best_rets, block_size=10, rounds=400, seed=seed)
    months_index = mdf.index
    return {
        "base_balance": base,
        "window": {
            "start": str(months_index.min()),
            "end": str(months_index.max()),
            "months": int(len(months_index)),
        },
        "max_corr": max_corr,
        "vol_target": target_vol,
        "use_vol_target": bool(use_vol_target),
        "covariance_shrinkage": round(float(shrink), 4),
        "oos_start": oos_start,
        "strategies": list(info.values()),
        "selected": selected,
        "clusters": [[sid for sid in members if sid in daily]
                     for members in clusters],
        "avg_corr": round(avg_corr, 3),
        "correlation_basis": "daily",
        "correlation_min_obs": int(min_daily_obs),
        "correlation": {
            "ids": selected,
            "matrix": [[
                (round(float(_corr(a, b)), 3) if np.isfinite(_corr(a, b)) else None)
                for b in selected
            ] for a in selected],
        },
        "monthly_correlation": {
            "ids": selected,
            "matrix": [[
                (round(float(display_corr.loc[a, b]), 3)
                 if (a in display_corr.index and b in display_corr.columns
                     and np.isfinite(display_corr.loc[a, b])) else None)
                for b in selected
            ] for a in selected],
        },
        "tail_risk": {
            "method": "block_bootstrap_drawdown",
            "basis": "daily_returns",
            "portfolio_id": best["id"],
            **tail_risk,
        },
        "benchmark": {
            **benchmark,
            "portfolio_id": best["id"],
            "metrics": {k: best["metrics"].get(k) for k in (
                "alpha", "beta", "tracking_error", "information_ratio")},
        },
        "capacity": capacity,
        "portfolios": portfolios,
        "best": best["id"],
        "weight_bounds": {sid: {"min": bounds[sid][0],
                                "max": bounds[sid][1]} for sid in selected},
        "weight_shuffles": target_shuffles,
        "max_p95_dd": round(limit_pct, 2),
        "max_symbol_weight": round(limit_symbol, 4),
        "cost_bps": round(limit_cost, 2),
        "prop_rules": normalize_prop_rules(prop_rules),
        "shuffle_rounds": max(50, min(20000, int(shuffle_rounds or 2000))),
    }


def compose(bank_id: str, strategy_ids: list[str] | None = None,
            max_corr: float = 0.5, vol_target: float = 0.12,
            min_months: int = 6,
            min_strategies: int = 1, max_strategies: int = 999,
            profile_rules: dict[str, Any] | None = None,
            weight_bounds: dict[str, Any] | None = None,
            weight_shuffles: int = 30,
            exposure: float = 1.0,
            use_vol_target: bool = False,
            max_p95_dd: float = 20.0,
            max_symbol_weight: float = 1.0,
            cost_bps: float = 0.0,
            benchmark_symbol: str = "",
            participation_rate: float = 0.01) -> dict[str, Any]:
    bank = store.get_bank(bank_id)
    if not bank:
        raise ValueError("Strategy bank not found")
    rows = store.list_bank_strategies(bank_id, limit=1000)
    if strategy_ids:
        wanted = set(strategy_ids)
        rows = [r for r in rows if r["strategy_id"] in wanted]
    if not rows:
        raise ValueError("No strategies selected for the portfolio")
    rows = rows[:MAX_STRATEGIES]

    config = bank.get("config") or {}
    base = float(((config.get("risk") or {}).get("balance") or DEFAULT_BASE))

    daily: dict[str, pd.Series] = {}
    monthly: dict[str, pd.Series] = {}
    info: dict[str, dict[str, Any]] = {}
    for row in rows:
        sid = row["strategy_id"]
        rets = _daily_returns(bank_id, sid, base)
        item = {
            "strategy_id": sid,
            "symbol": row.get("symbol"),
            "timeframe": row.get("timeframe"),
            "trades": (row.get("metrics_oos") or {}).get("trades")
            or (row.get("metrics_is") or {}).get("trades"),
            "sharpe": (row.get("metrics_oos") or {}).get("sharpe"),
            "return_dd": (row.get("metrics_oos") or {}).get("return_dd"),
            "has_data": rets is not None,
            "months": 0,
            "monthly_vol": 0.0,
            "monthly_win_rate": 0.0,
            "included": False,
            "reason": "",
        }
        if rets is not None:
            m = _monthly(rets)
            if len(m) >= min_months:
                daily[sid] = rets
                monthly[sid] = m
                item["months"] = int(len(m))
                item["monthly_vol"] = round(float(m.std(ddof=1)) * 100, 2) if len(m) > 1 else 0.0
                item["monthly_win_rate"] = round(float((m > 0).mean()) * 100, 1)
            else:
                item["reason"] = f"only {len(m)} months of history"
        else:
            item["reason"] = "no equity data in this bank"
        info[sid] = item

    out = _build_portfolios(
        daily, monthly, info, base,
        max_corr=max_corr, vol_target=vol_target, min_months=min_months,
        min_strategies=min_strategies, max_strategies=max_strategies,
        profile_rules=profile_rules,
        weight_bounds=weight_bounds, weight_shuffles=weight_shuffles,
        exposure=exposure, use_vol_target=use_vol_target,
        max_p95_dd=max_p95_dd, max_symbol_weight=max_symbol_weight,
        cost_bps=cost_bps, benchmark_symbol=benchmark_symbol,
        participation_rate=participation_rate,
    )
    out["bank_id"] = bank_id
    out["bank_name"] = bank.get("name")
    out["source"] = "bank"
    return out
