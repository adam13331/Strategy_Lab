"""Condition grammar: schema v1, schema v2 and time blocks in one shape.

Stored specs use schema v1::

    {"indicator": "SqRSI", "output": "rsi", "operator": "gt",
     "params": {"period": 14}, "operand": {"kind": "level", "value": 70},
     "shift": 0}

Schema v2 makes both sides blocks, which is what lets an indicator be compared
to another indicator (``CrossesAbove`` of two moving averages was inexpressible
in v1)::

    {"schema": 2,
     "lhs": {"block": "SqSMA", "output": "value", "params": {...}, "shift": 0},
     "op": "cross_above",
     "rhs": {"kind": "ref", "block": "SqEMA", "output": "value",
             "params": {...}, "shift": 0}}

A time block is a bool mask with no operand::

    {"lhs": {"block": "BarHourIs", "value": 9}, "op": "is_true",
     "rhs": {"kind": "none"}}

Every consumer (engine, EA exporter, dedupe, describe) normalises through
:func:`normalize`, so no layer has to know which schema a spec was written in
and stored specs keep loading unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import blocks

OPERATOR_KEYS = frozenset(blocks.COMPARISON_KEYS)


def _params_key(params: dict[str, Any] | None) -> tuple:
    return tuple(sorted(
        (str(k), float(v) if isinstance(v, (int, float)) and not isinstance(v, bool)
         else str(v))
        for k, v in (params or {}).items()))


def _op(value: Any) -> str:
    op = str(value or "gt")
    if op not in OPERATOR_KEYS:
        raise ValueError(f"Unknown operator: {op!r}")
    return op


@dataclass(frozen=True)
class Ref:
    """One block output read at ``shift`` bars back."""

    block: str
    output: str
    params: dict[str, Any] = field(default_factory=dict)
    shift: int = 0

    def key(self) -> tuple:
        return (self.block, self.output, _params_key(self.params), int(self.shift))

    def as_dict(self) -> dict[str, Any]:
        return {"block": self.block, "output": self.output,
                "params": dict(self.params), "shift": int(self.shift)}


@dataclass(frozen=True)
class Condition:
    """A normalised rule: ``lhs op rhs``, or a bare time block mask."""

    lhs: Ref | None
    op: str
    kind: str = "none"          # none | level | series | ref
    rhs: Ref | None = None
    series: str | None = None
    level: float | None = None
    time_block: str | None = None
    time_value: int | None = None
    shift: int = 0              # only used by time blocks

    def key(self) -> tuple:
        if self.time_block:
            return ("time", self.time_block, self.time_value, int(self.shift))
        rhs: tuple
        if self.kind == "ref":
            rhs = ("ref", self.rhs.key())
        elif self.kind == "series":
            rhs = ("series", self.series)
        elif self.kind == "level":
            rhs = ("level", self.level)
        else:
            rhs = ("none",)
        return ((self.lhs.key() if self.lhs else None), self.op, self.kind, rhs)

    def refs(self) -> list[Ref]:
        return [r for r in (self.lhs, self.rhs) if r is not None]


def _ref(spec: dict[str, Any], shift: int = 0) -> Ref:
    block_key = spec.get("block") or spec.get("indicator")
    block = blocks.BLOCKS.get(block_key or "")
    if block is None or block.category != "indicator":
        raise ValueError(f"Unknown indicator block: {block_key!r}")
    output = str(spec.get("output") or (block.outputs[0].key if block.outputs else ""))
    if output not in {o.key for o in block.outputs}:
        raise ValueError(f"Block {block_key!r} has no output {output!r}")
    ref_shift = spec.get("shift")
    return Ref(block.key, output, dict(spec.get("params") or {}),
               int(ref_shift if ref_shift is not None else shift))


def _time(spec: dict[str, Any], shift: int = 0) -> Condition:
    key = spec.get("block") or spec.get("time_block")
    if not blocks.is_time(key):
        raise ValueError(f"Unknown time block: {key!r}")
    raw = spec.get("value", spec.get("hour", 0))
    try:
        value = int(round(float(raw)))
    except (TypeError, ValueError):
        raise ValueError(f"Time block {key!r} needs a numeric value") from None
    lo, hi = blocks.TIME_DOMAINS[key]
    if not lo <= value <= hi:
        raise ValueError(
            f"Time block {key!r} value {value} outside {lo}..{hi}")
    return Condition(None, "is_true", time_block=key, time_value=value,
                     shift=int(shift or 0))


def normalize(c: dict[str, Any]) -> Condition:
    """Read a v1, v2 or time-block condition into one shape.

    Raises ``ValueError`` for an unknown block, output, operator or series,
    which is what turns ``validate_config`` into a real schema check.
    """
    if not isinstance(c, dict):
        raise ValueError(f"Condition must be an object, got {type(c).__name__}")

    if c.get("lhs") is not None:
        lhs_spec = c["lhs"] or {}
        shift = int(c.get("shift", 0) or 0)
        if blocks.is_time(lhs_spec.get("block")):
            rhs = c.get("rhs") or {}
            if str(rhs.get("kind") or "none") != "none":
                raise ValueError("a time block cannot be compared to an operand")
            return _time(lhs_spec, shift)
        op = _op(c.get("op") or c.get("operator"))
        lhs = _ref(lhs_spec, shift)
        rhs = c.get("rhs") or {"kind": "none"}
        kind = str(rhs.get("kind") or "none")
        if kind in ("ref", "indicator", "block"):
            return Condition(lhs, op, "ref", rhs=_ref(rhs))
        if kind in ("series", "price"):
            series = str(rhs.get("series") or "close")
            if not blocks.is_series(series):
                raise ValueError(f"Unknown price series: {series!r}")
            return Condition(lhs, op, "series", series=series)
        if kind == "level":
            return Condition(lhs, op, "level",
                             level=float(rhs.get("value") or 0.0))
        return Condition(lhs, op, "none")

    if c.get("time_block") or str(c.get("kind")) == "time":
        return _time(c, c.get("shift", 0))

    if "indicator" not in c:
        raise ValueError(f"Unrecognised condition: {c!r}")
    op = _op(c.get("operator"))
    shift = int(c.get("shift", 0) or 0)
    lhs = _ref(c, shift)
    operand = c.get("operand") or {}
    kind = str(operand.get("kind") or "none")
    if kind == "level":
        return Condition(lhs, op, "level", level=float(operand.get("value") or 0.0))
    if kind in ("price", "series"):
        series = str(operand.get("series") or "close")
        if not blocks.is_series(series):
            raise ValueError(f"Unknown price series: {series!r}")
        return Condition(lhs, op, "series", series=series)
    return Condition(lhs, op, "none")


def condition_refs(c: dict[str, Any]) -> list[Ref]:
    """Every indicator ref a condition reads (lhs, and rhs when it is a ref)."""
    return normalize(c).refs()


def param_refs(c: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """``(indicator id, params)`` for each ref, operating on the raw dict.

    Sanitising works on the caller's copy, so returning the *same* params dict
    (rather than a copy made by :class:`Ref`) is what lets a clamp stick.
    """
    out: list[tuple[str, dict[str, Any]]] = []
    if "lhs" in c:
        for key in ("lhs", "rhs"):
            spec = c.get(key) or {}
            if str(spec.get("kind") or "") not in ("", "ref", "indicator", "block"):
                continue
            block_key = spec.get("block")
            if block_key in blocks.BLOCKS and isinstance(spec.get("params"), dict):
                out.append((block_key, spec["params"]))
        return out
    block_key = c.get("indicator")
    if block_key in blocks.BLOCKS and isinstance(c.get("params"), dict):
        out.append((block_key, c["params"]))
    return out
