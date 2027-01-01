from __future__ import annotations

import hashlib
import json
import random
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from . import blocks, conditions
from .indicators import INDICATORS, catalogue, default_indicator_config
# Every catalogue indicator is a StrategyQuant port that the exported EA
# attaches with iCustom, so the catalogue is the list of validated ids.
_VALIDATED = set(INDICATORS)

OPERATORS = ["gt", "lt", "ge", "le", "cross_above", "cross_below"]


class ParamRange(BaseModel):
    min: float
    max: float
    step: float = 1
    # SQX parameter generation: "random" samples the [min, max] grid,
    # "fixed" always returns ``value``.  Configs without a mode keep sampling.
    mode: Literal["random", "fixed"] = "random"
    value: float | None = None


class IndicatorSetting(BaseModel):
    enabled: bool = True
    # Relative chance of the block being drawn for a condition; 0 = never.
    weight: float = Field(1.0, ge=0.0)
    params: dict[str, ParamRange] = Field(default_factory=dict)


class RuleComplexity(BaseModel):
    """Inclusive bounds on how many conditions one side of a strategy uses."""

    min: int = Field(1, ge=0, le=8)
    max: int = Field(3, ge=0, le=8)

    @model_validator(mode="after")
    def _ordered(self) -> "RuleComplexity":
        if self.max < self.min:
            raise ValueError("rule complexity max must be >= min")
        return self


class Rules(BaseModel):
    """Rule complexity per side, plus the per-condition lookback.

    ``entry``/``exit`` are the defaults; the ``*_long``/``*_short`` fields
    override one side, so a long can need three blocks while a short needs
    one.  ``max_shift`` is the largest lag, in signal bars, that a sampled
    condition may read at; 0 samples unshifted conditions only.
    """

    entry: RuleComplexity = Field(
        default_factory=lambda: RuleComplexity(min=1, max=3))
    exit: RuleComplexity = Field(
        default_factory=lambda: RuleComplexity(min=0, max=1))
    entry_long: RuleComplexity | None = None
    entry_short: RuleComplexity | None = None
    exit_long: RuleComplexity | None = None
    exit_short: RuleComplexity | None = None
    max_shift: int = Field(1, ge=0, le=8)

    @model_validator(mode="after")
    def _entries_need_a_rule(self) -> "Rules":
        for name, rc in (("entry", self.entry),
                         ("entry_long", self.entry_long),
                         ("entry_short", self.entry_short)):
            if rc is not None and rc.min < 1:
                raise ValueError(
                    f"{name} complexity must allow at least one condition")
        return self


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
    sizing: Literal["fixed_lot", "risk_percent", "lot_per_10k", "fixed_risk"] = "fixed_lot"
    fixed_lot: float = 0.10
    risk_percent: float = 1.0
    lot_per_10k: float = 0.10
    fixed_risk_money: float = 100.0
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
    min_trades: int = 18
    min_sharpe: float = 0.25
    max_stagnation_days: int = 365
    min_return_dd: float = 0.5
    max_drawdown_pct: float = 100.0
    min_profit_factor: float = 0.0
    min_win_rate: float = 0.0


