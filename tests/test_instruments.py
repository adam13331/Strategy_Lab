from __future__ import annotations

import numpy as np

from sqx import engine
from sqx.instruments import base_symbol, infer, normalise


def test_fx_economics():
    eur = infer("EURUSD")
    assert eur["contract_size"] == 100_000
    assert eur["pip_size"] == 0.0001
    assert eur["conversion"] == "quote"
    jpy = infer("USDJPY")
    assert jpy["pip_size"] == 0.01
    assert jpy["digits"] == 3
    assert jpy["conversion"] == "inverse_price"


def test_non_fx_economics():
    gold = infer("XAUUSD")
    assert gold["contract_size"] == 100
    assert gold["pip_size"] == 0.01
    assert gold["conversion"] == "quote"
    index = infer("NAS100")
    assert index["contract_size"] == 1
    assert base_symbol("USDJPY.TICK") == "USDJPY"


def test_normalise_fills_missing_fields():
    rec = normalise("XAUUSD", {"pip_size": 0.05})
    assert rec["pip_size"] == 0.05
    assert rec["contract_size"] == 100
    assert rec["source"] == "manual"
    assert rec["tick_value"] == 5.0


def _simulate(contract: float, inverse: int, pip: float):
    op = np.array([100.0, 101.0])
    hi = np.array([100.5, 101.5])
    lo = np.array([99.5, 100.5])
    cl = np.array([100.0, 101.0])
    day_id = np.array([0, 0], dtype=np.int64)
    long_sig = np.array([1, 0], dtype=np.uint8)
    zero = np.zeros(2, dtype=np.uint8)
    ok = np.ones(2, dtype=np.uint8)
    zeros_f = np.zeros(2)
    zeros_i = np.zeros(10, dtype=np.int64)
    zeros_t = np.zeros(10)
    skip = np.zeros(2, dtype=np.uint8)
    order_types = np.array([0], dtype=np.int64)
    order_dists = np.zeros((1, 2))
    return engine._simulate_dispatch(
        op, hi, lo, cl, day_id, 1,
        long_sig, zero, zero, zero, ok, ok, zero, zero, -1,
        zeros_f, zeros_f, zeros_f,
        0, 0.0, 0, 0.0, 0,
        1.0, 0, 1.0, 30.0, contract, pip, inverse,
        np.zeros(2), 0.0, 0.0, 0.0, 0.0,
        0, 1, 0, 10_000.0,
        np.zeros(1), zeros_i, zeros_i, zeros_i,
        zeros_t, zeros_t, zeros_t, zeros_i,
        skip, skip, skip,
        order_types, order_dists, 0, None,
    )


def test_quote_conversion_does_not_divide_by_price():
    final_eq, _, trade_n = _simulate(contract=100.0, inverse=0, pip=0.01)
    assert trade_n == 1
    assert final_eq == 10_100.0


def test_inverse_price_conversion_divides_by_price():
    final_eq, _, trade_n = _simulate(contract=100_000.0, inverse=1, pip=0.01)
    assert trade_n == 1
    assert final_eq == 10_000.0 + 100_000.0 / 101.0
