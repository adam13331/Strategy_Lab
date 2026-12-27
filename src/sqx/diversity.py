"""Keeping a generated bank diverse.

Random sampling plus fixed gates fills a bank with one idea at a dozen
parameter settings: every spec differs, so the structural hash never fires, and
correlation is not consulted during generation. Nothing here changes what a
strategy is worth; it decides whether another copy of it is worth keeping.

Three cheap, deterministic filters, in increasing cost:

``family``
    A coarse grouping — which indicators and rule sides, which exit policy
    types, which order type. Numeric parameters are deliberately excluded, so
    "RSI(14)+EMA(50)" and "RSI(15)+EMA(51)" are the same family.

``fingerprint``
    A near-duplicate of the *rule shape* with parameters bucketed to ~1.5×
    steps. Catches the same strategy re-sampled with a neighbouring parameter
    before it costs a backtest slot.

``correlation``
    |Pearson| of in-sample daily returns against the accepted set. Catches two
    different rule sets that trade the same way.

The bank report at the bottom measures an existing bank the same way, so the
effect of the filters is visible instead of assumed.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any, Iterable

import numpy as np

__all__ = [
    "family_key",
    "fingerprint",
    "is_daily_returns",
    "DiversificationTracker",
    "bank_report",
]


# ------------------------------------------------------------------ fingerprints
def _bucket(value: Any) -> int:
    """Parameter bucket: values within ~1.5× of each other share one."""
    try:
        v = abs(float(value))
    except (TypeError, ValueError):
        return 0
    if v <= 0:
        return 0
    return int(math.floor(math.log(v) / math.log(1.5)))


def _condition_key(cond: dict[str, Any], quantised: bool) -> tuple:
    """Dedupe key for one condition, in any condition schema."""
    if "lhs" in cond or cond.get("time_block") or cond.get("kind") == "time":
        return _normalized_key(cond, quantised)
    operand = cond.get("operand") or {}
    value = operand.get("value")
    key = (
        cond.get("indicator"), cond.get("output"), cond.get("operator"),
        operand.get("kind"),
        int(cond.get("shift", 0) or 0),
        _bucket(value) if quantised and value is not None else None,
        # Two rules with the same (absent) level but a different series are
        # different ideas.
        str(operand.get("series") or "") or None,
    )
    if not quantised:
        return key
    params = tuple(sorted(
        (name, _bucket(val)) for name, val in (cond.get("params") or {}).items()))
    return key + (params,)


def _normalized_key(cond: dict[str, Any], quantised: bool) -> tuple:
    """v2 / time-block conditions: key both sides by block, output and shift."""
    from . import conditions

    norm = conditions.normalize(cond)
    if norm.time_block:
        return ("time", norm.time_block, norm.time_value, norm.shift)

    def ref_key(ref: conditions.Ref | None) -> tuple | None:
        if ref is None:
            return None
        if not quantised:
            return (ref.block, ref.output, ref.shift)
        return (ref.block, ref.output, ref.shift, tuple(sorted(
            (name, _bucket(val)) for name, val in (ref.params or {}).items())))

    if norm.kind == "ref":
        rhs: tuple = ("ref", ref_key(norm.rhs))
    elif norm.kind == "series":
        rhs = ("series", norm.series)
    elif norm.kind == "level":
        rhs = ("level", _bucket(norm.level) if quantised and norm.level is not None
               else norm.level)
    else:
        rhs = ("none",)
    return ("v2", ref_key(norm.lhs), norm.op, rhs)


def _condition_blocks(cond: dict[str, Any]) -> list[str]:
    """Indicator blocks a condition reads, whatever schema it uses."""
    from . import conditions

    try:
        return [ref.block for ref in conditions.condition_refs(cond)]
    except ValueError:
        return [str(cond.get("indicator") or "")]


def _policy(policy: dict[str, Any] | None) -> str:
    policy = policy or {}
    mode = policy.get("mode") or "none"
    if mode == "none":
        return "none"
    return f"{policy.get('type', 'atr')}"


def _rule_shape(spec: dict[str, Any], quantised: bool) -> tuple:
    entry = spec.get("entry") or {}
    parts = []
    for side in ("long", "short"):
        conds = tuple(sorted(_condition_key(c, quantised)
                             for c in (entry.get(side) or [])))
        parts.append((side, conds))
    return tuple(parts)


def fingerprint(spec: dict[str, Any] | None) -> str:
    """Near-duplicate key: rule shape with parameters coarsely bucketed."""
    if not spec:
        return ""
    ex = spec.get("exit") or {}
    orders = (spec.get("execution") or {}).get("orders") or [{"type": "market"}]
    order_type = ",".join(sorted(str(o.get("type", "market")) for o in orders))
    return "|".join((
        str(spec.get("direction") or "both"),
        repr(_rule_shape(spec, True)),
        _policy(ex.get("stop_loss")),
        _policy(ex.get("take_profit")),
        str((ex.get("trailing") or {}).get("mode") or "none"),
        str(ex.get("opposite_signal") or "ignore"),
        "bars" if int(ex.get("max_bars_in_trade") or 0) > 0 else "open",
        order_type,
    ))


def family_key(spec: dict[str, Any] | None) -> str:
    """Coarse family: the idea, without any of its numbers."""
    if not spec:
        return ""
    entry = spec.get("entry") or {}
    ex = spec.get("exit") or {}
    ids = sorted({b for side in ("long", "short")
                  for c in (entry.get(side) or []) for b in _condition_blocks(c)})
    exit_ids = sorted({b
                       for c in (ex.get("conditions") or [])
                       + (ex.get("conditions_long") or [])
                       + (ex.get("conditions_short") or [])
                       for b in _condition_blocks(c)})
    orders = (spec.get("execution") or {}).get("orders") or [{"type": "market"}]
    order_type = ",".join(sorted(str(o.get("type", "market")) for o in orders))
    rule_shape = _rule_shape(spec, False)
    sides = "".join(side[0] for side, conds in rule_shape if conds)
    return "|".join((
        str(spec.get("direction") or "both"),
        "+".join(ids) or "none",
        ">".join(exit_ids) or "none",
        _policy(ex.get("stop_loss")),
        _policy(ex.get("take_profit")),
        str((ex.get("trailing") or {}).get("mode") or "none"),
        order_type,
        sides,
    ))


# ------------------------------------------------------------------- correlations
def is_daily_returns(daily_eq: Iterable[float], day_ts: Iterable[int],
                     split_day: int) -> dict[int, float]:
    """In-sample daily returns, keyed by day timestamp.

    ``day_ts`` is the engine's daily grid; the first day has no return and is
    skipped. A zero-equity day is skipped rather than turned into an infinite
    return.
    """
    eq = np.asarray(list(daily_eq), dtype=np.float64)
    days = np.asarray(list(day_ts), dtype=np.int64)
    n = min(int(split_day or len(eq)), len(eq), len(days))
    out: dict[int, float] = {}
    for i in range(1, n):
        prev, cur = eq[i - 1], eq[i]
        if prev > 0:
            out[int(days[i])] = float(cur / prev - 1.0)
    return out


class DiversificationTracker:
    """Accepted strategies, their families and their return series."""

    def __init__(self, cfg: Any, target: int = 0) -> None:
        def field(name: str, default: Any) -> Any:
            if isinstance(cfg, dict):
                return cfg.get(name, default)
            return getattr(cfg, name, default)

        self.enabled = bool(field("enabled", True))
        # ``corr_limit`` rather than ``max_correlation``: the method below
        # computes the maximum, the attribute is the threshold it is compared to.
        self.corr_limit = float(field("max_correlation", 0.9) or 0.0)
        self.min_trades = int(field("min_trades", 20) or 0)
        self.near_duplicate = bool(field("near_duplicate", True))
        self.family_cap = int(field("family_cap", 0) or 0)
        self.family_cap_pct = float(field("family_cap_pct", 0.0) or 0.0)
        self.target = int(target or 0)

        self.family_counts: Counter[str] = Counter()
        self.fingerprints: dict[str, str] = {}
        self.ids: list[str] = []
        self._days: dict[int, int] = {}
        self._days_sorted: list[int] = []
        self._matrix = np.empty((0, 0), dtype=np.float64)

    # -- limits --------------------------------------------------------
    @property
    def cap_per_family(self) -> int:
        if self.family_cap > 0:
            return self.family_cap
        if self.family_cap_pct > 0 and self.target > 0:
            return max(1, int(math.ceil(self.target * self.family_cap_pct / 100.0)))
        return 0

    # -- storage -------------------------------------------------------
    def _ensure_days(self, days: Iterable[int]) -> None:
        new = [int(d) for d in days if int(d) not in self._days]
        if not new:
            return
        all_days = sorted({*self._days, *new})
        remap = {d: i for i, d in enumerate(all_days)}
        matrix = np.full((len(self.ids), len(all_days)), np.nan, dtype=np.float64)
        if self.ids and self._days_sorted:
            cols = [remap[d] for d in self._days_sorted]
            matrix[:, cols] = self._matrix
        self._days = remap
        self._days_sorted = all_days
        self._matrix = matrix

    def _vector(self, returns: dict[int, float]) -> np.ndarray:
        self._ensure_days(returns.keys())
        vector = np.full(len(self._days_sorted), np.nan, dtype=np.float64)
        for day, value in returns.items():
            col = self._days.get(int(day))
            if col is not None:
                vector[col] = value
        return vector

    def max_correlation(self, returns: dict[int, float]) -> tuple[float | None, str | None]:
        """Largest |corr| against the accepted set, with the nearest strategy."""
        if not self.ids or not returns:
            return None, None
        vector = self._vector(returns)
        matrix = self._matrix
        mask = np.isfinite(matrix) & np.isfinite(vector)[None, :]
        n = mask.sum(axis=1)
        usable = n >= 5
        if not bool(usable.any()):
            return None, None
        safe_n = np.maximum(n, 1)
        m = np.where(mask, matrix, 0.0)
        v = np.where(mask, vector[None, :], 0.0)
        mu = m.sum(axis=1) / safe_n
        mv = v.sum(axis=1) / safe_n
        cov = (m * v).sum(axis=1) / safe_n - mu * mv
        var_m = (m * m).sum(axis=1) / safe_n - mu * mu
        var_v = (v * v).sum(axis=1) / safe_n - mv * mv
        den = np.sqrt(np.maximum(var_m * var_v, 0.0))
        corr = np.where(den > 1e-18, cov / np.where(den > 1e-18, den, 1.0), np.nan)
        corr = np.where(usable, corr, np.nan)
        if not np.isfinite(corr).any():
            return None, None
        idx = int(np.nanargmax(np.abs(corr)))
        return round(float(corr[idx]), 4), self.ids[idx]

    def add(self, strategy_id: str, spec: dict[str, Any],
            returns: dict[int, float]) -> None:
        vector = self._vector(returns)
        if self._matrix.size:
            self._matrix = np.vstack([self._matrix, vector[None, :]])
        else:
            self._matrix = vector[None, :]
        self.ids.append(strategy_id)
        self.family_counts[family_key(spec)] += 1
        self.fingerprints.setdefault(fingerprint(spec), strategy_id)

    # -- the check -----------------------------------------------------
    def check(self, spec: dict[str, Any], returns: dict[int, float],
              trades: int) -> dict[str, Any]:
        """Decide whether to keep a candidate that already passed the gates."""
        reason: str | None = None
        family = family_key(spec)
        if self.near_duplicate:
            fp = fingerprint(spec)
            existing = self.fingerprints.get(fp)
            if existing is not None:
                reason = f"near_duplicate:{existing}"
        if reason is None:
            cap = self.cap_per_family
            if cap and self.family_counts[family] >= cap:
                reason = f"family_cap:{cap}"
        corr = None
        nearest = None
        if reason is None and trades >= self.min_trades:
            corr, nearest = self.max_correlation(returns)
            if corr is not None and abs(corr) > self.corr_limit:
                reason = f"correlation:{corr:.3f}:{nearest}"
        return {"reject": reason, "corr_max": corr, "nearest": nearest,
                "family": family}

    def summary(self) -> dict[str, Any]:
        return {
            "accepted": len(self.ids),
            "families": len(self.family_counts),
            "largest_family": max(self.family_counts.values(), default=0),
            "cap_per_family": self.cap_per_family,
            "max_correlation": self.corr_limit,
        }


# ------------------------------------------------------------------ bank report
def _clusters(corr: Any, ids: list[str], threshold: float) -> list[dict[str, Any]]:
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

    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            value = corr.loc[a, b] if (a in corr.index and b in corr.columns) else np.nan
            if np.isfinite(value) and abs(float(value)) >= threshold:
                union(a, b)
    groups: dict[str, list[str]] = {}
    for sid in ids:
        groups.setdefault(find(sid), []).append(sid)
    return [{"size": len(v),
             "members": sorted(v)[:8],
             "representative": sorted(v)[0]}
            for v in sorted(groups.values(), key=lambda g: -len(g))]


def _equity_timestamps(raw: Any) -> Any:
    """Parse stored ts values: dates, epoch seconds or epoch milliseconds."""
    import pandas as pd

    if pd.api.types.is_datetime64_any_dtype(raw):
        return raw
    values = pd.Series(raw)
    numeric = pd.to_numeric(values, errors="coerce")
    if len(values) and numeric.notna().all():
        unit = "ms" if float(numeric.abs().max()) > 1e11 else "s"
        return pd.to_datetime(numeric, unit=unit)
    return pd.to_datetime(values, errors="coerce")


def bank_report(bank_id: str, threshold: float = 0.8,
                limit: int = 200) -> dict[str, Any]:
    """How diverse one bank is: correlations, clusters and family counts."""
    import pandas as pd

    from .settings import bank_dir
    from .store import store

    rows = store.list_bank_strategies(bank_id, limit=limit)
    series: dict[str, Any] = {}
    families: Counter[str] = Counter()
    folder = bank_dir(bank_id)
    for row in rows:
        sid = str(row.get("strategy_id"))
        path = folder / f"{sid}_equity.parquet"
        if path.is_file():
            try:
                df = pd.read_parquet(path)
            except Exception:  # noqa: BLE001 - one bad file must not kill the report
                df = None
            if df is not None and len(df):
                if "segment" in df.columns:
                    df = df[df["segment"].astype(str) == "IS"]
                if len(df) >= 10:
                    eq = pd.Series(
                        df["equity"].astype(float).to_numpy(),
                        index=_equity_timestamps(df["ts"])).dropna()
                    if len(eq) >= 10:
                        series[sid] = eq.pct_change().dropna()
        rec = store.get_bank_strategy(bank_id, sid)
        if rec is not None:
            families[family_key(rec.get("spec") or {})] += 1

    ids = sorted(series)
    if len(ids) < 2:
        return {
            "bank_id": bank_id, "strategies": len(rows), "with_equity": len(ids),
            "threshold": threshold, "pairs": {}, "clusters": [], "families": {},
            "top_pairs": [], "median_max_corr": None, "matrix": None,
            "message": "Not enough stored equity curves to measure correlation.",
        }

    frame = pd.DataFrame({sid: series[sid] for sid in ids})
    corr = frame.corr(min_periods=10)
    values: list[float] = []
    per_strategy_max: dict[str, float] = {}
    top: list[dict[str, Any]] = []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            value = corr.loc[a, b]
            if not np.isfinite(value):
                continue
            value = float(value)
            values.append(value)
            per_strategy_max[a] = max(per_strategy_max.get(a, 0.0), abs(value))
            per_strategy_max[b] = max(per_strategy_max.get(b, 0.0), abs(value))
            top.append({"a": a, "b": b, "corr": round(value, 4)})
    top.sort(key=lambda r: -abs(r["corr"]))
    pairs = {
        "count": len(values),
        "mean": round(float(np.mean(values)), 4) if values else None,
        "median": round(float(np.median(values)), 4) if values else None,
        "p90": round(float(np.percentile(values, 90)), 4) if values else None,
        "max": round(max(values), 4) if values else None,
        "above_threshold": sum(1 for v in values if abs(v) >= threshold),
    }
    matrix = None
    if len(ids) <= 80:
        matrix = {
            "ids": ids,
            "values": [[round(float(corr.loc[a, b]), 3) for b in ids] for a in ids],
        }
    return {
        "bank_id": bank_id,
        "strategies": len(rows),
        "with_equity": len(ids),
        "threshold": threshold,
        "pairs": pairs,
        "clusters": _clusters(corr, ids, threshold),
        "families": dict(families.most_common()),
        "top_pairs": top[:10],
        "median_max_corr": round(float(np.median(list(per_strategy_max.values()))), 4)
        if per_strategy_max else None,
        "matrix": matrix,
        "message": None,
    }