class RobustnessGate(BaseModel):
    """Walk-forward and stress checks that run before a strategy is stored.

    These are a light version of the full stress pipeline: parameter
    neighbours, doubled costs, shuffled trades, a rolling walk-forward and
    overfitting statistics (deflated Sharpe and CSCV PBO).  A candidate that
    fails any enabled check never enters the accepted bank.
    """

    enabled: bool = True
    walk_forward: bool = True
    wf_is_days: int = Field(126, ge=30, le=2000)
    wf_oos_days: int = Field(42, ge=10, le=1000)
    wf_candidates: int = Field(3, ge=1, le=20)
    wf_jitter_pct: float = Field(10.0, ge=0.0, le=50.0)
    min_wf_efficiency: float = Field(0.25, ge=-5.0, le=5.0)
    min_wf_profitable_pct: float = Field(50.0, ge=0.0, le=100.0)
    stress: bool = True
    parameter_rounds: int = Field(6, ge=1, le=50)
    parameter_perturb_pct: float = Field(10.0, ge=0.0, le=50.0)
    max_parameter_sharpe_drop_pct: float = Field(40.0, ge=0.0, le=100.0)
    min_parameter_profitable_pct: float = Field(60.0, ge=0.0, le=100.0)
    cost_multiplier: float = Field(2.0, ge=1.0, le=10.0)
    max_cost_sharpe_drop_pct: float = Field(50.0, ge=0.0, le=100.0)
    shuffle_rounds: int = Field(200, ge=10, le=5000)
    max_shuffle_p95_dd_multiple: float = Field(2.0, ge=1.0, le=10.0)
    overfitting: bool = True
    min_deflated_sharpe: float = Field(0.5, ge=0.0, le=1.0)
    max_pbo: float = Field(0.5, ge=0.0, le=1.0)
    # White's Reality Check p-value over the parameter-neighbour family.
    max_reality_check_p: float = Field(0.10, ge=0.0, le=1.0)
    rc_bootstrap: int = Field(100, ge=50, le=5000)
    # Rolling family check during generation over recent candidates.
    rolling_window: int = Field(40, ge=5, le=500)
    rolling_min_candidates: int = Field(20, ge=3, le=500)


