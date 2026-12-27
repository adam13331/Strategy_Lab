"""The building-block registry: SQX's ``Blocks`` vocabulary in one place.

StrategyQuant composes a strategy from blocks -- an indicator block, a
comparison block, and an operand block (a level, another indicator's output, or
a price series).  This project had that vocabulary scattered across
``strategy`` (operator list), ``indicators`` (the 47 ports) and ``engine``
(hard-coded ``close``); this module is the list every layer now reads.

Only blocks the engine can actually evaluate are registered here.  Order and
exit blocks (``EnterAtLimit``, ``StopLoss`` ...) are still plain fields on the
generation config and belong to the rule-architecture phase, so registering
them would advertise a capability that does not exist yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from .indicators import INDICATORS, Output, Param

Category = Literal["indicator", "comparison", "price", "time"]

# Kinds used by the registry and by ``conditions.normalize``:
#   indicator  -- computed by ``indicators.compute`` and attached via iCustom
#   operator   -- a comparison block (gt, cross_above, ...)
#   price      -- a series read straight off the bars or a coarser bar
#   time       -- a bool mask built from the bar's timestamp
BLOCK_KINDS = ("indicator", "operator", "price", "time")


@dataclass(frozen=True)
class Block:
    key: str
    category: Category
    kind: str
    display: str
    params: tuple[Param, ...] = ()
    outputs: tuple[Output, ...] = ()
    opposite: str | None = None
    weight: float = 1.0
    # MQL5 expression per bar offset, e.g. "iClose(SYM(), InpTimeframe, {shift})".
    # ``{shift}`` is 1 for the last closed bar, 2 for the one before it.
    mql5: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "category": self.category, "kind": self.kind,
            "display": self.display, "opposite": self.opposite,
            "weight": self.weight,
            "params": [p.as_dict() for p in self.params],
            "outputs": [o.as_dict() for o in self.outputs],
        }


BLOCKS: dict[str, Block] = {}


def _register(block: Block) -> Block:
    BLOCKS[block.key] = block
    return block


# --------------------------------------------------------------- comparisons
# Mirrors SQX's @OppositeBlock: the operator a rule flips to when it is mirrored
# for the other side of the market.
_COMPARISONS = (
    ("gt", "Is greater than", "lt"),
    ("lt", "Is less than", "gt"),
    ("ge", "Is greater or equal", "le"),
    ("le", "Is less or equal", "ge"),
    ("cross_above", "Crosses above", "cross_below"),
    ("cross_below", "Crosses below", "cross_above"),
    ("is_true", "Is true", None),
)
COMPARISON_KEYS = tuple(k for k, _d, _o in _COMPARISONS)
for _key, _display, _opposite in _COMPARISONS:
    _register(Block(_key, "comparison", "operator", _display,
                    opposite=_opposite))

# --------------------------------------------------------------- price series
# ``Bid``/``Ask`` and ``Spread`` are deliberately absent: there is no tick
# source in the bar data and the spread is a config constant, so a block for
# them would silently read a value the backtest never used.
_PRICE_BLOCKS = (
    ("close", "Close", "iClose(SYM(), InpTimeframe, {shift})"),
    ("open", "Open", "iOpen(SYM(), InpTimeframe, {shift})"),
    ("high", "High", "iHigh(SYM(), InpTimeframe, {shift})"),
    ("low", "Low", "iLow(SYM(), InpTimeframe, {shift})"),
    ("hl2", "Median (HL/2)",
     "((iHigh(SYM(), InpTimeframe, {shift}) + iLow(SYM(), InpTimeframe, {shift})) / 2.0)"),
    ("volume", "Volume (tick)", "(double)iVolume(SYM(), InpTimeframe, {shift})"),
    ("daily_high", "Daily high", "iHigh(SYM(), PERIOD_D1, {shift})"),
    ("daily_low", "Daily low", "iLow(SYM(), PERIOD_D1, {shift})"),
    ("weekly_high", "Weekly high", "iHigh(SYM(), PERIOD_W1, {shift})"),
    ("weekly_low", "Weekly low", "iLow(SYM(), PERIOD_W1, {shift})"),
)
PRICE_SERIES: dict[str, Block] = {}
for _key, _display, _mql5 in _PRICE_BLOCKS:
    PRICE_SERIES[_key] = _register(
        Block(_key, "price", "price", _display, mql5=_mql5))

# The series a sampler may use as an operand.  Volume is registered (an EA can
# read it) but not sampled against a price output: the two are not on the same
# scale and would only ever produce a constant-condition rule.
SAMPLED_SERIES = ("open", "high", "low", "hl2",
                  "daily_high", "daily_low", "weekly_high", "weekly_low")

# --------------------------------------------------------------- time blocks
# Value domains: hour 0..23, weekday 0=Monday (the Session.days convention),
# month 1..12.  MT5's MqlDateTime.day_of_week is Sunday-based, so the exporter
# converts rather than shifting the spec.
_TIME_BLOCKS = (
    ("BarHourIs", "Hour is", 0, 23),
    ("BarDayOfWeekIs", "Day of week is", 0, 6),
    ("BarMonthIs", "Month is", 1, 12),
)
TIME_DOMAINS = {key: (lo, hi) for key, _display, lo, hi in _TIME_BLOCKS}
for _key, _display, _lo, _hi in _TIME_BLOCKS:
    _register(Block(_key, "time", "time", _display))

# --------------------------------------------------------------- indicators
for _ind in INDICATORS.values():
    _register(Block(
        _ind.id, "indicator", "indicator", _ind.label,
        params=tuple(_ind.params), outputs=tuple(_ind.outputs)))


# ------------------------------------------------------------------- lookups
def block(key: str) -> Block | None:
    return BLOCKS.get(key)


def blocks(category: Category | None = None) -> list[Block]:
    return [b for b in BLOCKS.values()
            if category is None or b.category == category]


def indicator_blocks() -> list[Block]:
    return blocks("indicator")


def price_blocks() -> list[Block]:
    return blocks("price")


def is_time(key: str | None) -> bool:
    b = BLOCKS.get(key or "")
    return b is not None and b.category == "time"


def is_series(name: str | None) -> bool:
    return name in PRICE_SERIES


def as_dicts() -> list[dict[str, Any]]:
    """The whole catalogue, for an API/UI block picker."""
    return [b.as_dict() for b in BLOCKS.values()]
