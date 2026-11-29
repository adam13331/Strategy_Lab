from __future__ import annotations

import hashlib
import json
import random
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from .indicators import INDICATORS, catalogue, default_indicator_config
# Every catalogue indicator is a StrategyQuant port that the exported EA
# attaches with iCustom, so the catalogue is the list of validated ids.
_VALIDATED = set(INDICATORS)

OPERATORS = ["gt", "lt", "ge", "le", "cross_above", "cross_below"]


class ParamRange(BaseModel):
    min: float
    max: float
    step: float = 1


class IndicatorSetting(BaseModel):
    enabled: bool = True
    params: dict[str, ParamRange] = Field(default_factory=dict)


class Policy(BaseModel):
    mode: Literal["always", "never", "may"] = "may"
    type: Literal["fixed", "atr"] = "atr"
    pips_min: float = 20
    pips_max: float = 80
    pips_step: float = 1
    atr_period_min: int = 7
    atr_period_max: int = 21
    atr_period_step: int = 2
    atr_mult_min: float = 1.5
    atr_mult_max: float = 4.0
    atr_mult_step: float = 0.25


class EntryOrders(BaseModel):
    """How entry signals are turned into fills.

    Exactly one entry order type is used per strategy: ``market`` fills on the
    next M1 bar, ``limit`` and ``stop`` become pending orders at a sampled
    distance from the signal price.  When ``max_orders`` is greater than one,
    several pending orders of that type are placed together and the first one
    to trigger wins (the rest are cancelled).
    """

    types: list[Literal["market", "limit", "stop"]] = Field(
        default_factory=lambda: ["market"])
    max_orders: int = 2
    distance_type: Literal["fixed", "atr"] = "atr"
    pips_min: float = 5.0
    pips_max: float = 40.0
    pips_step: float = 1.0
    atr_period_min: int = 7
    atr_period_max: int = 21
    atr_period_step: int = 2
    atr_mult_min: float = 0.25
    atr_mult_max: float = 1.5
    atr_mult_step: float = 0.25
    expiry_bars_min: int = 1
    expiry_bars_max: int = 60
    expiry_bars_step: int = 1

    @field_validator("types")
    @classmethod
    def _types(cls, v: list[str]) -> list[str]:
        """Keep a single order type; legacy multi-type configs keep the first."""
        out = [t for t in ("market", "limit", "stop") if t in set(v)]
        return out[:1] or ["market"]

    @field_validator("max_orders")
    @classmethod
    def _max_orders(cls, v: int) -> int:
        return min(3, max(1, int(v)))


class Trailing(BaseModel):
    mode: Literal["none", "use"] = "none"
    atr_period_min: int = 7
    atr_period_max: int = 21
    atr_period_step: int = 2
    atr_mult_min: float = 1.5
    atr_mult_max: float = 4.0
    atr_mult_step: float = 0.25


class Risk(BaseModel):
    sizing: Literal["fixed_lot", "risk_percent"] = "fixed_lot"
    fixed_lot: float = 0.10
    risk_percent: float = 1.0
    leverage: float = 30.0
    balance: float = 10000.0
    spread_pips: float = 0.3
    commission_per_lot: float = 0.0
    slippage_pips: float = 0.0


class Session(BaseModel):
    start_hour: int = 0
    end_hour: int = 23
    close_at_end: bool = True
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        return sorted({int(d) for d in v if 0 <= int(d) <= 6})


class Gates(BaseModel):
    min_trades: int = 20
    min_sharpe: float = 0.3
    max_stagnation_days: int = 365
    min_return_dd: float = 0.5
    max_drawdown_pct: float = 100.0
    min_profit_factor: float = 0.0
    min_win_rate: float = 0.0


class Acceptance(BaseModel):
    """Which segment gates a strategy, and how its decay is bounded.

    ``is_gates`` applies to the in-sample region.  ``oos_gates`` is kept for
    projects that opt back into gating on out-of-sample data
    (``SplitPlan.oos_report_only``), but by default OOS is a report-only
    holdout: using it for selection is what makes an "out-of-sample" number
    meaningless.
    """

    is_gates: Gates = Field(default_factory=lambda: Gates(
        min_trades=20, min_sharpe=0.1, max_stagnation_days=1500, min_return_dd=0.2))
    oos_gates: Gates = Field(default_factory=lambda: Gates(
        min_trades=10, min_sharpe=0.05, max_stagnation_days=1700, min_return_dd=0.1))
    # Decay gates: OOS metric / IS metric.  0 disables the check.
    min_oos_is_net_return: float = 0.0
    min_oos_is_sharpe: float = 0.0
    min_oos_is_return_dd: float = 0.0
    min_oos_is_profit_factor: float = 0.0
    # Promotion score penalty per condition above the first.  Selection (the
    # gates above) is unchanged on purpose: complexity biases the ranking of
    # what gets promoted, it must not reject a strategy for being simple.
    complexity_penalty: float = Field(0.02, ge=0.0, le=1.0)
    # Keeping the accepted set from filling up with one idea at many parameter
    # settings.  None of this weakens a gate: it only refuses to spend a result
    # slot on another copy of what is already in the bank.
    diversification: "Diversification" = Field(default_factory=lambda: Diversification())


