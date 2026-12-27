"""SQX-compatible performance metrics (``Columns/Databanks`` equivalents).

Ported from the plain Java snippets that StrategyQuant X 145 ships in
``internal/extend/Snippets/SQ/Columns/Databanks`` (their header grants licence
owners the right to copy, modify and build derivative work), plus
``SQ/Functions/DailyEquityComputer`` and ``SQ/Functions/StatFunctions``.

Two behaviours are deliberate, because the SQX engine does them:

* A metric that another metric depends on is read back *rounded* (``round2``),
  exactly as ``StatsComputer`` stores it.  ``CalmarRatio`` therefore divides
  the rounded ``CAGR`` by the rounded ``DrawdownPct``.
* Division by zero follows ``SQUtils.safeDivide`` (0), with the per-metric
  special cases transcribed literally, including the few odd ones (Stability
  returns ``1`` rather than ``100`` when long and short profit are exactly
  equal; that is SQX's behaviour, not a bug introduced here).
* ``GrossLoss`` and ``AvgLoss`` are **positive** magnitudes (``GrossLoss`` sums
  ``Math.abs`` of losing orders), so ``ProfitFactor`` is gross profit / gross
  loss and stays positive.  ``AvgTrade`` is rounded to four decimals
  (``SQUtils.round``), unlike the ``round2`` metrics around it.

Everything is computed from a trade list (money P/L per closed trade, with
sides and timestamps) and, where a metric needs it, a data window.  Metrics
that need per-trade MFE/MAE or intrabar data are listed in ``UNSUPPORTED`` with
the reason instead of being guessed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Mapping

import numpy as np

# ----------------------------------------------------------------- primitives


def round2(value: float) -> float:
    """Java ``SQUtils.round2``: half-up to two decimals."""
    return _round(value, "0.01")


def round4(value: float) -> float:
    return _round(value, "0.0001")


def _round(value: float, quant: str) -> float:
    v = float(value)
    if not math.isfinite(v):
        return 0.0
    return float(Decimal(repr(v)).quantize(Decimal(quant), rounding=ROUND_HALF_UP))


def safe_div(numerator: float, denominator: float, default: float = 0.0) -> float:
    """``SQUtils.safeDivide``: zero instead of an exception."""
    try:
        if denominator == 0:
            return default
        return float(numerator) / float(denominator)
    except (TypeError, ValueError, ZeroDivisionError):
        return default


def _avg(values: np.ndarray) -> float:
    return float(values.mean()) if len(values) else 0.0


def _stdev_population(values: np.ndarray, mean: float) -> float:
    """``StatFunctions.computeStdev``: population standard deviation."""
    if len(values) == 0:
        return 0.0
    return float(np.sqrt(np.mean((values - mean) ** 2)))


# --------------------------------------------------------------------- inputs


@dataclass
class TradeSet:
    """Closed trades of one segment, in close-time order.

    ``pl`` is money P/L (already net of commission/swap).  ``bars`` and
    ``pct_pl`` are optional: without them the metrics that need them are
    reported as unavailable rather than approximated silently.
    """

    pl: np.ndarray
    side: np.ndarray = field(default_factory=lambda: np.array([], dtype=object))
    entry_ts: np.ndarray = field(default_factory=lambda: np.array([], dtype=np.int64))
    exit_ts: np.ndarray = field(default_factory=lambda: np.array([], dtype=np.int64))
    bars: np.ndarray | None = None
    pct_pl: np.ndarray | None = None

    def __post_init__(self) -> None:
        self.pl = np.asarray(self.pl, dtype=np.float64).ravel()
        n = len(self.pl)
        self.side = np.asarray(self.side, dtype=object).ravel()
        self.entry_ts = np.asarray(self.entry_ts, dtype=np.int64).ravel()
        self.exit_ts = np.asarray(self.exit_ts, dtype=np.int64).ravel()
        if len(self.side) != n:
            self.side = np.array(["long"] * n, dtype=object)
        if len(self.entry_ts) != n:
            self.entry_ts = np.zeros(n, dtype=np.int64)
        if len(self.exit_ts) != n:
            self.exit_ts = self.entry_ts.copy()
        if self.bars is not None:
            self.bars = np.asarray(self.bars, dtype=np.int64).ravel()
            if len(self.bars) != n:
                self.bars = None
        if self.pct_pl is not None:
            self.pct_pl = np.asarray(self.pct_pl, dtype=np.float64).ravel()
            if len(self.pct_pl) != n:
                self.pct_pl = None

    @property
    def count(self) -> int:
        return int(len(self.pl))

    def subset(self, mask: np.ndarray) -> "TradeSet":
        return TradeSet(
            pl=self.pl[mask],
            side=self.side[mask],
            entry_ts=self.entry_ts[mask],
            exit_ts=self.exit_ts[mask],
            bars=None if self.bars is None else self.bars[mask],
            pct_pl=None if self.pct_pl is None else self.pct_pl[mask],
        )

    @classmethod
    def from_trades(cls, trades: Iterable[Mapping[str, Any]]) -> "TradeSet":
        """Build from the engine/store trade dicts (``pnl``/``side``/timestamps)."""
        pl, side, entry, exit_ = [], [], [], []
        import pandas as pd

        for t in trades:
            value = t.get("pnl", t.get("profit", t.get("pl")))
            if value is None:
                continue
            pl.append(float(value))
            side.append(str(t.get("side", "long")).lower())
            for key, sink in (("entry_ts", entry), ("exit_ts", exit_)):
                raw = t.get(key)
                if raw is None:
                    sink.append(0)
                elif isinstance(raw, (int, np.integer)):
                    sink.append(int(raw))
                else:
                    ts = pd.Timestamp(raw)
                    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
                    sink.append(int(ts.timestamp()))
        return cls(pl=np.asarray(pl, dtype=np.float64),
                   side=np.asarray(side, dtype=object),
                   entry_ts=np.asarray(entry, dtype=np.int64),
                   exit_ts=np.asarray(exit_, dtype=np.int64))


@dataclass
class Segment:
    """One IS/OOS/full segment: its trades and the data window they ran on."""

    trades: TradeSet
    initial_capital: float = 10000.0
    data_start_ts: int | None = None
    data_end_ts: int | None = None
    months: float | None = None

    def window_days(self) -> float:
        start, end = self.data_start_ts, self.data_end_ts
        if start is None or end is None:
            return 0.0
        return max(0.0, (int(end) - int(start)) / 86400.0)

    def months_span(self) -> float:
        if self.months is not None:
            return float(self.months)
        days = self.window_days()
        if days > 0:
            return days / (365.25 / 12.0)
        t = self.trades
        if t.count:
            span = max(0, int(t.exit_ts.max()) - int(t.entry_ts.min())) / 86400.0
            return span / (365.25 / 12.0)
        return 0.0

    def years_span(self) -> float:
        months = self.months_span()
        return months / 12.0 if months > 0 else 0.0


# ------------------------------------------------------------------- registry


@dataclass(frozen=True)
class Metric:
    """One ``DatabankColumn``: identity, display metadata and provenance."""

    id: str
    label: str
    fmt: str  # money | pct | pips | int | ratio | text
    goal: str  # max | min | approx | ""
    lo: float | None = None
    hi: float | None = None
    depends: tuple[str, ...] = ()
    source: str = ""
    note: str = ""


_DB = "SQ/Columns/Databanks"

METRICS: dict[str, Metric] = {m.id: m for m in [
    Metric("NumberOfTrades", "Number of trades", "int", "approx", 0, 100000,
           source=f"{_DB}/NumberOfTrades.java"),
    Metric("NumberOfProfits", "Number of profits", "int", "max",
           source=f"{_DB}/NumberOfProfits.java"),
    Metric("NumberOfLosses", "Number of losses", "int", "min",
           source=f"{_DB}/NumberOfLosses.java"),
    Metric("NetProfit", "Net profit", "money", "max",
           source=f"{_DB}/NetProfit.java"),
    Metric("NetProfitInPct", "Net profit in %", "pct", "max",
           source=f"{_DB}/NetProfitInPct.java"),
    Metric("GrossProfit", "Gross profit", "money", "max",
           source=f"{_DB}/GrossProfit.java"),
    Metric("GrossLoss", "Gross loss", "money", "min",
           source=f"{_DB}/GrossLoss.java"),
    Metric("Drawdown", "Drawdown", "money", "min",
           source=f"{_DB}/Drawdown.java"),
    Metric("DrawdownPct", "Max DD %", "pct", "min",
           source=f"{_DB}/DrawdownPct.java"),
    Metric("AvgDrawdown", "Avg. drawdown", "money", "min",
           source=f"{_DB}/Drawdown.java",
           note="mean per-trade drawdown, stored by Drawdown"),
    Metric("AvgPctDrawdown", "Avg. % drawdown", "pct", "min",
           source=f"{_DB}/DrawdownPct.java",
           note="mean per-trade percent drawdown, stored by DrawdownPct"),
    Metric("AvgTrade", "Avg. trade", "money", "max",
           depends=("NumberOfTrades", "NetProfit"), source=f"{_DB}/AvgTrade.java",
           note="rounded to 4 decimals (SQUtils.round)"),
    Metric("AvgWin", "Avg. win", "money", "max",
           source=f"{_DB}/AvgWin.java"),
    Metric("AvgLoss", "Avg. loss", "money", "min",
           source=f"{_DB}/AvgLoss.java"),
    Metric("StandardDev", "StandardDev", "money", "min",
           depends=("AvgTrade",), source=f"{_DB}/StandardDev.java"),
    Metric("ProfitFactor", "Profit factor", "ratio", "max",
           depends=("NetProfit", "GrossProfit", "GrossLoss", "NumberOfTrades"),
           source=f"{_DB}/ProfitFactor.java"),
    Metric("Expectancy", "Expectancy", "money", "max",
           depends=("NetProfit", "NumberOfTrades"),
           source=f"{_DB}/Expectancy.java"),
    Metric("RExpectancy", "R Expectancy", "ratio", "max",
           depends=("NetProfit", "NumberOfTrades", "AvgLoss"),
           source=f"{_DB}/RExpectancy.java"),
    Metric("WinningPct", "Winning Percent", "pct", "max",
           depends=("NumberOfProfits", "NumberOfLosses"),
           source=f"{_DB}/WinningPct.java"),
    Metric("ReturnDDRatio", "Ret/DD Ratio", "ratio", "max",
           depends=("NetProfit", "Drawdown", "NumberOfTrades"),
           source=f"{_DB}/ReturnDDRatio.java"),
    Metric("RecoveryFactor", "RecoveryFactor", "ratio", "max",
           depends=("NetProfitInPct", "DrawdownPct"),
           source=f"{_DB}/RecoveryFactor.java"),
    Metric("CAGR", "CAGR", "pct", "max",
           source=f"{_DB}/CAGR.java"),
    Metric("CalmarRatio", "CalmarRatio", "ratio", "max",
           depends=("CAGR", "DrawdownPct"), source=f"{_DB}/CalmarRatio.java"),
    Metric("AnnualPctReturn", "Annual % Return", "pct", "max",
           source=f"{_DB}/AnnualPctReturn.java"),
    Metric("UlcerIndex", "Ulcer Index %", "pct", "min",
           depends=("NumberOfTrades",), source=f"{_DB}/UlcerIndex.java"),
    Metric("SQN", "SQN", "ratio", "max",
           depends=("AvgLoss", "NumberOfTrades", "AvgTradesPerMonth",
                    "Expectancy", "StandardDev"),
           source=f"{_DB}/SQN.java"),
    Metric("SQNScore", "SQN Score", "ratio", "max",
           depends=("SQN",), source=f"{_DB}/SQNScore.java"),
    Metric("Stability", "Stability", "ratio", "max",
           depends=("NetProfit",), source=f"{_DB}/Stability.java"),
    Metric("Stagnation", "Stagnation", "int", "min",
           source=f"{_DB}/Stagnation.java"),
    Metric("StagnationPct", "% Stagnation", "pct", "min",
           depends=("Stagnation",), source=f"{_DB}/StagnationPct.java"),
    Metric("Exposure", "Exposure", "pct", "min",
           source=f"{_DB}/Exposure.java"),
    Metric("AmbiguousTrades", "Ambiguous Trades", "int", "min",
           source=f"{_DB}/AmbiguousTrades.java"),
    Metric("AvgBarsInTrade", "Avg. Bars in Trade", "ratio", "min",
           source=f"{_DB}/AvgBarsInTrade.java"),
    Metric("MaxConsecWins", "Max Consec. Wins", "int", "max",
           source=f"{_DB}/MaxConsecWins.java"),
    Metric("MaxConsecLosses", "Max Consec. Losses", "int", "min",
           source=f"{_DB}/MaxConsecLosses.java"),
    Metric("AvgTradesPerMonth", "Avg. Trades Per Month", "ratio", "min",
           depends=("NumberOfTrades",), source=f"{_DB}/AvgTradesPerMonth.java"),
    Metric("Symmetry", "Symmetry", "pct", "max",
           depends=("NetProfit",), source=f"{_DB}/Symmetry.java"),
    Metric("TradesSymmetry", "Trades Symmetry", "pct", "max",
           depends=("NumberOfTrades",), source=f"{_DB}/TradesSymmetry.java"),
    Metric("PayoutRatio", "Payout ratio", "ratio", "max",
           depends=("AvgWin", "AvgLoss"), source=f"{_DB}/PayoutRatio.java"),
    Metric("WinLossRatio", "Win/Loss ratio", "ratio", "max",
           depends=("NumberOfProfits", "NumberOfLosses"),
           source=f"{_DB}/WinLossRatio.java"),
]}

UNSUPPORTED: dict[str, str] = {
    "BiggestMAE": "needs per-trade MAE",
    "TotalMFE": "needs per-trade MFE",
    "EdgeRatioInPips": "needs per-trade MFE/MAE",
    "ExitQuality": "needs per-trade MFE",
    "Efficiency": "needs per-trade MFE/MAE",
    "OpenDrawdown": "needs open-position MAE",
    "OpenDrawdownPct": "needs open-position MAE",
    "MaxIntradayDrawdown": "needs intrabar equity",
    "MaxTSIntradayDrawdown": "needs intrabar equity",
    "DrawdownPips": "needs per-trade pip sizing",
    "NetProfitInPips": "needs per-trade pip sizing",
    "AvgParametersStability": "walk-forward artefact",
    "WorstParametersStability": "walk-forward artefact",
    "BestWF": "walk-forward artefact",
    "ZScore": "trade-sequence statistic, not yet ported",
    "ZProbability": "trade-sequence statistic, not yet ported",
    "RSquared": "equity-curve statistic, not yet ported",
    "EquityAngle": "equity-curve statistic, not yet ported",
    "EquitySlope": "equity-curve statistic, not yet ported",
    "UlcerPerformanceIndex": "not yet ported",
    "KellyFormula": "not yet ported",
    "Fitness": "selection-time composite",
    "SharpeRatio": "engine.segment_metrics owns the 252-day Sharpe",
}


# ------------------------------------------------------------------ computing


def _daily_pl_series(trades: TradeSet) -> np.ndarray:
    """``DailyEquityComputer.computeDailyEquity`` for money P/L.

    One value per calendar day from the first to the last trade close, filled
    forward, with the two extra trailing days SQX appends (``3 + days``).
    """
    if trades.count == 0:
        return np.array([])
    order = np.argsort(trades.exit_ts, kind="stable")
    exit_ts = trades.exit_ts[order]
    pl = trades.pl[order]
    day0 = int(exit_ts[0] // 86400)
    day_n = int(exit_ts[-1] // 86400)
    size = 3 + (day_n - day0)
    out = np.zeros(size, dtype=np.float64)
    cumulative = 0.0
    running = 0.0
    day_value: dict[int, float] = {}
    for ts, value in zip(exit_ts, pl):
        cumulative += float(value)
        day_value[int(ts // 86400)] = cumulative
    for day in range(day0, day_n + 1):
        running = day_value.get(day, running)
        out[day - day0] = running
    if day_n > day0:
        out[day_n - day0 + 1:] = running
    return out


def _line(values: np.ndarray) -> np.ndarray:
    """``Stability.getLineValues``: straight line from first to last value."""
    n = len(values)
    if n == 0:
        return np.array([])
    y1 = float(values[0])
    y2 = float(values[-1])
    x = np.arange(n, dtype=np.float64)
    return y1 + ((y2 - y1) / (n - 0)) * (x - 0)


def _similarity(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) < 2 or len(b) < 2 or len(a) != len(b):
        return 0.0
    a_std = float(a.std())
    b_std = float(b.std())
    if a_std == 0 or b_std == 0:
        return 0.0
    return float(np.corrcoef(a, b)[0, 1])


def _sqn_r_multiples(trades: TradeSet, avg_loss: float) -> np.ndarray:
    divisor = abs(avg_loss) if avg_loss != 0 else 1.0
    return trades.pl / divisor


def _sqn_on_chunk(r: np.ndarray) -> float:
    if len(r) < 3:
        return 0.0
    mean = _avg(r)
    std = _stdev_population(r, mean)
    if abs(std) < 0.000001 or std == 0:
        return 0.0
    return (mean / std) * math.sqrt(len(r))


def _sqn_score(r: np.ndarray) -> float:
    """``SQN.computeSQNScore``: mean of 100-trade chunks, last one weighted."""
    chunks = 100
    index_from = 0
    total = 0.0
    iterations = 0
    while True:
        size = min(index_from + chunks, len(r))
        sqn = _sqn_on_chunk(r[index_from:size])
        coef = 1.0 if (size - index_from) >= chunks else (size - index_from) / chunks
        total += sqn * coef
        iterations += 1
        index_from += chunks
        if index_from > len(r) or size == len(r):
            break
    return total / iterations if iterations else 0.0


def _stagnation(trades: TradeSet) -> tuple[int, float]:
    """``Stagnation``: longest run without a new profit high, in days.

    Returns ``(days, pct_of_total_days)``.  The OOS-boundary correction in the
    Java version is not needed here: callers pass one segment's trades only.
    """
    if trades.count == 0:
        return 0, 0.0
    order = np.argsort(trades.exit_ts, kind="stable")
    pl = trades.pl[order]
    close_ts = trades.exit_ts[order]
    open_ts = trades.entry_ts[order]

    balance = 0.0
    high = 0.0
    peak_ts = int(close_ts[0])
    best = 0
    active = False
    for idx in range(len(pl)):
        balance += float(pl[idx])
        ts = int(close_ts[idx])
        if balance > high:
            if active:
                best = max(best, ts - peak_ts)
            peak_ts = ts
            high = balance
            active = False
        else:
            active = True
    if active:
        best = max(best, int(close_ts[-1]) - peak_ts)
    total_days = max(0, int(close_ts[-1]) - int(open_ts[0])) // 86400
    days = best // 86400
    pct = round2(safe_div(days, total_days) * 100.0) if total_days > 0 else 0.0
    return int(days), pct


def _exposure(seg: Segment) -> float:
    """``Exposure``: bar-hours held / bar-hours in the sample, in percent."""
    start, end = seg.data_start_ts, seg.data_end_ts
    t = seg.trades
    if start is None or end is None or t.count == 0:
        return 0.0
    total_hours = int((int(end) - int(start)) // 3600)
    if total_hours <= 0:
        return 0.0
    mask = np.zeros(total_hours, dtype=bool)
    for entry, exit_ in zip(t.entry_ts, t.exit_ts):
        hours = max(1, int((int(exit_) - int(entry)) // 3600))
        first = int((int(entry) - int(start)) // 3600)
        lo = max(0, first)
        hi = min(total_hours, first + hours)
        if lo < hi:
            mask[lo:hi] = True
    return round2(float(mask.sum()) / total_hours * 100.0)


def _consecutive(values: np.ndarray, positive: bool) -> int:
    best = run = 0
    for v in values:
        hit = v > 0 if positive else v < 0
        run = run + 1 if hit else 0
        best = max(best, run)
    return best


def _symmetry_percent(a: float, b: float) -> float:
    """``Symmetry.computeSymmetry`` / ``TradesSymmetry``'s shared rule."""
    if a == 0 or b == 0:
        return 0.0
    if a == b:
        return 1.0
    if (a < 0 and b < 0) or (a > 0 and b > 0):
        return min(abs(a), abs(b)) / (max(abs(a), abs(b)) / 100.0)
    return 0.0


