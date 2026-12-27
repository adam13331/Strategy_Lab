"""Compose low-correlation portfolios from stress-tested strategy banks.

Strategies are selected greedily on their monthly profit/loss correlation, then
combined with different sizing schemes (equal, inverse volatility and a dynamic
volatility-targeted variant) so the caller can compare stability, return and
drawdown side by side.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from .profiles import (DEFAULT_PROFILE,
                       evaluate as evaluate_profile, get_profile)
from .settings import bank_dir
from .store import store

TRADING_DAYS = 252
MAX_LEVERAGE = 2.0
MAX_STRATEGIES = 200
DEFAULT_BASE = 10000.0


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


# ------------------------------------------------------------------- metrics
def _metrics(returns: pd.Series) -> dict[str, Any]:
    empty = {
        "net_return": 0.0, "ann_return": 0.0, "ann_vol": 0.0, "sharpe": 0.0,
        "sortino": 0.0, "max_dd": 0.0, "return_dd": 0.0, "calmar": 0.0,
        "monthly_win_rate": 0.0, "best_month": 0.0, "worst_month": 0.0,
        "max_daily_loss": 0.0, "var95_daily": 0.0, "var95_monthly": 0.0,
        "best_day_share": 100.0, "active_days": 0, "last_6m_return": 0.0,
        "max_dd_6m": 0.0, "underwater_days": 0, "risk_stability": 0.0,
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


def _risk_parity_weights(sub: pd.DataFrame) -> dict[str, float]:
    """Equal risk contribution weights from the return covariance matrix."""
    ids = list(sub.columns)
    n = len(ids)
    if n == 0:
        return {}
    if n == 1:
        return {ids[0]: 1.0}
    cov = sub.cov().to_numpy(dtype=float) * TRADING_DAYS
    cov = np.nan_to_num(cov, nan=0.0)
    diag = np.diag(cov)
    if np.all(diag <= 0):
        return {sid: 1.0 / n for sid in ids}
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
    return {sid: float(w) for sid, w in zip(ids, x)}


def _risk_contributions(weights: dict[str, float],
                        daily: pd.DataFrame) -> dict[str, float]:
    """Share of portfolio variance contributed by each strategy."""
    ids = [sid for sid in weights if sid in daily.columns]
    if not ids:
        return {}
    w = np.array([float(weights[sid]) for sid in ids], dtype=float)
    cov = daily[ids].cov().to_numpy(dtype=float) * TRADING_DAYS
    cov = np.nan_to_num(cov, nan=0.0)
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
    vols = daily[ids].std(ddof=1).to_numpy(dtype=float)
    port = daily[ids].to_numpy(dtype=float) @ w
    port_vol = float(np.std(port, ddof=1)) if len(port) > 1 else 0.0
    if port_vol <= 1e-18:
        return 1.0
    return float(np.sum(np.abs(w) * vols) / port_vol)


def _weights(mode: str, ids: list[str], daily: pd.DataFrame,
             vol_target: float) -> tuple[dict[str, float], float]:
    n = len(ids)
    if mode == "risk_parity":
        weights = _risk_parity_weights(daily[ids])
        exposure = 1.0
        return weights, exposure
    vols = {sid: float(daily[sid].std(ddof=1)) for sid in ids}
    if mode == "equal" or all(v <= 0 for v in vols.values()):
        weights = {sid: 1.0 / n for sid in ids}
    else:
        inv = {sid: (1.0 / vols[sid] if vols[sid] > 0 else 0.0) for sid in ids}
        total = sum(inv.values()) or n
        weights = {sid: (inv[sid] / total if total else 1.0 / n) for sid in ids}
    exposure = 1.0
    if mode == "vol_target":
        raw = (daily[ids] * pd.Series(weights)).sum(axis=1)
        vol = float(raw.std(ddof=1)) * np.sqrt(TRADING_DAYS)
        if vol > 1e-9:
            exposure = min(MAX_LEVERAGE, vol_target / vol)
    return weights, exposure


def _correlation_clusters(ids: list[str], corr: pd.DataFrame,
                          threshold: float) -> list[list[str]]:
    """Group strategies connected by strong absolute monthly correlation."""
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
                      manual_weights: dict[str, float] | None = None,
                      manual_exposure: float = 1.0) -> dict[str, Any]:
    """Select low-correlation strategies and build the portfolio variants."""
    if not daily:
        raise ValueError(
            "None of the selected strategies has enough monthly history to compose")

    ids_all = list(daily)
    mdf = pd.concat(monthly, axis=1)
    corr = mdf.corr(min_periods=min_months)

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

    daily_frame = pd.concat(daily, axis=1).fillna(0.0)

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
        weights, _ = _weights("inverse_vol", trial, daily_frame,
                              vol_target)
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
            info[sid]["reason"] = (f"monthly correlation {conflict[1]:.2f} "
                                   f"with {conflict[0]}")
        else:
            info[sid]["reason"] = "not selected"

    if not selected:
        raise ValueError("No strategy survived the correlation limit")
    if min_strategies and len(selected) < min_strategies:
        raise ValueError(
            f"Only {len(selected)} strategies selected, need at least {min_strategies}")

    ddf = pd.concat({sid: daily[sid] for sid in selected}, axis=1).fillna(0.0)
    selected_corr = mdf[selected].corr(min_periods=min_months)
    avg_corr = _avg_pair_corr(selected_corr, selected)

    def _entry(mode: str, label: str, weights: dict[str, float],
               exposure: float) -> dict[str, Any]:
        rets = (ddf[selected] * pd.Series(weights)).sum(axis=1) * exposure
        metrics = _metrics(rets)
        metrics["exposure"] = round(float(exposure), 3)
        metrics["trades"] = int(sum(
            (info[sid]["trades"] or 0) for sid in selected))
        metrics["avg_corr"] = round(avg_corr, 3)
        metrics["diversification_ratio"] = round(
            _diversification_ratio(weights, ddf), 3)
        profiled = evaluate_profile(DEFAULT_PROFILE, metrics, profile_rules)
        return {
            "id": mode,
            "label": label,
            "weights": {sid: round(float(w), 4) for sid, w in weights.items()},
            "risk_contribution": _risk_contributions(weights, ddf),
            "metrics": metrics,
            "score": profiled["score"],
            "profile": profiled,
            "equity": _equity_points(rets),
            "trade_shuffle": _trade_shuffle(
                trades_by_id, selected, weights, exposure, base,
                strategy_bases, shuffle_rounds, seed),
            "prop": simulate_prop(rets, base, prop_rules, seed),
        }

    portfolios: list[dict[str, Any]] = []
    for mode, label in (
        ("equal", "Equal weight"),
        ("inverse_vol", "Inverse volatility"),
        ("risk_parity", "Equal risk contribution"),
        ("vol_target", f"Volatility target {vol_target * 100:.0f}%"),
    ):
        weights, exposure = _weights(mode, selected, ddf, vol_target)
        portfolios.append(_entry(mode, label, weights, exposure))

    if manual_weights:
        manual: dict[str, float] = {}
        for sid in selected:
            try:
                manual[sid] = max(0.0, float(manual_weights.get(sid, 0.0)))
            except (TypeError, ValueError):
                manual[sid] = 0.0
        total = sum(manual.values())
        if total > 0:
            weights = {sid: value / total for sid, value in manual.items()}
            try:
                exposure = max(0.01, min(MAX_LEVERAGE,
                                       float(manual_exposure or 1.0)))
            except (TypeError, ValueError):
                exposure = 1.0
            portfolios.append(_entry("custom", "Custom weights",
                                     weights, exposure))

    best = max(portfolios, key=lambda p: p["score"])
    months_index = mdf.index
    return {
        "base_balance": base,
        "window": {
            "start": str(months_index.min()),
            "end": str(months_index.max()),
            "months": int(len(months_index)),
        },
        "max_corr": max_corr,
        "vol_target": vol_target,
        "strategies": list(info.values()),
        "selected": selected,
        "clusters": [[sid for sid in members if sid in daily]
                     for members in clusters],
        "avg_corr": round(avg_corr, 3),
        "correlation": {
            "ids": selected,
            "matrix": [[
                (round(float(_corr(a, b)), 3) if np.isfinite(_corr(a, b)) else None)
                for b in selected
            ] for a in selected],
        },
        "portfolios": portfolios,
        "best": best["id"],
        "profile": get_profile(),
        "prop_rules": normalize_prop_rules(prop_rules),
        "shuffle_rounds": max(50, min(20000, int(shuffle_rounds or 2000))),
    }


def compose(bank_id: str, strategy_ids: list[str] | None = None,
            max_corr: float = 0.5, vol_target: float = 0.12,
            min_months: int = 6,
            min_strategies: int = 1, max_strategies: int = 999,
            profile_rules: dict[str, Any] | None = None) -> dict[str, Any]:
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
    )
    out["bank_id"] = bank_id
    out["bank_name"] = bank.get("name")
    out["source"] = "bank"
    return out