class Acceptance(BaseModel):
    """Which segment gates a strategy, and how its decay is bounded.

    ``is_gates`` applies to the in-sample region and ``oos_gates`` applies to
    the out-of-sample region.  A strategy is accepted only when both segments
    clear their gates.
    """

    is_gates: Gates = Field(default_factory=lambda: Gates(
        min_trades=18, min_sharpe=0.25, max_stagnation_days=1500, min_return_dd=0.2))
    oos_gates: Gates = Field(default_factory=lambda: Gates(
        min_trades=10, min_sharpe=0.05, max_stagnation_days=1700, min_return_dd=0.1))
    # Decay gates: OOS metric / IS metric.  0 disables the check.
    min_oos_is_net_return: float = 0.0
    min_oos_is_sharpe: float = 0.0
    min_oos_is_return_dd: float = 0.0
    min_oos_is_profit_factor: float = 0.0
    # Split the OOS curve into two equal time windows. Both must keep at least
    # ``min_oos_half_return`` percent return, so one lucky half is not enough.
    two_oos_windows: bool = True
    min_oos_half_return: float = 0.0
    # Promotion score penalty per condition above the first.  Selection (the
    # gates above) is unchanged on purpose: complexity biases the ranking of
    # what gets promoted, it must not reject a strategy for being simple.
    complexity_penalty: float = Field(0.02, ge=0.0, le=1.0)
    # Robustness checks run before the candidate is stored in a bank.
    robustness: RobustnessGate = Field(default_factory=lambda: RobustnessGate())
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

    Both the in-sample and the out-of-sample gates are enforced before a
    candidate is accepted.
    """

    purge_days: int = Field(2, ge=0, le=30)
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
    rules: Rules = Field(default_factory=Rules)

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


    @model_validator(mode="before")
    @classmethod
    def _legacy_complexity(cls, data: Any) -> Any:
        """Load a generation config written before ``rules`` existed."""
        if not isinstance(data, dict) or not (
                "max_entry_indicators" in data or "max_exit_indicators" in data):
            return data
        out = dict(data)
        rules = dict(out.get("rules") or {})
        entry = out.pop("max_entry_indicators", None)
        exits = out.pop("max_exit_indicators", None)
        if entry is not None:
            rules.setdefault("entry", {"min": 1, "max": max(1, int(entry))})
        if exits is not None:
            rules.setdefault("exit", {"min": 0, "max": max(0, int(exits))})
        out["rules"] = rules
        return out


def default_config(symbols: list[str] | None = None) -> GenerateConfig:
    return GenerateConfig(
        symbols=symbols or [],
        indicators={k: IndicatorSetting(**v) for k, v in default_indicator_config().items()},
    )


# ------------------------------------------------------------------ helpers
# A4: at most this many steps across any single numeric parameter.
GRID_MAX_VALUES = 6
# Chance that a numeric condition is written in schema v2 (block vs block).
# Without a producer of v2 rules the capability would only be reachable by
# hand, so the sampler exercises it; boolean outputs keep their level operand.
REF_CONDITION_CHANCE = 0.2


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
        if r is not None and r.mode == "fixed" and r.value is not None:
            # SQX "fixed" generation: this block always gets this value.
            fixed = min(max(float(r.value), p.min), p.max)
            out[p.name] = int(round(fixed)) if p.integer else round(fixed, 6)
            continue
        out[p.name] = _grid(rng, lo, hi, step, p.integer)
    return out


def _condition(rng: random.Random, ind_id: str,
               settings: dict[str, IndicatorSetting],
               max_shift: int = 0) -> dict[str, Any]:
    ind = INDICATORS[ind_id]
    out = rng.choice(ind.outputs)
    params = sample_params(rng, ind_id, settings)
    if out.kind == "bool":
        operator = "is_true"
        operand = {"kind": "none", "value": None}
    elif out.kind == "price":
        operator = rng.choice(OPERATORS)
        # A price output is compared with a price series; close first, because
        # that is what every stored v1 spec carries.
        series = "close" if rng.random() < 0.7 else rng.choice(blocks.SAMPLED_SERIES)
        operand = ({"kind": "price", "value": None} if series == "close"
                   else {"kind": "series", "series": series, "value": None})
    else:
        operator = rng.choice(OPERATORS)
        level = rng.choice(out.levels) if out.levels else 0
        operand = {"kind": "level", "value": level}
    # Lag the block's read by 0..max_shift bars; unshifted stays the common
    # case, since reading a bar late is a deliberate block variant.
    shift = 0
    if max_shift > 0 and rng.random() < 0.35:
        shift = rng.randint(1, int(max_shift))
    return {
        "indicator": ind_id,
        "output": out.key,
        "operator": operator,
        "params": params,
        "operand": operand,
        "shift": shift,
    }


def _ref_condition(rng: random.Random, lhs: dict[str, Any], pool: list[str],
                   settings: dict[str, IndicatorSetting]) -> dict[str, Any] | None:
    """A schema-v2 rule comparing one block output with another.

    This is what v1 could not express: an MA crossing another MA, RSI against
    a volatility measure, and so on.  A bool output has no right-hand side, so
    it keeps its level operand and no v2 rule is produced.
    """
    ind = INDICATORS[lhs["indicator"]]
    out = next(o for o in ind.outputs if o.key == lhs["output"])
    if out.kind == "bool" or lhs["operator"] == "is_true":
        return None
    others = [i for i in pool if i != lhs["indicator"]]
    if not others:
        return None
    other = _weighted_indicator(rng, others, settings)
    outs = [o for o in INDICATORS[other].outputs if o.kind != "bool"]
    if not outs:
        return None
    other_out = rng.choice(outs)
    return {
        "schema": 2,
        "lhs": {"block": lhs["indicator"], "output": lhs["output"],
                "params": lhs["params"], "shift": int(lhs.get("shift", 0) or 0)},
        "op": lhs["operator"],
        "rhs": {"kind": "ref", "block": other, "output": other_out.key,
                "params": sample_params(rng, other, settings), "shift": 0},
    }


def _rule_count(rng: random.Random, rc: RuleComplexity) -> int:
    """Inclusive draw from one side's complexity bounds.

    ``randint`` includes both ends, so a 1..1 range really yields one
    condition; the old ``randint(max(1, hi - 1), hi)`` never could.
    """
    return rng.randint(int(rc.min), int(rc.max))


def _weighted_indicator(rng: random.Random, pool: list[str],
                        settings: dict[str, IndicatorSetting]) -> str:
    """Draw a block by weight; weight 0 means "never" (an unused block)."""
    weights = [max(0.0, settings[i].weight) if i in settings else 1.0
               for i in pool]
    if sum(weights) <= 0:
        return rng.choice(pool)
    return rng.choices(pool, weights=weights, k=1)[0]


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
                    symbol: str | None = None,
                    costs: dict[str, Any] | None = None) -> dict[str, Any]:
    pool = _enabled_rule_indicators(cfg)
    rules = cfg.rules
    sym = symbol or rng.choice(cfg.symbols)
    direction = cfg.direction
    entry: dict[str, Any] = {"long": [], "short": []}
    sides = ["long", "short"] if direction == "both" else [direction]
    for side in sides:
        rc = (rules.entry_long if side == "long" else rules.entry_short) or rules.entry
        n = _rule_count(rng, rc)
        used: set[tuple] = set()
        for _ in range(n):
            for _try in range(12):
                ind_id = _weighted_indicator(rng, pool, cfg.indicators)
                c = _condition(rng, ind_id, cfg.indicators, rules.max_shift)
                if rng.random() < REF_CONDITION_CHANCE:
                    c = _ref_condition(rng, c, pool, cfg.indicators) or c
                key = conditions.normalize(c).key()
                if key not in used:
                    used.add(key)
                    entry[side].append(c)
                    break
    def sample_exits(side: str) -> list[dict[str, Any]]:
        """Indicator exits for one side; empty means SL/TP/opposite close it."""
        rc = (rules.exit_long if side == "long" else rules.exit_short) or rules.exit
        n_exit = _rule_count(rng, rc)
        out: list[dict[str, Any]] = []
        used: set[tuple] = set()
        for _ in range(n_exit):
            for _try in range(12):
                ind_id = _weighted_indicator(rng, pool, cfg.indicators)
                c = _condition(rng, ind_id, cfg.indicators, rules.max_shift)
                if rng.random() < REF_CONDITION_CHANCE:
                    c = _ref_condition(rng, c, pool, cfg.indicators) or c
                key = conditions.normalize(c).key()
                if key not in used:
                    used.add(key)
                    out.append(c)
                    break
        return out

    exits_long = sample_exits("long") if "long" in sides else []
    exits_short = sample_exits("short") if "short" in sides else []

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

    # Costs come from the instrument values saved on the Data page.  A run
    # passes them in so the sampler never reads the store per attempt; other
    # callers fall back to one lookup for this symbol.
    risk = cfg.risk.model_dump()
    if costs is None:
        try:
            from .store import store
            costs = store.instrument(sym)
        except Exception:  # noqa: BLE001 - no stored instrument, keep config costs
            costs = None
    if costs:
        for key in ("spread_pips", "slippage_pips", "commission_per_lot"):
            if costs.get(key) is not None:
                risk[key] = float(costs.get(key) or 0.0)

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
        "risk": risk,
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


def _ref_text(ref: conditions.Ref) -> str:
    ind = INDICATORS[ref.block]
    out = next(o for o in ind.outputs if o.key == ref.output)
    ps = ", ".join(str(ref.params.get(p.name, p.default)) for p in ind.params)
    name = f"{ind.label}({ps})" if ps else ind.label
    if len(ind.outputs) > 1:
        name += f".{out.label}"
    if ref.shift:
        name += f" [shift {ref.shift}]"
    return name


def condition_text(c: dict[str, Any]) -> str:
    cond = conditions.normalize(c)
    if cond.time_block:
        text = f"{blocks.BLOCKS[cond.time_block].display} {cond.time_value}"
        return f"{text} [shift {cond.shift}]" if cond.shift else text
    name = _ref_text(cond.lhs)
    if cond.op == "is_true":
        return f"{name} is true"
    if cond.kind == "level":
        rhs = str(cond.level)
    elif cond.kind == "series":
        rhs = blocks.PRICE_SERIES[cond.series or "close"].display.lower()
    elif cond.kind == "ref":
        rhs = _ref_text(cond.rhs)
    else:
        rhs = ""
    return f"{name} {OP_LABEL[cond.op]} {rhs}".strip()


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
