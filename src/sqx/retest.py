"""Retest banked strategies on a different market or cost profile.

This is the SQX "Retester" idea: keep the specs exactly as accepted, re-run them
against another symbol/timeframe (or inflated spread, slippage and commission),
and store the outcome as a new ``retest`` bank so the original bank is never
edited.

The engine already accepts cost overrides per backtest (``options``), so only
the spec's symbol/timeframe and the cost numbers change.
"""

from __future__ import annotations

import uuid
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field

from .engine import (Context, IndicatorCache, execution_timeframe, load_context,
                     run_backtest)
from .holdout import HoldoutLimitError, take_look
from .settings import bank_dir
from .store import store
from .strategy import Acceptance, SplitPlan
from .validation import evaluate, quick_checks

SEGMENT_KEYS = ("trades", "net_return", "max_dd", "sharpe", "profit_factor",
                "return_dd", "win_rate", "stagnation_days",
                "t_score", "t_entry", "t_exit")


class RetestRequest(BaseModel):
    bank_id: str
    strategy_ids: list[str] = []
    symbol: str = ""
    timeframe: str = ""
    spread_mult: float = Field(1.0, ge=0.0, le=20.0)
    slippage_mult: float = Field(1.0, ge=0.0, le=20.0)
    commission_mult: float = Field(1.0, ge=0.0, le=20.0)
    oos_pct: int = Field(40, ge=5, le=90)
    quick_checks: bool = True
    name: str | None = None


def _slim(metrics: dict[str, Any]) -> dict[str, Any]:
    return {k: metrics.get(k) for k in SEGMENT_KEYS}


def _write_files(bank: str, sid: str, result: dict[str, Any],
                 ctx: Context) -> None:
    """Store equity and trades so the composer can use a retest bank."""
    target = bank_dir(bank)
    split = int(result.get("split_day") or 0)
    days = ctx.day_ts
    eq = result.get("daily_eq")
    if eq is not None and len(days) == len(eq):
        segments = ["IS"] * min(split, len(days)) + ["OOS"] * max(0, len(days) - split)
        pd.DataFrame({"ts": [str(t) for t in days], "equity": eq,
                      "segment": segments}).to_parquet(
                          target / f"{sid}_equity.parquet", index=False)
    trades = result.get("trades") or []
    if trades:
        pd.DataFrame(trades).to_parquet(target / f"{sid}_trades.parquet", index=False)


def retest(req: RetestRequest) -> dict[str, Any]:
    if req.spread_mult <= 0 and req.slippage_mult <= 0 and req.commission_mult <= 0:
        raise ValueError("Every cost multiplier is zero; the retest would trade for free")
    rows = store.list_bank_strategies(req.bank_id, limit=1000)
    if req.strategy_ids:
        wanted = set(req.strategy_ids)
        rows = [r for r in rows if r.get("strategy_id") in wanted]
    if not rows:
        raise ValueError("No strategies selected from this bank")

    bank_id = "retest_" + uuid.uuid4().hex[:8]
    name = req.name or f"Retest of {req.bank_id}"
    store.create_bank(bank_id, name, rows[0].get("source_run_id"),
                      None, req.model_dump(), group="retest")
    acceptance, split = Acceptance(), SplitPlan()
    contexts: dict[tuple[str, str], Context] = {}
    out: list[dict[str, Any]] = []

    for row in rows:
        sid = row["strategy_id"]
        spec = dict(row.get("spec") or {})
        symbol = (req.symbol or row.get("symbol") or spec.get("symbol") or "").upper()
        timeframe = (req.timeframe or row.get("timeframe")
                     or spec.get("timeframe") or "").upper()
        key = (symbol, timeframe)
        if key not in contexts:
            try:
                contexts[key] = load_context(
                    symbol, timeframe, req.oos_pct, spec.get("session") or {},
                    execution_timeframe=execution_timeframe(
                        timeframe, (spec.get("meta") or {}).get("precision")),
                    purge_days=split.purge_days)
            except Exception as exc:  # noqa: BLE001 - report, do not abort the bank
                out.append({"strategy_id": sid, "status": "error",
                            "reason": f"{type(exc).__name__}: {exc}",
                            "symbol": symbol, "timeframe": timeframe})
                continue
        spec["symbol"] = symbol
        spec["timeframe"] = timeframe
        risk = dict(spec.get("risk") or {})
        risk["spread_pips"] = float(risk.get("spread_pips", 0.0) or 0.0) * req.spread_mult
        risk["slippage_pips"] = float(risk.get("slippage_pips", 0.0) or 0.0) * req.slippage_mult
        risk["commission_per_lot"] = (float(risk.get("commission_per_lot", 0.0) or 0.0)
                                      * req.commission_mult)
        spec["risk"] = risk
        try:
            take_look("retest", strategy_id=sid, bank_id=req.bank_id,
                      detail={"symbol": symbol, "timeframe": timeframe})
        except HoldoutLimitError as exc:
            out.append({"strategy_id": sid, "status": "blocked",
                        "accepted": False, "reason": str(exc),
                        "symbol": symbol, "timeframe": timeframe})
            continue
        try:
            result = run_backtest(spec, contexts[key], IndicatorCache())
        except Exception as exc:  # noqa: BLE001
            out.append({"strategy_id": sid, "status": "error",
                        "reason": f"{type(exc).__name__}: {exc}",
                        "symbol": symbol, "timeframe": timeframe})
            continue
        verdict = evaluate(result, acceptance, split)
        quick = quick_checks(spec, contexts[key], result, split.quick_checks) \
            if req.quick_checks else {"passed": True, "checks": []}
        passed = bool(verdict["accepted"] and quick["passed"])
        metrics_is = _slim(result.get("metrics_is") or {})
        metrics_oos = _slim(result.get("metrics_oos") or {})
        metrics_all = _slim(result.get("metrics_all") or {})
        store.add_bank_strategy(bank_id, {
            "strategy_id": sid,
            "source_run_id": row.get("source_run_id"),
            "spec": spec,
            "symbol": symbol,
            "timeframe": timeframe,
            "direction": row.get("direction") or spec.get("direction"),
            "metrics_is": metrics_is,
            "metrics_oos": metrics_oos,
            "metrics_all": metrics_all,
            "score": row.get("score") or 0.0,
            "group": "retest",
        })
        _write_files(bank_id, sid, result, contexts[key])
        out.append({
            "strategy_id": sid,
            "status": "passed" if passed else "failed",
            "accepted": passed,
            "reason": verdict["reason"] or (
                "quick:" + ",".join(c["name"] for c in quick.get("checks", [])
                                    if not c.get("passed")) if not quick["passed"] else ""),
            "symbol": symbol,
            "timeframe": timeframe,
            "metrics_is": metrics_is,
            "metrics_oos": metrics_oos,
            "before": row.get("metrics_oos") or {},
        })

    passed = sum(1 for r in out if r.get("accepted"))
    return {
        "bank_id": bank_id,
        "name": name,
        "source_bank_id": req.bank_id,
        "tested": len(out),
        "passed": passed,
        "results": out,
    }
