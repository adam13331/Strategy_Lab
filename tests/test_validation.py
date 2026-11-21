from __future__ import annotations

import numpy as np
import pytest

from sqx import engine
from sqx.strategy import Acceptance, QuickChecks, SplitPlan, default_config
from sqx.validation import (
    decay_ratios, evaluate, gate_selection, quick_checks, ratio,
    skip_trade_metrics,
)


def metrics(**kw) -> dict:
    base = dict(trades=50, net_return=10.0, max_dd=5.0, return_dd=2.0,
                sharpe=1.0, stagnation_days=100, profit_factor=1.5,
                win_rate=55.0, avg_trade=2.0)
    base.update(kw)
    return base


def result(**kw) -> dict:
    is_m = kw.pop("is_m", metrics())
    oos = kw.pop("oos", metrics(trades=12, sharpe=0.6, net_return=6.0))
    out = {
        "metrics_is": is_m, "metrics_oos": oos, "metrics_all": metrics(),
        "split_day": 60, "trades": [], "day_ts": [],
    }
    out.update(kw)
    return out


def test_ratio_never_divides_by_zero():
    assert ratio(3.0, 2.0) == 1.5
    assert ratio(3.0, 0.0) is None
    assert ratio(None, 2.0) == 0.0
    assert ratio(1.0, None) is None


def test_decay_ratios_compare_oos_to_is():
    r = decay_ratios(result())
    assert r["oos_is_net_return"] == 0.6
    assert r["oos_is_sharpe"] == 0.6
    assert set(r) == {"oos_is_net_return", "oos_is_sharpe",
                      "oos_is_return_dd", "oos_is_profit_factor"}


def test_gate_selection_uses_in_sample():
    seg, m, gates = gate_selection(result(), Acceptance())
    assert seg == "is"
    assert m["trades"] == 50
    assert gates["min_trades"] == Acceptance().is_gates.min_trades


def test_evaluate_rejects_on_in_sample_gates():
    verdict = evaluate(result(is_m=metrics(trades=3)), Acceptance(), SplitPlan())
    assert verdict["accepted"] is False
    assert verdict["reason"] == "is:min_trades"
    assert verdict["segment"] == "is"


def test_evaluate_enforces_decay_ratio():
    acc = Acceptance(min_oos_is_sharpe=1.0)
    verdict = evaluate(result(), acc, SplitPlan())
    assert not verdict["accepted"]
    assert verdict["reason"] == "ratio:min_oos_is_sharpe"
    assert verdict["ratios"]["oos_is_sharpe"] == 0.6


def test_evaluate_treats_oos_as_holdout_by_default():
    weak_oos = result(oos=metrics(trades=0, sharpe=-1.0, net_return=-5.0))
    assert evaluate(weak_oos, Acceptance(), SplitPlan())["accepted"]
    assert evaluate(weak_oos, Acceptance(), SplitPlan())["accepted"]
    gated = evaluate(weak_oos, Acceptance(), SplitPlan(oos_report_only=False))
    assert not gated["accepted"]
    assert gated["reason"] == "oos:min_trades"


def test_evaluate_passes_when_everything_clears():
    verdict = evaluate(result(), Acceptance(), SplitPlan())
    assert verdict["accepted"] and verdict["reason"] == ""


class _Ctx:
    m1_ts = list(range(1000))
    split_idx = 500


def test_quick_checks_flag_cost_sensitivity():
    def run(spec, options):
        if "start_bar" in options:
            return {"metrics_all": metrics(sharpe=0.95)}
        return {"metrics_all": metrics(sharpe=0.1, net_return=-1.0)}

    report = quick_checks({"risk": {}}, _Ctx(),
                          {"metrics_all": metrics()},
                          QuickChecks(skip_trade_pct=0.0), run=run)
    assert report["passed"] is False
    failed = [c["name"] for c in report["checks"] if not c["passed"]]
    assert failed == ["cost_stress"]
    assert report["details"]["starting_bar"]["offsets"] == 2


def test_quick_checks_pass_on_robust_strategy():
    def run(spec, options):
        return {"metrics_all": metrics(sharpe=0.9)}

    report = quick_checks({"risk": {}}, _Ctx(), {"metrics_all": metrics()},
                          QuickChecks(skip_trade_pct=0.0), run=run)
    assert report["passed"] is True


def test_quick_checks_can_be_disabled():
    report = quick_checks({}, _Ctx(), {}, QuickChecks(enabled=False))
    assert report["passed"] and report["skipped"]


def test_skip_trade_metrics_keeps_a_subset():
    trades = [{"pnl": 10.0 if i % 2 else -5.0, "entry_ts": i * 60,
               "exit_ts": i * 60 + 30, "side": "long"} for i in range(40)]
    res = {"trades": trades, "day_ts": [0, 86400], "risk": {"balance": 10_000.0}}
    rng = np.random.default_rng(7)
    out = skip_trade_metrics(res, 0.5, rng, 10_000.0)
    assert 0 < out["NumberOfTrades"] < 40


def test_load_context_applies_purge_before_oos(tmp_path, monkeypatch):
    from test_engine import _synthetic_market

    m1, h4 = _synthetic_market(60)
    m1.to_parquet(tmp_path / "m1.parquet", index=False)
    h4.to_parquet(tmp_path / "h4.parquet", index=False)
    monkeypatch.setattr(engine, "m1_path", lambda symbol: tmp_path / "m1.parquet")
    monkeypatch.setattr(engine, "tf_path",
                        lambda symbol, tf: tmp_path / "h4.parquet")
    cfg = default_config(["TEST"])
    base = engine.load_context("TEST", "H4", 40, cfg.session.model_dump())
    ctx = engine.load_context("TEST", "H4", 40, cfg.session.model_dump(),
                              purge_days=2)

    assert ctx.split_idx == base.split_idx
    # The no-trade gap blocks entries before the OOS boundary but only there.
    cut = int(np.searchsorted(ctx.m1_ts, ctx.m1_ts[ctx.split_idx] - 2 * 86400))
    assert ctx.entry_ok[cut:ctx.split_idx].sum() == 0
    assert ctx.entry_ok[:cut].sum() == base.entry_ok[:cut].sum()


def test_run_backtest_reports_is_and_oos(tmp_path, monkeypatch):
    from test_engine import _synthetic_market, _spec

    m1, h4 = _synthetic_market(120)
    m1.to_parquet(tmp_path / "m1.parquet", index=False)
    h4.to_parquet(tmp_path / "h4.parquet", index=False)
    monkeypatch.setattr(engine, "m1_path", lambda symbol: tmp_path / "m1.parquet")
    monkeypatch.setattr(engine, "tf_path",
                        lambda symbol, tf: tmp_path / "h4.parquet")
    cfg = default_config(["TEST"])
    ctx = engine.load_context("TEST", "H4", 40, cfg.session.model_dump(),
                              purge_days=1)
    res = engine.run_backtest(_spec(), ctx, engine.IndicatorCache())
    assert "isv_day" not in res
    assert res["metrics_is"]["trades"] >= 0
    assert res["metrics_oos"]["trades"] >= 0
    total = res["metrics_is"]["trades"] + res["metrics_oos"]["trades"]
    assert total == len(res["trades"])