class Diversification(BaseModel):
    """Deduplication and diversity limits applied when a candidate is accepted.

    ``family_cap`` (absolute) and ``family_cap_pct`` (percent of the accepted
    target) cap how many strategies may come from one coarse family; 0 disables
    each.  ``max_correlation`` is |Pearson| of in-sample daily returns against
    the accepted set; ``min_trades`` keeps noisy short histories out of the
    comparison.
    """

    enabled: bool = True
    max_correlation: float = Field(0.90, ge=0.0, le=1.0)
    min_trades: int = Field(20, ge=0)
    near_duplicate: bool = True
    family_cap: int = Field(0, ge=0)
    family_cap_pct: float = Field(0.0, ge=0.0, le=100.0)


class QuickChecks(BaseModel):
    """Cheap cross-checks applied to a candidate before it is persisted.

    These are the build-time filters StrategyQuant X runs inside the builder:
    a strategy that only works from one start bar, or that dies when costs
    double, is dropped before it can occupy a result slot.  They run on
    candidates that already passed the gates, so the cost stays negligible.
    """

    enabled: bool = True
    start_bar: bool = True
    start_bar_offsets: int = Field(2, ge=1, le=5)
    start_bar_min_shift_pct: float = Field(10.0, ge=1.0, le=60.0)
    max_sharpe_drop_pct: float = Field(40.0, ge=0.0, le=100.0)
    cost_multiplier: float = Field(2.0, ge=1.0, le=10.0)
    cost_max_sharpe_drop_pct: float = Field(50.0, ge=0.0, le=100.0)
    skip_trade_pct: float = Field(0.10, ge=0.0, le=0.5)
    skip_max_net_drop_pct: float = Field(50.0, ge=0.0, le=100.0)


class SplitPlan(BaseModel):
    """In-sample / out-of-sample layout (the no-trade gap is ``purge_days``).

    ``oos_report_only`` keeps OOS out of selection; with it off the OOS gates
    are enforced in addition to the in-sample gates.
    """

    purge_days: int = Field(2, ge=0, le=30)
    oos_report_only: bool = True
    quick_checks: QuickChecks = Field(default_factory=QuickChecks)


class GenerateConfig(BaseModel):
    symbols: list[str] = Field(default_factory=list)
    timeframe: str = "H4"
    direction: Literal["long", "short", "both"] = "both"
    opposite_signal: Literal["ignore", "reverse", "ignore_or_reverse"] = "ignore_or_reverse"
    stop_loss: Policy = Field(default_factory=lambda: Policy(mode="may", type="atr"))
    take_profit: Policy = Field(default_factory=lambda: Policy(mode="may", type="fixed"))
    orders: EntryOrders = Field(default_factory=EntryOrders)
    trailing: Trailing = Field(default_factory=Trailing)
    max_entry_indicators: int = 3
    max_exit_indicators: int = 1
    indicators: dict[str, IndicatorSetting] = Field(default_factory=dict)
    precision: str = "m1_ohlc"
    generation_precision: str = "m1_ohlc"
    fidelity: str = "m1_ohlc"
    generation_quality: str = "1min_ohlc"
    quality: str = "1min_ohlc"
    model: int = 1
    generation_model: int = 1
    backtest_quality: int = 1
    modelling_quality: int = 1
    session: Session = Field(default_factory=Session)
    risk: Risk = Field(default_factory=Risk)
    acceptance: Acceptance = Field(default_factory=Acceptance)
    split: SplitPlan = Field(default_factory=SplitPlan)
    oos_pct: int = 40
    target_accepted: int = 200
    seed: int = 42

    @field_validator("oos_pct")
    @classmethod
    def _oos(cls, v: int) -> int:
        if not 5 <= v <= 90:
            raise ValueError("OOS percent must be between 5 and 90")
        return v


def default_config(symbols: list[str] | None = None) -> GenerateConfig:
    return GenerateConfig(
        symbols=symbols or [],
        indicators={k: IndicatorSetting(**v) for k, v in default_indicator_config().items()},
    )


