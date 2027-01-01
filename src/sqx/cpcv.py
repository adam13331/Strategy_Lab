"""Purged CPCV evaluation for a fixed strategy spec.

The project's acceptance holdout is never used here by default: splits are
laid over the in-sample region only. Each split tests the strategy on its test
blocks, with entries limited to those blocks and a forced close at each block
end. Blocks are cached, so a group that appears in several splits is only
backtested once.

The report shows how stable the edge is across different time slices, not
just one score on one split.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .engine import Context, IndicatorCache, run_backtest
from .statistics import purged_cpcv_splits
from .wfo import _day_of, _masked_context, _window_metrics


def _blocks(indices: np.ndarray) -> list[tuple[int, int]]:
    """Turn sorted day indices into contiguous ``[start, end)`` blocks."""
    if len(indices) == 0:
        return []
    out: list[tuple[int, int]] = []
    start = prev = int(indices[0])
    for raw in indices[1:]:
        value = int(raw)
        if value != prev + 1:
            out.append((start, prev + 1))
            start = value
        prev = value
    out.append((start, prev + 1))
    return out


def cpcv_report(
    spec: dict[str, Any],
    ctx: Context,
    *,
    groups: int = 6,
    test_groups: int = 2,
    purge_days: int = 2,
    seed: int = 2026,
    use_holdout: bool = False,
) -> dict[str, Any]:
    """Score one fixed spec across purged CPCV splits."""
    balance = float((spec.get("risk") or {}).get("balance", 10_000.0) or 10_000.0)
    n_days = int(len(ctx.day_ts) if use_holdout
                 else (ctx.split_day or len(ctx.day_ts)))
    splits = purged_cpcv_splits(
        n_days, groups=int(groups), test_groups=int(test_groups),
        purge=max(0, int(purge_days)))

    cache: dict[tuple[int, int], dict[str, Any]] = {}

    def block(start_day: int, end_day: int) -> dict[str, Any]:
        key = (int(start_day), int(end_day))
        if key in cache:
            return cache[key]
        test_ctx = _masked_context(ctx, start_day, end_day)
        res = run_backtest(spec, test_ctx, IndicatorCache())
        metrics = _window_metrics(ctx, res, start_day, end_day, balance)
        eq = np.asarray(res["daily_eq"][start_day:end_day], dtype=np.float64)
        base = (float(res["daily_eq"][start_day - 1])
                if start_day > 0 else balance)
        curve = np.concatenate(([base], eq))
        rets = np.diff(curve) / np.where(curve[:-1] == 0, np.nan, curve[:-1])
        rets = rets[np.isfinite(rets)]
        out = {
            "start_day": int(start_day),
            "end_day": int(end_day),
            "trades": int(metrics.get("trades", 0) or 0),
            "returns": [float(v) for v in rets],
        }
        cache[key] = out
        return out

    rows: list[dict[str, Any]] = []
    for index, split in enumerate(splits, start=1):
        blocks = _blocks(np.asarray(split["test_idx"], dtype=np.int64))
        if not blocks:
            continue
        returns: list[float] = []
        trades = 0
        for start_day, end_day in blocks:
            part = block(start_day, end_day)
            returns.extend(part["returns"])
            trades += part["trades"]
        arr = np.asarray(returns, dtype=np.float64)
        std = float(arr.std(ddof=1)) if len(arr) > 2 else 0.0
        sharpe = (float(arr.mean() / std * np.sqrt(252.0))
                  if len(arr) > 2 and std > 1e-12 else 0.0)
        net = (float(np.prod(1.0 + arr) - 1.0) * 100.0
               if len(arr) else 0.0)
        rows.append({
            "split": index,
            "test_groups": [int(g) for g in split["test_groups"]],
            "blocks": [[int(a), int(b)] for a, b in blocks],
            "trades": int(trades),
            "net_return": round(net, 4),
            "sharpe": round(sharpe, 4),
            "profitable": bool(net > 0.0),
        })

    scored = [r for r in rows if r["trades"] > 0]
    sharpes = [float(r["sharpe"]) for r in rows]
    nets = [float(r["net_return"]) for r in rows]
    profitable = sum(1 for r in scored if r["profitable"])
    return {
        "symbol": ctx.symbol,
        "timeframe": ctx.timeframe,
        "config": {
            "groups": int(groups),
            "test_groups": int(test_groups),
            "purge_days": max(0, int(purge_days)),
            "seed": int(seed),
            "use_holdout": bool(use_holdout),
        },
        "summary": {
            "splits": len(rows),
            "scored": len(scored),
            "profitable_splits": profitable,
            "profitable_pct": (round(100.0 * profitable / len(scored), 2)
                               if scored else 0.0),
            "mean_sharpe": round(float(np.mean(sharpes)), 4) if sharpes else 0.0,
            "median_sharpe": round(float(np.median(sharpes)), 4) if sharpes else 0.0,
            "sharpe_dispersion": (round(float(np.std(sharpes, ddof=1)), 4)
                                  if len(sharpes) > 1 else 0.0),
            "mean_net_return": round(float(np.mean(nets)), 4) if nets else 0.0,
            "oos_holdout_used": bool(use_holdout),
        },
        "splits": rows,
    }
