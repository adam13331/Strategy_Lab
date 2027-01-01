"""Portfolios built from the permanent strategy archives.

An archive holds a frozen spec plus its equity and trade files.  This module
lists archived strategies for the Portfolio page, composes portfolios from
their stored curves, and builds one chart-symbol multi-strategy EA for the
chosen weights.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .lifecycle import ARCHIVE_ROOT
from .mql5_ea import build_portfolio_ea
from .portfolio import (DEFAULT_BASE, MAX_LEVERAGE, MAX_STRATEGIES,
                        _build_portfolios, _monthly, _metrics)
from .store import store

SOURCE_ID = "permanent_archives"
SOURCE_NAME = "Permanent archives"


def _archive_returns(path: Path, base: float) -> pd.Series | None:
    if not path.is_file():
        return None
    try:
        df = pd.read_parquet(path)
    except Exception:  # noqa: BLE001
        return None
    if df.empty or "equity" not in df.columns or "ts" not in df.columns:
        return None
    eq = (df.assign(ts=pd.to_datetime(df["ts"]))
            .set_index("ts")["equity"].astype(float).sort_index())
    eq = eq[~eq.index.duplicated(keep="last")]
    if len(eq) < 5:
        return None
    rets = eq.pct_change()
    if base > 0:
        rets.iloc[0] = eq.iloc[0] / base - 1.0
    return rets.replace([np.inf, -np.inf], np.nan).dropna()


def _archive_trade_pnls(path: Path) -> np.ndarray:
    if not path.is_file():
        return np.array([], dtype=np.float64)
    try:
        df = pd.read_parquet(path)
    except Exception:  # noqa: BLE001
        return np.array([], dtype=np.float64)
    if df.empty or "pnl" not in df.columns:
        return np.array([], dtype=np.float64)
    vals = pd.to_numeric(df["pnl"], errors="coerce").replace(
        [np.inf, -np.inf], np.nan).dropna()
    return vals.to_numpy(dtype=np.float64)


def _latest_archives() -> dict[str, dict[str, Any]]:
    """Newest archive per strategy_id, with its frozen snapshot and files."""
    out: dict[str, dict[str, Any]] = {}
    for row in store.list_archives(limit=2000):
        sid = str(row.get("strategy_id") or "")
        if not sid or sid in out:
            continue
        full = store.get_archive(row["archive_id"]) or {}
        snapshot = full.get("snapshot") or {}
        gen = snapshot.get("generation") or {}
        spec = gen.get("spec") or {}
        folder = ARCHIVE_ROOT / str(row["archive_id"])
        eq_path = folder / f"{sid}_equity.parquet"
        trades_path = folder / f"{sid}_trades.parquet"
        risk = spec.get("risk") or {}
        base = float(risk.get("balance") or DEFAULT_BASE)
        if eq_path.is_file():
            try:
                head = pd.read_parquet(eq_path, columns=["equity"])
                if len(head) and float(head["equity"].iloc[0]) > 0:
                    base = float(head["equity"].iloc[0])
            except Exception:  # noqa: BLE001
                pass
        out[sid] = {
            "strategy_id": sid,
            "archive_id": str(row["archive_id"]),
            "name": snapshot.get("name") or full.get("name") or sid,
            "symbol": gen.get("symbol") or spec.get("symbol") or "",
            "timeframe": gen.get("timeframe") or spec.get("timeframe") or "",
            "spec": spec,
            "snapshot": snapshot,
            "gen": gen,
            "created_at": str(row.get("created_at") or snapshot.get("archived_at") or ""),
            "archived_at": snapshot.get("archived_at") or str(row.get("created_at") or ""),
            "folder": folder,
            "equity_path": eq_path,
            "trades_path": trades_path,
            "base": base,
        }
    return out


def list_strategies() -> list[dict[str, Any]]:
    """Permanent archived strategies in the shape the Portfolio page shows."""
    out: list[dict[str, Any]] = []
    for sid, rec in _latest_archives().items():
        gen = rec["gen"]
        m_oos = gen.get("metrics_oos") or {}
        m_is = gen.get("metrics_is") or {}
        m_all = gen.get("metrics_all") or {}
        m = m_oos if m_oos else (m_all if m_all else m_is)
        months = 0
        start = end = ""
        eq_path = rec["equity_path"]
        if eq_path.is_file():
            try:
                eq = pd.read_parquet(eq_path, columns=["ts"])
                if len(eq):
                    ts = pd.to_datetime(eq["ts"])
                    start = str(ts.min().date())
                    end = str(ts.max().date())
                    months = int(ts.dt.to_period("M").nunique())
            except Exception:  # noqa: BLE001
                pass
        trades = m.get("trades")
        if trades is None:
            trades = (m_oos.get("trades") or m_is.get("trades") or 0)
        metrics = {
            "trades": int(trades or 0),
            "net_return": m.get("net_return"),
            "max_dd": m.get("max_dd"),
            "return_dd": m.get("return_dd"),
            "sharpe": m.get("sharpe"),
            "profit_factor": m.get("profit_factor"),
            "win_rate": m.get("win_rate"),
            "months": months,
            "start": start,
            "end": end,
            "initial_deposit": rec["base"],
            "symbol": rec["symbol"],
            "timeframe": rec["timeframe"],
        }
        out.append({
            "strategy_id": sid,
            "archive_id": rec["archive_id"],
            "name": rec["name"],
            "symbol": rec["symbol"],
            "timeframe": rec["timeframe"],
            "trades_count": int(trades or 0),
            "metrics": metrics,
            "created_at": rec["created_at"],
            "archived_at": rec["archived_at"],
        })
    return out


def compose_permanent(
    strategy_ids: list[str] | None = None,
    max_corr: float = 0.5,
    vol_target: float = 0.12,
    min_months: int = 6,
    min_strategies: int = 1,
    max_strategies: int = 999,
    profile_rules: dict[str, Any] | None = None,
    weights: dict[str, float] | None = None,
    exposure: float = 1.0,
    prop_rules: dict[str, Any] | None = None,
    shuffle_rounds: int = 2000,
    seed: int = 2026,
    weight_bounds: dict[str, Any] | None = None,
    weight_shuffles: int = 30,
    use_vol_target: bool = False,
    max_p95_dd: float = 20.0,
    max_symbol_weight: float = 1.0,
    cost_bps: float = 0.0,
    benchmark_symbol: str = "",
    participation_rate: float = 0.01,
) -> dict[str, Any]:
    records = _latest_archives()
    wanted = [sid for sid in (strategy_ids or list(records))
              if sid in records]
    wanted = wanted[:MAX_STRATEGIES]
    if not wanted:
        raise ValueError(
            "No archived strategies selected. Save a permanent record from a bank first.")

    daily: dict[str, pd.Series] = {}
    monthly: dict[str, pd.Series] = {}
    info: dict[str, dict[str, Any]] = {}
    trades_by_id: dict[str, np.ndarray] = {}
    bases: dict[str, float] = {}
    for sid in wanted:
        rec = records[sid]
        gen = rec["gen"]
        m_oos = gen.get("metrics_oos") or {}
        m_is = gen.get("metrics_is") or {}
        base = float(rec["base"])
        bases[sid] = base
        rets = _archive_returns(rec["equity_path"], base)
        item = {
            "strategy_id": sid,
            "archive_id": rec["archive_id"],
            "name": rec["name"],
            "symbol": rec["symbol"],
            "timeframe": rec["timeframe"],
            "trades": (m_oos.get("trades") or m_is.get("trades")
                       or len(_archive_trade_pnls(rec["trades_path"]))),
            "sharpe": m_oos.get("sharpe") or m_is.get("sharpe"),
            "return_dd": m_oos.get("return_dd") or m_is.get("return_dd"),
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
                item["monthly_vol"] = (round(float(m.std(ddof=1)) * 100, 2)
                                       if len(m) > 1 else 0.0)
                item["monthly_win_rate"] = round(
                    float((m > 0).mean()) * 100, 1)
            else:
                item["reason"] = f"only {len(m)} months of history"
        else:
            item["reason"] = "no equity file in this archive"
        pnls = _archive_trade_pnls(rec["trades_path"])
        if len(pnls):
            trades_by_id[sid] = pnls
        info[sid] = item

    base = max(bases.values()) if bases else DEFAULT_BASE
    out = _build_portfolios(
        daily, monthly, info, base,
        max_corr=max_corr, vol_target=vol_target, min_months=min_months,
        min_strategies=min_strategies, max_strategies=max_strategies,
        profile_rules=profile_rules,
        trades_by_id=trades_by_id, strategy_bases=bases,
        shuffle_rounds=shuffle_rounds, seed=seed, prop_rules=prop_rules,
        weight_bounds=weight_bounds, weight_shuffles=weight_shuffles,
        exposure=exposure, use_vol_target=use_vol_target,
        max_p95_dd=max_p95_dd, max_symbol_weight=max_symbol_weight,
        cost_bps=cost_bps, benchmark_symbol=benchmark_symbol,
        participation_rate=participation_rate,
    )
    out["bank_id"] = SOURCE_ID
    out["bank_name"] = SOURCE_NAME
    out["source"] = "archive"
    out["seed"] = int(seed)
    return out


def export_permanent_ea(strategy_ids: list[str], weights: dict[str, float] | None,
                        exposure: float = 1.0,
                        indicator_dir: str = "") -> dict[str, Any]:
    records = _latest_archives()
    ids = [str(sid) for sid in strategy_ids if str(sid) in records]
    if not ids:
        raise ValueError("No archived strategies selected for the EA export")
    raw_weights: dict[str, float] = {}
    for sid in ids:
        try:
            raw_weights[sid] = max(0.0, float((weights or {}).get(sid, 0.0)))
        except (TypeError, ValueError):
            raw_weights[sid] = 0.0
    total = sum(raw_weights.values())
    if total <= 1e-12:
        norm = {sid: 1.0 / len(ids) for sid in ids}
    else:
        norm = {sid: raw_weights[sid] / total for sid in ids}
    try:
        exp = max(0.01, min(MAX_LEVERAGE, float(exposure or 1.0)))
    except (TypeError, ValueError):
        exp = 1.0
    specs = [records[sid]["spec"] for sid in ids]
    code = build_portfolio_ea(
        specs, ids, indicator_dir=indicator_dir,
        weights=norm, exposure=exp,
    )
    return {
        "code": code,
        "strategies": ids,
        "weights": {sid: round(w, 6) for sid, w in norm.items()},
        "exposure": exp,
    }
