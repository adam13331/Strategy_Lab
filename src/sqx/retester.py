"""Retester: re-tune one strategy, size it from trade-shuffle drawdown, save a copy.

The Retester takes a stored strategy (from a run or a bank), lets the user edit
its symbol, timeframe and numeric indicator parameters, and choose a position
sizing mode (fixed lot or risk percent).  A backtest is re-run on the edited
spec, then the closed trades are shuffled many times to estimate the 95th and
99th percentile maximum drawdown.  With a target drawdown percentage, the
sizing is scaled so that the shuffled p95 drawdown matches the target.

Saving stores the final spec as a new strategy id (the name given by the user)
in the ``strategies`` table and in a dedicated bank, with equity and trade
files, so the MT5 Backtester, Library and EA export can use it directly.
"""

from __future__ import annotations

import copy
import re
from typing import Any

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from . import conditions
from .engine import (Context, IndicatorCache, execution_timeframe,
                     get_instrument, load_context, run_backtest)
from .indicators import INDICATORS
from .mt5.sizing import modes_for_spec, normalise_mode, round_lots
from .optimize import _conditions, load_record
from .retest import _slim
from .settings import bank_dir, result_dir
from .store import store
from .strategy import Acceptance, describe, spec_hash

RETESTER_RUN_ID = "retester"
RETESTER_BANK_ID = "bank_retester"
RETESTER_BANK_NAME = "Retester"
ALLOWED_MODES = ("fixed_lot", "risk_percent", "lot_per_10k", "fixed_risk")
RISK_MODES = ("risk_percent", "fixed_risk")


class RetesterEdit(BaseModel):
    strategy_id: str
    bank_id: str = ""
    symbol: str = ""
    timeframe: str = ""
    params: dict[str, float] = Field(default_factory=dict)
    sizing: str = ""
    fixed_lot: float | None = Field(None, gt=0, le=10000)
    risk_percent: float | None = Field(None, gt=0, le=100)
    lot_per_10k: float | None = Field(None, gt=0, le=10000)
    fixed_risk_money: float | None = Field(None, gt=0, le=1_000_000_000)
    balance: float | None = Field(None, gt=0)
    leverage: float | None = Field(None, gt=0)
    spread_pips: float | None = Field(None, ge=0)
    slippage_pips: float | None = Field(None, ge=0)
    commission_per_lot: float | None = Field(None, ge=0)
    oos_pct: int = Field(40, ge=5, le=90)


class RetesterRunRequest(RetesterEdit):
    shuffle_rounds: int = Field(2000, ge=50, le=20000)
    target_dd_pct: float = Field(20.0, ge=0.0, le=100.0)
    seed: int = 2026


class RetesterSaveRequest(RetesterEdit):
    name: str


# ----------------------------------------------------------------- helpers
def _allowed_modes(spec: dict[str, Any]) -> list[str]:
    modes = [m for m in modes_for_spec(spec) if m in ALLOWED_MODES]
    return modes or ["fixed_lot"]


def _risk_block(spec: dict[str, Any]) -> dict[str, Any]:
    risk = dict(spec.get("risk") or {})
    risk.setdefault("sizing", "fixed_lot")
    risk.setdefault("fixed_lot", 0.1)
    risk.setdefault("risk_percent", 1.0)
    risk.setdefault("lot_per_10k", 0.1)
    risk.setdefault("fixed_risk_money", 100.0)
    risk.setdefault("leverage", 30.0)
    risk.setdefault("balance", 10000.0)
    risk.setdefault("spread_pips", 0.0)
    risk.setdefault("commission_per_lot", 0.0)
    risk.setdefault("slippage_pips", 0.0)
    return risk


def _sizing_summary(risk: dict[str, Any]) -> dict[str, Any]:
    return {
        "mode": normalise_mode(risk.get("sizing")),
        "fixed_lot": float(risk.get("fixed_lot") or 0.1),
        "risk_percent": float(risk.get("risk_percent") or 1.0),
        "lot_per_10k": float(risk.get("lot_per_10k") or 0.1),
        "fixed_risk_money": float(risk.get("fixed_risk_money") or 100.0),
        "balance": float(risk.get("balance") or 10000.0),
        "leverage": float(risk.get("leverage") or 30.0),
        "spread_pips": float(risk.get("spread_pips") or 0.0),
        "slippage_pips": float(risk.get("slippage_pips") or 0.0),
        "commission_per_lot": float(risk.get("commission_per_lot") or 0.0),
    }