# ------------------------------------------------------------------ helpers
# A4: at most this many steps across any single numeric parameter.
GRID_MAX_VALUES = 6


def _grid(rng: random.Random, lo: float, hi: float, step: float, integer: bool = True):
    """One value from [lo, hi], on a grid of at most GRID_MAX_VALUES + 1 stops.

    Coarse on purpose. An indicator can only be cached -- and its condition mask
    reused by the next candidate -- if the sampler comes back to a parameter set
    it already drew. Sampling every integer of a 5..40 range (and every 0.5 of a
    30..95 percentage) made that essentially never happen: measured reuse was
    18% after 200 attempts, so every attempt paid full compute for the same
    indicator. The configured range still applies; only its resolution is
    coarsened.
    """
    if hi < lo:
        lo, hi = hi, lo
    step = step if step and step > 0 else 1
    span = hi - lo
    if span > 0:
        min_step = span / GRID_MAX_VALUES
        if step < min_step:
            step = round(min_step / step) * step or min_step
    n = int(round((hi - lo) / step))
    value = lo + rng.randint(0, n) * step
    value = min(max(value, lo), hi)
    return int(round(value)) if integer else round(float(value), 6)


def sample_params(rng: random.Random, ind_id: str,
                  settings: dict[str, IndicatorSetting]) -> dict[str, Any]:
    ind = INDICATORS[ind_id]
    cfg = settings.get(ind_id)
    out: dict[str, float] = {}
    for p in ind.params:
        if p.text:
            out[p.name] = p.default
            continue
        if p.choices:
            out[p.name] = rng.choice(p.choices)
            continue
        r = cfg.params.get(p.name) if cfg else None
        lo = r.min if r else p.min
        hi = r.max if r else p.max
        step = r.step if r else p.step
        # A saved generation config can carry a range wider than the parameter
        # allows (one 2..200 range for periods, session hours/minutes and
        # applied-price codes). The engine would compute with the illegal value
        # while MT5's indicator rejects it and falls back, so the two sides stop
        # agreeing: the catalogue domain always wins.
        if hi < p.min or lo > p.max:
            lo, hi = p.min, p.max
        else:
            lo, hi = max(lo, p.min), min(hi, p.max)
        out[p.name] = _grid(rng, lo, hi, step, p.integer)
    return out


def _condition(rng: random.Random, ind_id: str,
               settings: dict[str, IndicatorSetting]) -> dict[str, Any]:
    ind = INDICATORS[ind_id]
    out = rng.choice(ind.outputs)
    params = sample_params(rng, ind_id, settings)
    if out.kind == "bool":
        operator = "is_true"
        operand = {"kind": "none", "value": None}
    elif out.kind == "price":
        operator = rng.choice(OPERATORS)
        operand = {"kind": "price", "value": None}
    else:
        operator = rng.choice(OPERATORS)
        level = rng.choice(out.levels) if out.levels else 0
        operand = {"kind": "level", "value": level}
    return {
        "indicator": ind_id,
        "output": out.key,
        "operator": operator,
        "params": params,
        "operand": operand,
    }


def _enabled_rule_indicators(cfg: GenerateConfig) -> list[str]:
    ids = []
    for ind_id, setting in cfg.indicators.items():
        if setting.enabled and ind_id in INDICATORS and ind_id in _VALIDATED:
            ids.append(ind_id)
    if not ids:
        raise ValueError("No indicators enabled")
    return ids


def _resolve_policy(rng: random.Random, policy: Policy, kind: str) -> dict[str, Any]:
    mode = policy.mode
    if mode == "may":
        mode = "always" if rng.random() < 0.5 else "never"
    if mode == "never":
        return {"mode": "none", "type": None}
    typ = policy.type
    if typ == "fixed":
        pips = _grid(rng, policy.pips_min, policy.pips_max, policy.pips_step, False)
        return {"mode": kind, "type": "fixed", "pips": pips}
    period = _grid(rng, policy.atr_period_min, policy.atr_period_max,
                   policy.atr_period_step, True)
    mult = _grid(rng, policy.atr_mult_min, policy.atr_mult_max,
                 policy.atr_mult_step, False)
    return {"mode": kind, "type": "atr", "atr_period": period, "atr_mult": mult}


