"""What-If analysis: what the strategy looks like under altered assumptions.

Ported from ``internal/extend/Snippets/SQ/WhatIf`` in StrategyQuant X.  Every
variant is a trade-list reduction, so the whole analysis costs one backtest
(the one already run) plus a handful of metric recomputes.

``UNSUPPORTED`` records the variants that need data this engine does not keep
(per-trade lots, pending orders, swaps, balance transactions) instead of
approximating them.
"""

from __future__ import annotations

from typing import Any, Iterable

import numpy as np

from .metrics import Segment, TradeSet, compute as compute_metrics

UNSUPPORTED: dict[str, str] = {
    "RemoveBalanceTransactions": "no balance/withdrawal orders are recorded",
    "RemovePendingTrades": "pending orders are not persisted per trade",
    "Swap": "swap is not modelled per trade",
    "UseFixedLots": "per-trade lots are not stored in the trade list",
}

# Comparison metrics reported for every variant.
FIELDS = ("NetProfitInPct", "DrawdownPct", "ProfitFactor", "NumberOfTrades",
          "WinningPct", "SQN")


def _segment(result: dict[str, Any], initial_capital: float) -> Segment:
    day_ts = np.asarray(result.get("day_ts") or [], dtype=np.int64)
    return Segment(
        trades=TradeSet.from_trades(result.get("trades") or []),
        initial_capital=float(initial_capital or 10_000.0),
        data_start_ts=int(day_ts[0]) if len(day_ts) else None,
        data_end_ts=int(day_ts[-1]) if len(day_ts) else None,
    )


def _pick(seg: Segment, mask: np.ndarray) -> dict[str, Any]:
    out = compute_metrics(Segment(
        trades=seg.trades.subset(mask),
        initial_capital=seg.initial_capital,
        data_start_ts=seg.data_start_ts,
        data_end_ts=seg.data_end_ts,
    ))
    return {k: out.get(k) for k in FIELDS}


def _top_mask(values: np.ndarray, n: int, keep_biggest: bool) -> np.ndarray:
    mask = np.ones(len(values), dtype=bool)
    if n <= 0 or n >= len(values):
        return np.zeros(len(values), dtype=bool) if n >= len(values) else mask
    order = np.argsort(values)
    drop = order[-n:] if keep_biggest else order[:n]
    mask[drop] = False
    return mask