def _number(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return v if np.isfinite(v) else 0.0


def list_params(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Editable numeric indicator parameters of a spec, deduplicated."""
    out: dict[str, dict[str, Any]] = {}
    for c in _conditions(spec):
        if not isinstance(c, dict):
            continue
        for ind_id, params in conditions.param_refs(c):
            ind = INDICATORS.get(ind_id)
            if ind is None:
                continue
            for p in ind.params:
                if p.text or p.choices:
                    continue
                key = f"{ind.id}.{p.name}"
                if key in out:
                    continue
                value = _number(params.get(p.name, p.default))
                out[key] = {
                    "key": key, "indicator": ind.id,
                    "indicator_label": ind.label, "name": p.name,
                    "label": p.label or p.name, "value": value,
                    "min": float(p.min), "max": float(p.max),
                    "step": float(p.step or 1), "integer": bool(p.integer),
                }
    return list(out.values())


def _apply_params(spec: dict[str, Any], values: dict[str, float]) -> dict[str, Any]:
    """Return a copy of spec with clamped numeric parameters changed."""
    out = copy.deepcopy(spec)
    if not values:
        return out
    for c in _conditions(out):
        if not isinstance(c, dict):
            continue
        for ind_id, params in conditions.param_refs(c):
            ind = INDICATORS.get(ind_id)
            if ind is None:
                continue
            for p in ind.params:
                if p.text or p.choices:
                    continue
                key = f"{ind.id}.{p.name}"
                if key not in values:
                    continue
                v = _number(values[key])
                v = min(float(p.max), max(float(p.min), v))
                params[p.name] = int(round(v)) if p.integer else v
    return out


def _context_for(spec: dict[str, Any], symbol: str, timeframe: str,
                 oos_pct: int) -> Context:
    precision = (spec.get("meta") or {}).get("precision")
    return load_context(
        symbol, timeframe, oos_pct, spec.get("session") or {},
        execution_timeframe=execution_timeframe(timeframe, precision),
        purge_days=2,
    )


def _prepare(req: RetesterEdit) -> tuple[dict[str, Any], dict[str, Any],
                                         str, str, dict[str, Any],
                                         list[str]]:
    rec = load_record(req.bank_id, req.strategy_id)
    spec = copy.deepcopy(rec.get("spec") or {})
    for key in ("entry", "exit", "risk"):
        if key not in spec:
            raise ValueError(f"This strategy has no '{key}' block")
    symbol = (req.symbol or rec.get("symbol") or spec.get("symbol") or "").strip().upper()
    timeframe = (req.timeframe or rec.get("timeframe") or spec.get("timeframe") or "").strip().upper()
    if not symbol or not timeframe:
        raise ValueError("Strategy needs a symbol and a timeframe")
    spec["symbol"], spec["timeframe"] = symbol, timeframe
    spec = _apply_params(spec, req.params or {})
    risk = _risk_block(spec)
    modes = _allowed_modes(spec)
    mode = normalise_mode(req.sizing or risk.get("sizing") or "fixed_lot")
    if mode not in ALLOWED_MODES:
        mode = "fixed_lot"
    if mode in RISK_MODES and mode not in modes:
        raise ValueError("This strategy has no stop loss, so risk-based sizing "
                         "is not available. Use fixed lot or lots per 10k.")
    risk["sizing"] = mode
    for field in ("fixed_lot", "risk_percent", "lot_per_10k",
                  "fixed_risk_money", "balance", "leverage",
                  "spread_pips", "slippage_pips", "commission_per_lot"):
        value = getattr(req, field)
        if value is not None:
            risk[field] = float(value)
    if float(risk.get("fixed_lot") or 0) <= 0:
        risk["fixed_lot"] = 0.1
    if float(risk.get("risk_percent") or 0) <= 0:
        risk["risk_percent"] = 1.0
    if float(risk.get("lot_per_10k") or 0) <= 0:
        risk["lot_per_10k"] = 0.1
    if float(risk.get("fixed_risk_money") or 0) <= 0:
        risk["fixed_risk_money"] = 100.0
    if float(risk.get("balance") or 0) <= 0:
        risk["balance"] = 10000.0
    spec["risk"] = risk
    return rec, spec, symbol, timeframe, risk, modes


def _shuffle_stats(pnls: np.ndarray, balance: float, rounds: int,
                   seed: int) -> dict[str, Any]:
    from .stress.prices import shuffled_max_drawdowns
    base = {"rounds": int(rounds), "trades": int(len(pnls)), "valid": False,
            "mean": 0.0, "median": 0.0, "p05": 0.0, "p95": 0.0, "p99": 0.0,
            "max": 0.0}
    if len(pnls) < 2:
        return base
    rng = np.random.default_rng(int(seed))
    dds = shuffled_max_drawdowns(pnls, float(balance), int(rounds), rng)
    return {
        "rounds": int(rounds), "trades": int(len(pnls)), "valid": True,
        "mean": round(float(dds.mean()), 4),
        "median": round(float(np.percentile(dds, 50)), 4),
        "p05": round(float(np.percentile(dds, 5)), 4),
        "p95": round(float(np.percentile(dds, 95)), 4),
        "p99": round(float(np.percentile(dds, 99)), 4),
        "max": round(float(dds.max()), 4),
    }


def _measure(spec: dict[str, Any], ctx: Context, rounds: int, seed: int,
             cache: IndicatorCache) -> tuple[dict[str, Any], dict[str, Any]]:
    result = run_backtest(spec, ctx, cache)
    trades = result.get("trades") or []
    pnls = np.asarray([_number(t.get("pnl")) for t in trades], dtype=np.float64)
    balance = float((spec.get("risk") or {}).get("balance") or 10000.0)
    return result, _shuffle_stats(pnls, balance, rounds, seed)


def _scale_risk(spec: dict[str, Any], risk: dict[str, Any],
                factor: float) -> dict[str, Any]:
    """Scale the sizing inputs by factor (used to hit a target drawdown)."""
    risk = dict(risk)
    mode = normalise_mode(risk.get("sizing"))
    if mode == "risk_percent" and "risk_percent" in _allowed_modes(spec):
        risk["risk_percent"] = round(
            min(100.0, max(0.01, float(risk.get("risk_percent") or 1.0) * factor)), 4)
        return risk
    if mode == "fixed_risk" and "fixed_risk" in _allowed_modes(spec):
        risk["fixed_risk_money"] = round(max(
            0.01, float(risk.get("fixed_risk_money") or 100.0) * factor), 2)
        return risk
    if mode == "lot_per_10k":
        risk["lot_per_10k"] = round(min(
            10000.0, max(0.0001, float(risk.get("lot_per_10k") or 0.1) * factor)), 4)
        return risk
    risk["sizing"] = "fixed_lot"
    inst = get_instrument(str(spec.get("symbol") or ""))
    lot = round_lots(
        float(risk.get("fixed_lot") or 0.1) * factor,
        float(inst.get("lot_step") or 0.01),
        float(inst.get("min_lot") or 0.01),
        float(inst.get("max_lot") or 100.0),
    )
    if lot > 0:
        risk["fixed_lot"] = lot
    return risk


def _equity_points(result: dict[str, Any], ctx: Context,
                   max_points: int = 1200) -> list[dict[str, Any]]:
    eq = result.get("daily_eq")
    days = ctx.day_ts
    if eq is None or len(days) != len(eq) or len(days) == 0:
        return []
    split = int(result.get("split_day") or 0)
    n = len(eq)
    step = max(1, n // max_points)
    out: list[dict[str, Any]] = []
    for i in range(0, n, step):
        out.append({"ts": str(days[i]), "equity": round(float(eq[i]), 2),
                    "segment": "IS" if i < split else "OOS"})
    if out and out[-1]["ts"] != str(days[-1]):
        i = n - 1
        out.append({"ts": str(days[i]), "equity": round(float(eq[i]), 2),
                    "segment": "IS" if i < split else "OOS"})
    return out


def _write_parquet(folder: Any, sid: str, result: dict[str, Any],
                   ctx: Context) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    split = int(result.get("split_day") or 0)
    days = ctx.day_ts
    eq = result.get("daily_eq")
    if eq is not None and len(days) == len(eq) and len(days):
        segments = ["IS"] * min(split, len(days)) + ["OOS"] * max(0, len(days) - split)
        pd.DataFrame({"ts": pd.to_datetime(days, unit="s"), "equity": eq,
                      "segment": segments}).to_parquet(
                          folder / f"{sid}_equity.parquet", index=False)
    trades = result.get("trades") or []
    if trades:
        pd.DataFrame(trades).to_parquet(folder / f"{sid}_trades.parquet", index=False)


def _safe_id(name: str) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "").strip()).strip("._-")
    return text[:80]


# -------------------------------------------------------------------- api
def search(query: str = "", limit: int = 60) -> dict[str, Any]:
    return {"items": store.search_strategies(query, limit)}


def inspect_strategy(strategy_id: str, bank_id: str = "") -> dict[str, Any]:
    rec = load_record(bank_id, strategy_id)
    spec = rec.get("spec") or {}
    risk = _risk_block(spec)
    return {
        "strategy_id": rec.get("strategy_id") or strategy_id,
        "bank_id": bank_id or None,
        "source_run_id": rec.get("source_run_id") or rec.get("run_id"),
        "symbol": rec.get("symbol") or spec.get("symbol") or "",
        "timeframe": rec.get("timeframe") or spec.get("timeframe") or "",
        "direction": rec.get("direction") or spec.get("direction") or "",
        "sizing": _sizing_summary(risk),
        "modes": _allowed_modes(spec),
        "parameters": list_params(spec),
        "rules": describe(spec),
    }


def run_strategy(req: RetesterRunRequest) -> dict[str, Any]:
    rec, spec, symbol, timeframe, risk, modes = _prepare(req)
    try:
        ctx = _context_for(spec, symbol, timeframe, req.oos_pct)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Cannot load {symbol} {timeframe}: {exc}") from exc
    cache = IndicatorCache()
    try:
        result, shuffle = _measure(spec, ctx, req.shuffle_rounds, req.seed, cache)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Backtest failed: {exc}") from exc

    target = float(req.target_dd_pct or 0.0)
    suggested = None
    note = None
    if target > 0:
        if not shuffle["valid"]:
            note = "Fewer than 2 closed trades: the trade shuffle cannot size this strategy."
        elif shuffle["p95"] <= 0:
            note = "The trade shuffle found no drawdown: sizing is unchanged."
        else:
            risk2 = dict(risk)
            spec2 = spec
            res2, cur_shuffle = result, shuffle
            factor_total = 1.0
            failed = False
            for _ in range(3):
                p95_cur = float(cur_shuffle.get("p95") or 0.0)
                if p95_cur <= 0:
                    break
                f = target / p95_cur
                new_risk = _scale_risk(spec, risk2, f)
                if new_risk == risk2:
                    break
                risk2 = new_risk
                factor_total *= f
                spec2 = copy.deepcopy(spec)
                spec2["risk"] = risk2
                try:
                    res2, cur_shuffle = _measure(spec2, ctx, req.shuffle_rounds,
                                                 req.seed, cache)
                except Exception as exc:  # noqa: BLE001
                    note = f"Sizing suggestion failed: {exc}"
                    suggested = None
                    failed = True
                    break
                p95_new = float(cur_shuffle.get("p95") or 0.0)
                if p95_new <= 0 or abs(p95_new - target) / target <= 0.05:
                    break
            if not failed and spec2 is spec:
                note = "Sizing cannot be reduced further for this target (broker minimum lot)."
            if note is None and not failed and spec2 is not spec:
                suggested = {
                    "sizing_mode": risk2["sizing"],
                    "sizing": _sizing_summary(risk2),
                    "fixed_lot": float(risk2.get("fixed_lot") or 0.1),
                    "risk_percent": float(risk2.get("risk_percent") or 1.0),
                    "lot_per_10k": float(risk2.get("lot_per_10k") or 0.1),
                    "fixed_risk_money": float(risk2.get("fixed_risk_money") or 100.0),
                    "factor": round(factor_total, 4),
                    "metrics_is": _slim(res2.get("metrics_is") or {}),
                    "metrics_oos": _slim(res2.get("metrics_oos") or {}),
                    "metrics_all": _slim(res2.get("metrics_all") or {}),
                    "shuffle": cur_shuffle,
                }

    return {
        "strategy_id": rec.get("strategy_id") or req.strategy_id,
        "symbol": symbol,
        "timeframe": timeframe,
        "sizing": _sizing_summary(risk),
        "modes": modes,
        "metrics_is": _slim(result.get("metrics_is") or {}),
        "metrics_oos": _slim(result.get("metrics_oos") or {}),
        "metrics_all": _slim(result.get("metrics_all") or {}),
        "equity": _equity_points(result, ctx),
        "trades": shuffle["trades"],
        "shuffle": shuffle,
        "target_dd_pct": target,
        "suggested": suggested,
        "note": note,
    }


def save_strategy(req: RetesterSaveRequest) -> dict[str, Any]:
    from .scoring import score_strategy

    sid = _safe_id(req.name)
    if not sid:
        raise ValueError("Enter a name for the new strategy")
    if store.strategy_id_exists(sid):
        raise ValueError(f"A strategy named '{sid}' already exists. Choose another name.")

    rec, spec, symbol, timeframe, risk, modes = _prepare(req)
    try:
        ctx = _context_for(spec, symbol, timeframe, req.oos_pct)
        result = run_backtest(spec, ctx, IndicatorCache())
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Backtest failed: {exc}") from exc

    direction = spec.get("direction") or rec.get("direction") or "both"
    metrics_is = _slim(result.get("metrics_is") or {})
    metrics_oos = _slim(result.get("metrics_oos") or {})
    metrics_all = _slim(result.get("metrics_all") or {})
    score = score_strategy(metrics_is, metrics_oos, spec,
                           float(Acceptance().complexity_penalty))

    if not store.get_bank(RETESTER_BANK_ID):
        store.create_bank(RETESTER_BANK_ID, RETESTER_BANK_NAME,
                          RETESTER_RUN_ID, None, {}, group="retest")
    store.insert_strategy({
        "strategy_id": sid, "run_id": RETESTER_RUN_ID, "spec": spec,
        "spec_hash": spec_hash(spec), "symbol": symbol,
        "timeframe": timeframe, "direction": direction,
        "metrics_is": metrics_is, "metrics_oos": metrics_oos,
        "score": score, "correlation_max": None, "nearest_id": None,
        "trades": int(metrics_all.get("trades") or 0),
    })
    store.add_bank_strategy(RETESTER_BANK_ID, {
        "strategy_id": sid, "source_run_id": RETESTER_RUN_ID, "spec": spec,
        "symbol": symbol, "timeframe": timeframe, "direction": direction,
        "metrics_is": metrics_is, "metrics_oos": metrics_oos,
        "metrics_all": metrics_all, "score": score, "group": "retest",
    })
    _write_parquet(result_dir(RETESTER_RUN_ID), sid, result, ctx)
    _write_parquet(bank_dir(RETESTER_BANK_ID), sid, result, ctx)

    return {
        "strategy_id": sid,
        "name": sid,
        "bank_id": RETESTER_BANK_ID,
        "symbol": symbol,
        "timeframe": timeframe,
        "sizing": _sizing_summary(risk),
        "rules": describe(spec),
        "metrics_is": metrics_is,
        "metrics_oos": metrics_oos,
        "metrics_all": metrics_all,
        "score": score,
        "message": (f"Saved '{sid}' to the {RETESTER_BANK_NAME} bank. "
                    "Pick it in MT5 Backtester, or open Library to export its EA."),
    }
