from __future__ import annotations

import numpy as np
import pandas as pd

from sqx import portfolio


def _series(seed: int, n: int = 220, drift: float = 0.0008) -> pd.Series:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2022-01-03", periods=n)
    return pd.Series(rng.normal(drift, 0.01, n), index=idx)


def _info(sid: str, sharpe: float, symbol: str = "EURUSD") -> dict:
    return {"strategy_id": sid, "symbol": symbol, "timeframe": "H4",
            "trades": 50, "sharpe": sharpe, "return_dd": 1.0,
            "has_data": True, "months": 10, "monthly_vol": 2.0,
            "monthly_win_rate": 60.0, "included": False, "reason": ""}


def test_portfolio_selection_uses_daily_correlation():
    a = _series(1)
    b = a.copy()                     # same daily path as a
    c = _series(2, drift=0.0004)
    daily = {"a": a, "b": b, "c": c}
    monthly = {sid: portfolio._monthly(s) for sid, s in daily.items()}
    info = {"a": _info("a", 2.0), "b": _info("b", 1.5), "c": _info("c", 1.0)}

    out = portfolio._build_portfolios(
        daily, monthly, info, 10_000.0, max_corr=0.5, vol_target=0.12,
        min_months=6, min_strategies=1, max_strategies=10,
        weight_shuffles=1, shuffle_rounds=50, max_p95_dd=0.0)

    assert out["correlation_basis"] == "daily"
    assert out["correlation_min_obs"] >= 10
    assert "a" in out["selected"]
    assert "c" in out["selected"]
    assert "b" not in out["selected"]
    reason = next(s for s in out["strategies"]
                  if s["strategy_id"] == "b")["reason"]
    assert reason.startswith("daily correlation")
    assert out["monthly_correlation"]["ids"] == out["selected"]
    assert out["correlation"]["ids"] == out["selected"]
    best = next(p for p in out["portfolios"] if p["id"] == out["best"])
    assert "expected_shortfall_daily" in best["metrics"]
    assert "worst_window_60d" in best["metrics"]
    tail = out["tail_risk"]
    assert tail["method"] == "block_bootstrap_drawdown"
    assert tail["valid"] is True
    assert 0.0 <= tail["p50"] <= tail["p95"] <= tail["p99"]
    # The selected pair's displayed correlation matches the daily series.
    expected = float(a.corr(c))
    matrix = out["correlation"]["matrix"]
    i, j = out["selected"].index("a"), out["selected"].index("c")
    assert abs(matrix[i][j] - round(expected, 3)) <= 0.002


def test_portfolio_rebalance_cost_reduces_return():
    daily = {"a": _series(1), "c": _series(2, drift=0.0004)}
    monthly = {sid: portfolio._monthly(s) for sid, s in daily.items()}
    info = {"a": _info("a", 2.0), "c": _info("c", 1.0)}
    kwargs = dict(
        max_corr=0.9, vol_target=0.12, min_months=6, min_strategies=1,
        max_strategies=10, weight_shuffles=1, shuffle_rounds=50,
        max_p95_dd=0.0)
    free = portfolio._build_portfolios(daily, monthly,
                                       {k: dict(v) for k, v in info.items()},
                                       10_000.0, cost_bps=0.0, **kwargs)
    costed = portfolio._build_portfolios(daily, monthly,
                                         {k: dict(v) for k, v in info.items()},
                                         10_000.0, cost_bps=25.0, **kwargs)
    assert costed["cost_bps"] == 25.0
    best_free = next(p for p in free["portfolios"]
                     if p["id"] == "equal")
    best_cost = next(p for p in costed["portfolios"]
                     if p["id"] == "equal")
    assert best_cost["metrics"]["annual_turnover"] > 0
    assert best_cost["metrics"]["annual_cost_pct"] > 0
    assert (best_cost["metrics"]["sharpe"]
            < best_free["metrics"]["sharpe"] + 1e-9)
    assert best_cost["metrics"]["net_return"] < best_free["metrics"]["net_return"]