def _pending_order(rng: random.Random, policy: EntryOrders, typ: str) -> dict[str, Any]:
    if policy.distance_type == "fixed":
        return {"type": typ, "distance_type": "fixed",
                "pips": _grid(rng, policy.pips_min, policy.pips_max,
                              policy.pips_step, False)}
    return {"type": typ, "distance_type": "atr",
            "atr_period": _grid(rng, policy.atr_period_min,
                                policy.atr_period_max,
                                policy.atr_period_step, True),
            "atr_mult": _grid(rng, policy.atr_mult_min,
                              policy.atr_mult_max,
                              policy.atr_mult_step, False)}


def _resolve_orders(rng: random.Random, cfg: GenerateConfig) -> dict[str, Any]:
    policy = cfg.orders
    # One entry order type per strategy: market, limit or stop.
    typ = (list(policy.types) or ["market"])[0]
    if typ == "market":
        return {"orders": [{"type": "market"}],
                "expiry_bars": 0, "oco": True}

    count = rng.randint(1, min(3, policy.max_orders))
    orders: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for _ in range(count):
        order = _pending_order(rng, policy, typ)
        key = (order.get("pips"), order.get("atr_period"), order.get("atr_mult"))
        if key in seen:
            continue
        seen.add(key)
        orders.append(order)
    if not orders:
        orders.append(_pending_order(rng, policy, typ))
    expiry = _grid(rng, policy.expiry_bars_min, policy.expiry_bars_max,
                   policy.expiry_bars_step, True)
    return {"orders": orders, "expiry_bars": int(expiry), "oco": True}


def _resolve_trailing(rng: random.Random, cfg: GenerateConfig) -> dict[str, Any]:
    if cfg.trailing.mode == "none":
        return {"mode": "none"}
    t = cfg.trailing
    return {
        "mode": "use",
        "type": "atr",
        "atr_period": _grid(rng, t.atr_period_min, t.atr_period_max, t.atr_period_step, True),
        "atr_mult": _grid(rng, t.atr_mult_min, t.atr_mult_max, t.atr_mult_step, False),
    }


def sample_strategy(rng: random.Random, cfg: GenerateConfig,
                    symbol: str | None = None) -> dict[str, Any]:
    pool = _enabled_rule_indicators(cfg)
    sym = symbol or rng.choice(cfg.symbols)
    direction = cfg.direction
    entry: dict[str, Any] = {"long": [], "short": []}
    sides = ["long", "short"] if direction == "both" else [direction]
    for side in sides:
        hi = max(1, cfg.max_entry_indicators)
        lo = max(1, hi - 1) if hi >= 2 else 1
        n = rng.randint(lo, hi)
        used: set[tuple] = set()
        for _ in range(n):
            for _try in range(12):
                ind_id = rng.choice(pool)
                c = _condition(rng, ind_id, cfg.indicators)
                key = (c["indicator"], c["output"], c["operator"],
                       c["operand"]["value"])
                if key not in used:
                    used.add(key)
                    entry[side].append(c)
                    break
    def sample_exits() -> list[dict[str, Any]]:
        """Indicator exits for one side; empty means SL/TP/opposite close it."""
        n_exit = rng.randint(0, max(0, cfg.max_exit_indicators))
        out: list[dict[str, Any]] = []
        used: set[tuple] = set()
        for _ in range(n_exit):
            for _try in range(12):
                ind_id = rng.choice(pool)
                c = _condition(rng, ind_id, cfg.indicators)
                key = (c["indicator"], c["output"], c["operator"],
                       c["operand"]["value"])
                if key not in used:
                    used.add(key)
                    out.append(c)
                    break
        return out

    exits_long = sample_exits() if "long" in sides else []
    exits_short = sample_exits() if "short" in sides else []

    opposite = cfg.opposite_signal
    if opposite == "ignore_or_reverse":
        opposite = "reverse" if rng.random() < 0.5 else "ignore"

    sl = _resolve_policy(rng, cfg.stop_loss, "stop_loss")
    tp = _resolve_policy(rng, cfg.take_profit, "take_profit")
    orders = _resolve_orders(rng, cfg)
    trailing = _resolve_trailing(rng, cfg)

    if (sl["mode"] == "none" and tp["mode"] == "none" and trailing["mode"] == "none"
            and not exits_long and not exits_short and opposite == "ignore"):
        # guarantee an exit path
        sl = {"mode": "stop_loss", "type": "atr",
              "atr_period": 14, "atr_mult": 3.0}

    spec = {
        "schema": 1,
        "symbol": sym,
        "timeframe": cfg.timeframe,
        "direction": direction,
        "entry": entry,
        "execution": orders,
        "exit": {
            "conditions_long": exits_long,
            "conditions_short": exits_short,
            "opposite_signal": opposite,
            "stop_loss": sl,
            "take_profit": tp,
            "trailing": trailing,
            "max_bars_in_trade": rng.choice([60, 120, 240, 480]),
            "cooldown_bars": rng.choice([0, 24, 96, 240, 480]),
            "close_at_session_end": cfg.session.close_at_end,
        },
        "session": cfg.session.model_dump(),
        "risk": cfg.risk.model_dump(),
        "meta": {"seed_source": "run", "generator": "1.0.0",
                "precision": cfg.precision if hasattr(cfg, "precision") else "m1_ohlc"},
    }
    return spec