def _delta(base: dict[str, Any], variant: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in FIELDS:
        b = base.get(key)
        v = variant.get(key)
        if isinstance(b, (int, float)) and isinstance(v, (int, float)):
            out[key] = round(float(v) - float(b), 4)
    return out


def variants(result: dict[str, Any], initial_capital: float = 10_000.0,
             max_trades_per_day: int = 1) -> dict[str, Any]:
    """Run every supported What-If variant against one backtest result."""
    seg = _segment(result, initial_capital)
    t = seg.trades
    n = t.count
    base = _pick(seg, np.ones(n, dtype=bool)) if n else {k: None for k in FIELDS}

    specs: list[tuple[str, str, np.ndarray]] = []
    pl = t.pl
    if n:
        specs.append(("exclude_best_1", "Drop the single best trade",
                      _top_mask(pl, 1, True)))
        specs.append(("exclude_worst_1", "Drop the single worst trade",
                      _top_mask(pl, 1, False)))
        pct = max(1, int(round(n * 0.05)))
        specs.append(("exclude_best_5pct", "Drop the best 5% of trades",
                      _top_mask(pl, pct, True)))
        specs.append(("exclude_worst_5pct", "Drop the worst 5% of trades",
                      _top_mask(pl, pct, False)))
        specs.append(("exclude_short", "Long side only",
                      np.asarray([s != "short" for s in t.side], dtype=bool)))
        every_second = np.zeros(n, dtype=bool)
        every_second[::2] = True
        specs.append(("every_second", "Take every second trade", every_second))
        overlapping = _overlap_mask(t)
        specs.append(("exclude_overlapping", "Skip trades opened while another is open",
                      ~overlapping))
        daily = _max_per_day_mask(t, max_trades_per_day)
        specs.append((f"max_{max_trades_per_day}_per_day",
                      f"At most {max_trades_per_day} trade(s) per day", daily))

    out: list[dict[str, Any]] = []
    for vid, label, mask in specs:
        metrics = _pick(seg, mask)
        out.append({"id": vid, "label": label, "trades": int(mask.sum()),
                    "metrics": metrics, "delta": _delta(base, metrics)})

    return {
        "baseline": base,
        "variants": out,
        "buckets": _buckets(t),
        "unsupported": dict(UNSUPPORTED),
        "trades": n,
    }


def _overlap_mask(t: TradeSet) -> np.ndarray:
    """True for trades entered before the previous trade closed."""
    mask = np.zeros(t.count, dtype=bool)
    if t.count == 0:
        return mask
    order = np.argsort(t.entry_ts, kind="stable")
    last_exit = -1
    for idx in order:
        if last_exit >= 0 and int(t.entry_ts[idx]) < last_exit:
            mask[idx] = True
        last_exit = max(last_exit, int(t.exit_ts[idx]))
    return mask


def _max_per_day_mask(t: TradeSet, per_day: int) -> np.ndarray:
    mask = np.zeros(t.count, dtype=bool)
    if t.count == 0:
        return mask
    per_day = max(1, int(per_day))
    counts: dict[int, int] = {}
    order = np.argsort(t.entry_ts, kind="stable")
    for idx in order:
        day = int(t.entry_ts[idx]) // 86400
        seen = counts.get(day, 0)
        if seen < per_day:
            mask[idx] = True
            counts[day] = seen + 1
    return mask


def _month_key(ts: int) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m")


def _buckets(t: TradeSet) -> dict[str, list[dict[str, Any]]]:
    """P/L by entry hour, weekday and calendar month."""

    def group(keyfn) -> list[dict[str, Any]]:
        acc: dict[Any, dict[str, float]] = {}
        for ts, value in zip(t.entry_ts, t.pl):
            key = keyfn(int(ts))
            slot = acc.setdefault(key, {"pl": 0.0, "n": 0, "wins": 0})
            slot["pl"] += float(value)
            slot["n"] += 1
            slot["wins"] += 1 if value > 0 else 0
        return [
            {"key": key, "pl": round(v["pl"], 2), "trades": int(v["n"]),
             "win_rate": round(v["wins"] / v["n"] * 100.0, 2) if v["n"] else 0.0}
            for key, v in sorted(acc.items(), key=lambda kv: str(kv[0]))
        ]

    return {
        "by_hour": group(lambda ts: (ts % 86400) // 3600),
        "by_weekday": group(lambda ts: (ts // 86400 + 3) % 7),
        "by_month": group(lambda ts: _month_key(ts)),
    }


def summarize(report: dict[str, Any], top: int = 3) -> str:
    """A compact text summary of a What-If report."""
    base = report.get("baseline") or {}
    lines = [
        f"What-If: {report.get('trades', 0)} trades, "
        f"net {base.get('NetProfitInPct')}%, DD {base.get('DrawdownPct')}%, "
        f"PF {base.get('ProfitFactor')}",
    ]
    scored = [v for v in report.get("variants", [])
              if isinstance(v["delta"].get("NetProfitInPct"), (int, float))]
    scored.sort(key=lambda v: v["delta"]["NetProfitInPct"])
    for v in scored[:top]:
        lines.append(
            f"  {v['label']}: net {v['delta']['NetProfitInPct']:+.2f} pp, "
            f"DD {v['delta']['DrawdownPct']:+.2f} pp, {v['trades']} trades")
    return "\n".join(lines)


def iter_variants(report: dict[str, Any]) -> Iterable[dict[str, Any]]:
    return iter(report.get("variants", []))