def test_portfolio_symbol_weight_cap():
    daily = {"a": _series(1), "b": _series(2, drift=0.0004),
             "c": _series(3, drift=0.0006)}
    monthly = {sid: portfolio._monthly(s) for sid, s in daily.items()}
    info = {"a": _info("a", 2.0, "EURUSD"),
            "b": _info("b", 1.2, "EURUSD"),
            "c": _info("c", 1.5, "XAUUSD")}
    out = portfolio._build_portfolios(
        daily, monthly, info, 10_000.0, max_corr=0.9, vol_target=0.12,
        min_months=6, min_strategies=1, max_strategies=10,
        weight_shuffles=10, shuffle_rounds=100, max_p95_dd=0.0,
        max_symbol_weight=0.6)
    assert out["max_symbol_weight"] == 0.6
    assert out["portfolios"]
    for p in out["portfolios"]:
        eur = sum(float(w) for sid, w in p["weights"].items()
                  if sid in ("a", "b"))
        xau = sum(float(w) for sid, w in p["weights"].items()
                  if sid == "c")
        assert eur <= 0.6 + 1e-4, (p["id"], eur)
        assert xau <= 0.6 + 1e-4, (p["id"], xau)
        assert abs(sum(p["weights"].values()) - 1.0) <= 1e-4


def test_portfolio_benchmark_and_capacity(monkeypatch):
    daily = {"a": _series(1), "c": _series(2, drift=0.0004)}
    monthly = {sid: portfolio._monthly(s) for sid, s in daily.items()}
    info = {"a": _info("a", 2.0, "EURUSD"),
            "c": _info("c", 1.0, "XAUUSD")}
    index = daily["a"].index

    def fake_frame(symbol: str):
        rng = np.random.default_rng(100 + len(symbol))
        close = 100.0 * np.cumprod(1.0 + rng.normal(0.0003, 0.008, len(index)))
        return pd.DataFrame({"close": close,
                             "volume": np.full(len(index), 1_000.0)},
                            index=index)

    monkeypatch.setattr(portfolio, "_symbol_daily_frame", fake_frame)
    out = portfolio._build_portfolios(
        daily, monthly, info, 10_000.0, max_corr=0.9, vol_target=0.12,
        min_months=6, min_strategies=1, max_strategies=10,
        weight_shuffles=1, shuffle_rounds=50, max_p95_dd=0.0,
        benchmark_symbol="BENCH", participation_rate=0.02)
    assert out["benchmark"]["valid"] is True
    assert out["benchmark"]["symbol"] == "BENCH"
    best = next(p for p in out["portfolios"] if p["id"] == out["best"])
    for key in ("alpha", "beta", "tracking_error", "information_ratio"):
        assert key in best["metrics"]
    assert out["benchmark"]["metrics"]["beta"] == best["metrics"]["beta"]
    assert out["capacity"]["valid"] is True
    assert out["capacity"]["participation_rate"] == 0.02
    assert out["capacity"]["limited_by"] in ("EURUSD", "XAUUSD")
    assert out["capacity"]["capacity_notional"] > 0
    assert best["capacity"]["valid"] is True


def test_portfolio_without_benchmark_reports_not_set():
    daily = {"a": _series(1), "c": _series(2, drift=0.0004)}
    monthly = {sid: portfolio._monthly(s) for sid, s in daily.items()}
    info = {"a": _info("a", 2.0), "c": _info("c", 1.0)}
    out = portfolio._build_portfolios(
        daily, monthly, info, 10_000.0, max_corr=0.9, vol_target=0.12,
        min_months=6, min_strategies=1, max_strategies=10,
        weight_shuffles=1, shuffle_rounds=50, max_p95_dd=0.0)
    assert out["benchmark"]["valid"] is False
    assert out["benchmark"]["reason"] == "not set"