def spec_hash(spec: dict[str, Any]) -> str:
    blob = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(blob.encode()).hexdigest()[:20]


OP_LABEL = {"gt": ">", "lt": "<", "ge": ">=", "le": "<=",
            "gte": ">=", "lte": "<=",
            "cross_above": "crosses above",
            "cross_below": "crosses below", "is_true": "is true"}


def condition_text(c: dict[str, Any]) -> str:
    ind = INDICATORS[c["indicator"]]
    out = next(o for o in ind.outputs if o.key == c["output"])
    ps = ", ".join(str(c["params"][p.name]) for p in ind.params)
    name = f"{ind.label}({ps})" if ps else ind.label
    if len(ind.outputs) > 1:
        name += f".{out.label}"
    if c["operator"] == "is_true":
        return f"{name} is true"
    operand = c["operand"]
    if operand["kind"] == "price":
        rhs = "close"
    elif operand["kind"] == "level":
        rhs = str(operand["value"])
    else:
        rhs = ""
    return f"{name} {OP_LABEL[c['operator']]} {rhs}".strip()


def exit_conditions(ex: dict[str, Any], side: str) -> list[dict[str, Any]]:
    """Indicator exit rules that apply to one side of the trade.

    ``exit.conditions_long`` / ``exit.conditions_short`` are the precise form.
    ``exit.conditions`` is the older list shared by both sides and stays the
    fallback for a side that has no list of its own, so stored specs keep
exactly the behaviour they were built with.  An empty per-side list means
    "no indicator exit on this side", which is why the presence of the key --
    not its length -- decides.
    """
    key = f"conditions_{side}"
    if key in ex:
        return list(ex.get(key) or [])
    return list(ex.get("conditions") or [])


def all_exit_conditions(ex: dict[str, Any]) -> list[dict[str, Any]]:
    """Every exit condition the spec can fire, shared list included."""
    out = list(ex.get("conditions") or [])
    for side in ("long", "short"):
        for c in exit_conditions(ex, side):
            if c not in out:
                out.append(c)
    return out


def describe(spec: dict[str, Any]) -> dict[str, Any]:
    e = spec["exit"]
    sl, tp, tr = e["stop_loss"], e["take_profit"], e["trailing"]
    def pol(p, label):
        if p.get("mode") in (None, "none"):
            return f"{label}: none"
        if p["type"] == "fixed":
            return f"{label}: {p['pips']} pips"
        return f"{label}: {p['atr_mult']} x ATR({p['atr_period']})"
    execution = spec.get("execution") or {}
    order_parts = []
    for o in execution.get("orders", []) or [{"type": "market"}]:
        typ = o.get("type", "market")
        if typ == "market":
            order_parts.append("Market")
            continue
        if o.get("distance_type") == "fixed":
            dist = f"{o.get('pips', 0)} pips"
        else:
            dist = f"{o.get('atr_mult', 0)} x ATR({o.get('atr_period', 14)})"
        order_parts.append(f"{typ.capitalize()} {dist}")
    orders = ", ".join(order_parts) if order_parts else "Market"
    if len(order_parts) > 1:
        orders += " (OCO)"
    if int(execution.get("expiry_bars", 0) or 0) > 0:
        orders += f", expiry {int(execution['expiry_bars'])} bars"
    return {
        "long": [condition_text(c) for c in spec["entry"].get("long", [])],
        "short": [condition_text(c) for c in spec["entry"].get("short", [])],
        "exits": [condition_text(c) for c in (e.get("conditions") or [])],
        "exits_long": [condition_text(c) for c in exit_conditions(e, "long")],
        "exits_short": [condition_text(c) for c in exit_conditions(e, "short")],
        "orders": orders,
        "stop_loss": pol(sl, "SL"),
        "take_profit": pol(tp, "TP"),
        "trailing": "Trailing: none" if tr.get("mode") == "none"
                    else f"Trailing: {tr['atr_mult']} x ATR({tr['atr_period']})",
        "opposite_signal": e["opposite_signal"],
        "max_bars": e["max_bars_in_trade"],
    }
