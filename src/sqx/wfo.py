"""Walk-forward validation.

A strategy that was selected on the whole in-sample region has already seen it.
Walk-forward re-selects parameters on each older window and only scores the
untouched window after it, which is the closest thing to live trading this
engine can simulate offline.

Windows are laid out over the in-sample region only: the project's
OOS holdout is never used for selection *or* for the walk-forward score, so the
holdout stays meaningful.

Nothing here changes stored data; results are returned to the caller (API, CLI)
for display and, if wanted, revalidation.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from .engine import Context, IndicatorCache, run_backtest, segment_metrics
from .stress import perturb_parameters


class WalkForwardConfig(BaseModel):
    is_days: int = Field(252, ge=30, le=2000)
    oos_days: int = Field(63, ge=10, le=1000)
    step_days: int | None = Field(None, ge=10, le=2000)
    candidates: int = Field(8, ge=1, le=50)
    jitter_pct: float = Field(10.0, ge=0.0, le=50.0)
    metric: Literal["sharpe", "return_dd", "net_return"] = "sharpe"
    min_trades: int = Field(3, ge=1, le=1000)
    keep_holdout: bool = True


@dataclass
class Window:
    index: int
    is_start_day: int
    is_end_day: int
    oos_start_day: int
    oos_end_day: int

    def as_dict(self) -> dict[str, int]:
        return {
            "index": self.index,
            "is_start_day": self.is_start_day,
            "is_end_day": self.is_end_day,
            "oos_start_day": self.oos_start_day,
            "oos_end_day": self.oos_end_day,
        }


def plan_windows(n_days: int, cfg: WalkForwardConfig) -> list[Window]:
    """Rolling windows over ``[0, n_days)``; the last one must fit fully."""
    step = int(cfg.step_days or cfg.oos_days)
    out: list[Window] = []
    start = 0
    index = 0
    while start + cfg.is_days + cfg.oos_days <= n_days:
        out.append(Window(index, start, start + cfg.is_days,
                          start + cfg.is_days, start + cfg.is_days + cfg.oos_days))
        start += step
        index += 1
    return out


def _masked_context(ctx: Context, start_day: int, end_day: int) -> Context:
    """A view of ``ctx`` that may only enter trades in ``[start_day, end_day)``.

    Fills, exits and indicator warm-up keep the full history, so a window does
    not suffer from a cold indicator; only entries are restricted and the end of
    the window forces a close.
    """
    start_bar = int(np.searchsorted(ctx.m1_day_id, start_day, side="left"))
    end_bar = int(np.searchsorted(ctx.m1_day_id, end_day, side="left"))
    start_bar = max(0, min(start_bar, len(ctx.m1_ts)))
    end_bar = max(start_bar, min(end_bar, len(ctx.m1_ts)))

    entry_ok = np.array(ctx.entry_ok, dtype=np.uint8, copy=True)
    entry_ok[:start_bar] = 0
    entry_ok[end_bar:] = 0
    force_close = np.array(ctx.force_close, dtype=np.uint8, copy=True)
    if 0 < end_bar <= len(force_close):
        force_close[end_bar - 1] = 1

    return Context(
        symbol=ctx.symbol, timeframe=ctx.timeframe, tf_seconds=ctx.tf_seconds,
        tf_df=ctx.tf_df, tf_ts=ctx.tf_ts, tf_close_ts=ctx.tf_close_ts,
        tf_to_m1=ctx.tf_to_m1, m1_prev_tf=ctx.m1_prev_tf, m1_ts=ctx.m1_ts,
        m1_open=ctx.m1_open, m1_high=ctx.m1_high, m1_low=ctx.m1_low,
        m1_close=ctx.m1_close, m1_day_id=ctx.m1_day_id, day_ts=ctx.day_ts,
        m1_spread=ctx.m1_spread,
        entry_ok=entry_ok, force_close=force_close,
        # No split inside the window: every trade belongs to one segment.
        split_idx=len(ctx.m1_ts), split_day=len(ctx.day_ts),
        start_ts=ctx.start_ts, end_ts=ctx.end_ts, m1_tf_idx=ctx.m1_tf_idx,
    )


def _window_metrics(ctx: Context, result: dict[str, Any], start_day: int,
                    end_day: int, balance: float) -> dict[str, Any]:
    """Metrics of the trades entered in ``[start_day, end_day)``."""
    eq = result["daily_eq"][start_day:end_day]
    base = float(result["daily_eq"][start_day - 1]) if start_day > 0 else balance
    pnls = [float(t["pnl"]) for t in result["trades"]
            if start_day <= _day_of(ctx, t.get("entry_ts")) < end_day]
    return segment_metrics(eq, base, ctx.day_ts[start_day:end_day],
                           np.asarray(pnls, dtype=np.float64), len(pnls))


def _day_of(ctx: Context, ts: Any) -> int:
    """Day index of a trade timestamp (``-1`` when it is unknown)."""
    import pandas as pd

    if ts is None:
        return -1
    if isinstance(ts, (int, np.integer)):
        value = int(ts)
    else:
        stamp = pd.Timestamp(ts)
        if stamp.tzinfo is None:
            stamp = stamp.tz_localize("UTC")
        value = int(stamp.timestamp())
    return int(np.searchsorted(ctx.day_ts, value, side="right") - 1)


def _score(metrics: dict[str, Any], metric: str) -> float:
    try:
        return float(metrics.get(metric) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def candidates_for(spec: dict[str, Any], cfg: WalkForwardConfig,
                   seed: int) -> list[tuple[str, dict[str, Any]]]:
    """The base spec plus jittered variants — the optimizer's search set."""
    out: list[tuple[str, dict[str, Any]]] = [("base", copy.deepcopy(spec))]
    for k in range(1, cfg.candidates):
        rng = np.random.default_rng(int(seed) * 1_000_003 + k)
        pct = float(rng.uniform(0.0, cfg.jitter_pct)) if cfg.jitter_pct else 0.0
        out.append((f"jitter{k}", perturb_parameters(spec, pct, rng)))
    return out


