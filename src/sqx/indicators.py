"""Indicator catalogue.

The catalogue is the StrategyQuant MT5 custom indicator set plus selected
MetaTrader 5 built-in indicators that SQX does not provide (MACD, RSI, Bollinger
Bands, MFI, OBV, Awesome Oscillator, Ultimate Oscillator, DeMarker, TRIX,
Alligator and Donchian Channel).

Every implementation lives in :mod:`sqx.mt5_indicators` (MQL5 input order, MQL5
buffers) and runs on the compiled kernels in :mod:`sqx.sqx_kernels`, so the
indicator id is also the file name an exported EA passes to ``iCustom``.  Each
id has a matching source file in ``data/sq_source`` that is shipped in the
downloadable indicator pack.

Two files in that folder are **not** here because they are not functions of the
price series: ``SqCOT`` and ``CommercialsIndex`` read a COT CSV through
``SqCOTReader.mqh`` (``MQL5/Files/SqCOT``), data this engine has no source for.
Enabling them would produce a flat indicator, so they are deliberately absent.

The project's own hand-written library (sma/ema/rsi/macd/...) was removed when
the catalogue was narrowed to the SQX set; ``SqHullMovingAverage``,
``SqKAMA``, ``SqLinReg`` and friends cover the same ground from the .mq5
sources.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd


@dataclass
class Param:
    name: str
    label: str
    default: float
    min: float
    max: float
    step: float = 1
    integer: bool = True
    choices: list[str] | None = None
    text: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "label": self.label, "default": self.default,
            "min": self.min, "max": self.max, "step": self.step,
            "integer": self.integer, "choices": self.choices or [],
            "text": self.text,
        }


@dataclass
class Output:
    key: str
    label: str
    kind: str  # level | price | bool
    levels: list[float] = field(default_factory=list)
    # MT5 buffer index when it differs from the position in ``outputs``
    # (e.g. an indicator whose data buffers are 0,1,2,4).
    buffer: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "kind": self.kind,
                "levels": self.levels, "buffer": self.buffer}


@dataclass
class Indicator:
    id: str
    label: str
    category: str
    description: str
    params: list[Param]
    outputs: list[Output]
    warmup: int = 50
    needs_volume: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "label": self.label, "category": self.category,
            "description": self.description,
            "params": [p.as_dict() for p in self.params],
            "outputs": [o.as_dict() for o in self.outputs],
            "warmup": self.warmup, "needs_volume": self.needs_volume,
        }


def P(name, label, default, lo, hi, step=1, integer=True,
      choices=None, text=False) -> Param:
    return Param(name, label, default, lo, hi, step, integer, choices, text)


def O(key, label, kind, levels=None, buffer=None) -> Output:
    return Output(key, label, kind, levels or [], buffer)


INDICATORS: dict[str, Indicator] = {}
COMPUTE: dict[str, Callable[..., dict[str, np.ndarray]]] = {}


def add(indicator: Indicator, fn: Callable[..., dict[str, np.ndarray]]) -> None:
    INDICATORS[indicator.id] = indicator
    COMPUTE[indicator.id] = fn


# The SQX ports register themselves, in .mq5 file order.
from .mt5_indicators import register as _register_mt5  # noqa: E402

_register_mt5(add, Indicator, P, O)


def default_indicator_config() -> dict[str, Any]:
    """All indicators enabled with their catalogue min/max as the sample range."""
    out: dict[str, Any] = {}
    for ind in INDICATORS.values():
        out[ind.id] = {
            "enabled": True,
            "params": {
                p.name: {"min": p.min, "max": p.max, "step": p.step}
                for p in ind.params if not p.choices and not p.text
            },
        }
    return out


def catalogue() -> list[dict[str, Any]]:
    return [ind.as_dict() for ind in INDICATORS.values()]


# A2: the per-indicator ceiling is enforced by
# tests/test_indicators.py::test_indicator_cost_ceiling. This is the same
# budget as a run-start probe, so a regression is visible in the log of a run
# rather than only in CI.
COST_CEILING_MS = 250.0
COST_WARN_MS = 50.0


def probe_costs(df: pd.DataFrame, ids: list[str] | None = None,
                bars: int = 2000, repeats: int = 1) -> dict[str, float]:
    """Time each indicator once on a slice of the run frame, in milliseconds.

    The first call is a warm-up: numba compiles a kernel on first use, and that
    compile time is not the indicator's cost.
    """
    import time

    frame = df.iloc[:bars] if len(df) > bars else df
    out: dict[str, float] = {}
    for ind_id in (ids if ids is not None else list(INDICATORS)):
        ind = INDICATORS.get(ind_id)
        if ind is None:
            continue
        params = {p.name: p.default for p in ind.params}
        compute(ind_id, frame, params)
        start = time.perf_counter()
        for _ in range(max(1, repeats)):
            compute(ind_id, frame, params)
        out[ind_id] = (time.perf_counter() - start) * 1000.0 / max(1, repeats)
    return out


def compute(indicator_id: str, df: pd.DataFrame, params: dict[str, Any],
            ts=None) -> dict[str, np.ndarray]:
    ind = INDICATORS.get(indicator_id)
    if ind is None:
        raise KeyError(f"Unknown indicator: {indicator_id}")
    clean = {}
    for p in ind.params:
        v = params.get(p.name, p.default)
        if p.text:
            clean[p.name] = str(v)
        elif p.choices:
            value = str(v) if v is not None else str(p.default)
            if value not in p.choices:
                # Accept a numeric index for compact/legacy configs.
                try:
                    value = p.choices[int(round(float(v)))]
                except (TypeError, ValueError, IndexError):
                    value = str(p.default)
            clean[p.name] = value
        elif p.integer:
            clean[p.name] = int(round(float(v)))
        else:
            clean[p.name] = float(v)
    return COMPUTE[indicator_id](df, ts=ts, **clean)