def _trade_symmetry_percent(a: float, b: float) -> float:
    if a == 0 or b == 0:
        return 0.0
    if a == b:
        return 100.0
    return min(a, b) / (max(a, b) / 100.0)


def _drawdown_path(trades: TradeSet,
                   initial: float) -> tuple[float, float, float, float]:
    """Trade-close equity path -> drawdown statistics.

    Returns ``(max_dd_money, max_dd_pct, avg_dd_money, avg_pct_dd)``; the
    averages are means over the trades (zero when the trade is at a new high),
    which is how ``Drawdown``/``DrawdownPct`` store ``AvgDrawdown`` and
    ``AvgPctDrawdown``.
    """
    if trades.count == 0:
        return 0.0, 0.0, 0.0, 0.0
    equity = initial + np.cumsum(trades.pl)
    peak = np.maximum.accumulate(np.concatenate(([initial], equity)))[1:]
    dd = np.maximum(peak - equity, 0.0)
    pct = np.where(peak > 0, dd / peak * 100.0, 0.0)
    return (round2(float(dd.max())), round2(float(pct.max())),
            round2(abs(float(dd.mean()))), round2(abs(float(pct.mean()))))


def compute(seg: Segment) -> dict[str, float | None]:
    """Compute every supported SQX metric for one segment.

    Keys are the SQX ``DatabankColumn`` ids (``ProfitFactor``, ``SQN``, ...).
    Unsupported ids are absent; see ``UNSUPPORTED`` for the reason.
    """
    t = seg.trades
    n = t.count
    pl = t.pl
    wins = pl[pl > 0]
    losses = pl[pl < 0]
    initial = float(seg.initial_capital)

    dd_money, dd_pct, avg_dd_money, avg_pct_dd = _drawdown_path(t, initial)
    net = round2(float(pl.sum())) if n else 0.0
    gp = round2(float(wins.sum())) if len(wins) else 0.0
    # SQX's GrossLoss is a positive magnitude: it sums Math.abs of losers.
    gl = round2(abs(float(losses.sum()))) if len(losses) else 0.0
    # AvgTrade is the one base metric rounded to 4 decimals (SQUtils.round).
    avg_trade = round4(safe_div(net, n))
    months = seg.months_span()
    years = seg.years_span()
    avg_per_month = round2(safe_div(n, months)) if months > 0 else 0.0

    stats: dict[str, float | None] = {
        "NumberOfTrades": int(n),
        "NumberOfProfits": int(len(wins)),
        "NumberOfLosses": int(len(losses)),
        "NetProfit": net,
        "GrossProfit": gp,
        "GrossLoss": gl,
        "Drawdown": dd_money,
        "DrawdownPct": dd_pct,
        "AvgPctDrawdown": avg_pct_dd,
        "AvgDrawdown": avg_dd_money,
        "AvgTrade": avg_trade,
        "AvgTradesPerMonth": avg_per_month,
        "AvgBarsInTrade": round2(_avg(t.bars.astype(np.float64))) if t.bars is not None and n else 0.0,
        "AmbiguousTrades": int((t.bars == 0).sum()) if t.bars is not None and n else 0,
        "MaxConsecWins": _consecutive(pl, True),
        "MaxConsecLosses": _consecutive(pl, False),
    }

    # NetProfitInPct: sum of per-trade percentage P/L; without it, the
    # balance-relative net return (documented approximation).
    if t.pct_pl is not None and n:
        net_pct = round2(float(t.pct_pl.sum()))
    elif n:
        net_pct = round2((initial + net) / initial * 100.0 - 100.0) if initial > 0 else 0.0
    else:
        net_pct = 0.0
    stats["NetProfitInPct"] = net_pct

    # AvgWin / AvgLoss use GrossProfit/GrossLoss divided by counts (rounded
    # values, as StatsComputer stores them).
    stats["AvgWin"] = round2(safe_div(gp, len(wins)))
    stats["AvgLoss"] = round2(safe_div(gl, len(losses)))
    stats["PayoutRatio"] = round2(
        safe_div(stats["AvgWin"], abs(float(stats["AvgLoss"] or 0.0)))) \
        if stats["AvgLoss"] else 0.0
    stats["WinLossRatio"] = round2(safe_div(len(wins), len(losses)))
    stats["StandardDev"] = round2(
        _stdev_population(pl, float(stats["AvgTrade"]))) if n else 0.0
    stats["WinningPct"] = round2(
        safe_div(len(wins), len(wins) + len(losses)) * 100.0) if n else 0.0
    stats["Expectancy"] = round2(safe_div(net, n))

    # ProfitFactor
    if n == 0:
        stats["ProfitFactor"] = 0.0
    elif gl == 0:
        stats["ProfitFactor"] = 0.0 if net == 0 else 5.0
    else:
        stats["ProfitFactor"] = round2(gp / gl)

    # ReturnDDRatio
    if n == 0:
        stats["ReturnDDRatio"] = 0.0
    elif dd_money == 0:
        stats["ReturnDDRatio"] = 0.0 if net == 0 else 10.0
    else:
        stats["ReturnDDRatio"] = round2(safe_div(net, abs(dd_money)))

    # CAGR / AnnualPctReturn / CalmarRatio / RecoveryFactor
    if years <= 0 or initial <= 0 or (initial + net) <= 0:
        cagr = 0.0
    else:
        cagr = round2((math.pow((initial + net) / initial, 1.0 / years) - 1.0) * 100.0)
    stats["CAGR"] = cagr
    stats["AnnualPctReturn"] = round2(safe_div(net_pct, years)) if years > 0 else 0.0
    stats["CalmarRatio"] = round2(safe_div(cagr, dd_pct))
    stats["RecoveryFactor"] = round2(safe_div(net_pct, dd_pct))

    # RExpectancy
    avg_loss = float(stats["AvgLoss"] or 0.0)
    if n:
        rexp = 99999.0 if abs(avg_loss) == 0 else net / (n * abs(avg_loss))
    else:
        rexp = 0.0
    stats["RExpectancy"] = round4(rexp)

    # UlcerIndex: sqrt(sum(PctDD^2)) / numberOfTrades (SQX divides by count).
    if n:
        equity = initial + np.cumsum(pl)
        peak = np.maximum.accumulate(np.concatenate(([initial], equity)))[1:]
        pct_dd = np.where(peak > 0, np.maximum(peak - equity, 0.0) / peak * 100.0, 0.0)
        stats["UlcerIndex"] = round2(safe_div(math.sqrt(float((pct_dd ** 2).sum())), n))
    else:
        stats["UlcerIndex"] = 0.0

    # SQN + SQNScore
    r = _sqn_r_multiples(t, avg_loss) if n else np.array([])
    if n > 0:
        if n <= 100:
            sqn = _sqn_on_chunk(r)
        else:
            sqn = safe_div(float(stats["Expectancy"] or 0.0),
                           float(stats["StandardDev"] or 0.0)) * 10.0
        score = _sqn_score(r) * (avg_per_month * 12.0) / 100.0
    else:
        sqn = score = 0.0
    stats["SQN"] = round2(sqn)
    stats["SQNScore"] = round2(score)

    # Stability = correlation^2 between the daily-P/L curve and a straight
    # line from first to last value, signed by net profit.
    daily = _daily_pl_series(t)
    if len(daily) >= 2:
        similarity = _similarity(daily, _line(daily))
        stability = similarity ** 2
        if net < 0:
            stability *= -1.0
        stats["Stability"] = round2(stability)
    else:
        stats["Stability"] = 0.0

    # Stagnation (+pct), Exposure
    stag_days, stag_pct = _stagnation(t)
    stats["Stagnation"] = stag_days
    stats["StagnationPct"] = stag_pct
    stats["Exposure"] = _exposure(seg)

    # Symmetry (SQX returns 1 when the two sides are exactly equal) and
    # TradesSymmetry (returns 100 in the same case).
    long_pl = float(pl[t.side == "long"].sum())
    short_pl = float(pl[t.side == "short"].sum())
    stats["Symmetry"] = round2(_symmetry_percent(long_pl, short_pl))
    long_n = int((t.side == "long").sum())
    short_n = int((t.side == "short").sum())
    stats["TradesSymmetry"] = round2(_trade_symmetry_percent(long_n, short_n))

    return stats


LEGACY_ALIASES: dict[str, str] = {
    "trades": "NumberOfTrades",
    "net_return": "NetProfitInPct",
    "max_dd": "DrawdownPct",
    "return_dd": "ReturnDDRatio",
    "stagnation_days": "Stagnation",
    "profit_factor": "ProfitFactor",
    "win_rate": "WinningPct",
    "avg_trade": "AvgTrade",
}


def legacy(sqx: Mapping[str, float | None], sharpe: float = 0.0) -> dict[str, Any]:
    """The nine legacy ``engine.segment_metrics`` keys, backed by SQX metrics."""
    out: dict[str, Any] = {
        key: sqx.get(metric) for key, metric in LEGACY_ALIASES.items()
    }
    out["sharpe"] = sharpe
    return out


def available() -> list[str]:
    """Metric ids this module can compute."""
    return sorted(METRICS)


def catalogue() -> list[dict[str, Any]]:
    """Registry as plain data (for the API/UI)."""
    return [
        {"id": m.id, "label": m.label, "format": m.fmt, "goal": m.goal,
         "min": m.lo, "max": m.hi, "depends": list(m.depends),
         "source": m.source, "note": m.note}
        for m in METRICS.values()
    ]