def walk_forward(spec: dict[str, Any], ctx: Context,
                 cfg: WalkForwardConfig | None = None,
                 seed: int = 2026) -> dict[str, Any]:
    """Rolling walk-forward over the in-sample region."""
    cfg = cfg or WalkForwardConfig()
    balance = float((spec.get("risk") or {}).get("balance", 10_000.0) or 10_000.0)
    n_days = int(ctx.split_day if cfg.keep_holdout else len(ctx.day_ts))
    windows = plan_windows(n_days, cfg)
    search = candidates_for(spec, cfg, seed)
    rows: list[dict[str, Any]] = []
    oos_returns: list[float] = []
    oos_sharpes: list[float] = []

    for w in windows:
        is_ctx = _masked_context(ctx, w.is_start_day, w.is_end_day)
        best_name, best_spec, best_metrics = None, None, None
        for name, cand in search:
            res = run_backtest(cand, is_ctx, IndicatorCache())
            metrics = _window_metrics(ctx, res, w.is_start_day, w.is_end_day, balance)
            if int(metrics.get("trades", 0)) < cfg.min_trades:
                continue
            if best_metrics is None or _score(metrics, cfg.metric) > _score(best_metrics, cfg.metric):
                best_name, best_spec, best_metrics = name, cand, metrics
        if best_spec is None:
            rows.append({**w.as_dict(), "status": "no_candidates",
                         "is": None, "oos": None, "params": None})
            continue

        oos_ctx = _masked_context(ctx, w.oos_start_day, w.oos_end_day)
        oos_res = run_backtest(best_spec, oos_ctx, IndicatorCache())
        oos_metrics = _window_metrics(ctx, oos_res, w.oos_start_day,
                                      w.oos_end_day, balance)
        oos_returns.append(float(oos_metrics.get("net_return", 0.0) or 0.0))
        oos_sharpes.append(float(oos_metrics.get("sharpe", 0.0) or 0.0))
        rows.append({
            **w.as_dict(), "status": "ok", "params": best_name,
            "is": best_metrics, "oos": oos_metrics,
            "efficiency": _ratio(oos_metrics.get("net_return"),
                                 best_metrics.get("net_return")),
        })

    ok = [r for r in rows if r["status"] == "ok"]
    profitable = [r for r in ok if float(r["oos"].get("net_return", 0.0) or 0.0) > 0]
    total_is = sorted((r for r in ok), key=lambda r: r["is_start_day"])
    return {
        "config": cfg.model_dump(),
        "symbol": ctx.symbol,
        "timeframe": ctx.timeframe,
        "windows": rows,
        "summary": {
            "windows": len(rows),
            "scored": len(ok),
            "profitable_windows": len(profitable),
            "profitable_pct": round(100.0 * len(profitable) / len(ok), 2) if ok else 0.0,
            "avg_oos_sharpe": round(float(np.mean(oos_sharpes)), 4) if oos_sharpes else 0.0,
            "avg_oos_return": round(float(np.mean(oos_returns)), 4) if oos_returns else 0.0,
            "oos_net_return": round(float(np.sum(oos_returns)), 4),
            "efficiency": _ratio(
                float(np.sum([float(r["oos"].get("net_return", 0.0) or 0.0) for r in total_is])),
                float(np.sum([float(r["is"].get("net_return", 0.0) or 0.0) for r in total_is]))),
            "selected": [r["params"] for r in ok],
        },
    }


def _ratio(value: Any, base: Any) -> float | None:
    try:
        b = float(base)
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round(v / b, 4) if b else None


def matrix(spec: dict[str, Any], ctx: Context,
           is_grid: list[int] | None = None,
           oos_grid: list[int] | None = None,
           cfg: WalkForwardConfig | None = None, seed: int = 2026,
           max_cells: int = 9) -> dict[str, Any]:
    """Walk-forward efficiency over an IS/OOS length grid (the WF matrix)."""
    base = cfg or WalkForwardConfig()
    is_grid = is_grid or [126, 252, 504]
    oos_grid = oos_grid or [21, 63, 126]
    cells: list[dict[str, Any]] = []
    for is_days in is_grid:
        if len(cells) >= max_cells:
            break
        for oos_days in oos_grid:
            if len(cells) >= max_cells:
                break
            sub = base.model_copy(update={"is_days": is_days, "oos_days": oos_days})
            res = walk_forward(spec, ctx, sub, seed)
            cells.append({
                "is_days": is_days, "oos_days": oos_days,
                "windows": res["summary"]["windows"],
                "efficiency": res["summary"]["efficiency"],
                "profitable_pct": res["summary"]["profitable_pct"],
                "avg_oos_sharpe": res["summary"]["avg_oos_sharpe"],
            })
    return {"cells": cells, "is_grid": is_grid, "oos_grid": oos_grid}


def summarize(report: dict[str, Any]) -> str:
    s = report.get("summary") or {}
    return (f"Walk-forward {report.get('symbol')} {report.get('timeframe')}: "
            f"{s.get('scored', 0)}/{s.get('windows', 0)} windows scored, "
            f"{s.get('profitable_pct', 0):.1f}% profitable, "
            f"efficiency {s.get('efficiency')}, OOS net {s.get('oos_net_return')}%")
