from __future__ import annotations

import numpy as np

from sqx import engine
from sqx.bars import ParquetBars
from sqx.replay import replay_record
from sqx.scoring import score_breakdown, score_strategy
from sqx.strategy import RobustnessGate, default_config
from sqx.validation import seed_robustness
from test_engine import _spec, _synthetic_market


def _result() -> dict:
    eq = np.cumprod(np.full(60, 1.0 + 0.001)) * 10_000.0
    return {
        "metrics_is": {"sharpe": 1.2, "trades": 25, "net_return": 12.0},
        "metrics_oos": {"sharpe": 1.0, "trades": 12, "net_return": 5.0},
        "metrics_all": {"sharpe": 1.1, "trades": 37, "net_return": 17.0,
                        "max_dd": 4.0, "profit_factor": 1.8},
        "daily_eq": eq,
        "split_day": 45,
    }


def test_seed_robustness_requires_all_seeds_and_reports_spread():
    cfg = RobustnessGate(enabled=True, stress=False, walk_forward=False,
                         overfitting=True, min_deflated_sharpe=0.0)
    spec = {"symbol": "XYZ", "timeframe": "H4", "risk": {"balance": 10000}}

    def run(s, options):
        return _result()

    report = seed_robustness(spec, object(), _result(), cfg,
                             seeds=[11, 22, 33], run=run)
    assert report["passed"] is True
    assert report["skipped"] is False
    assert report["seeds"] == [11, 22, 33]
    assert len(report["checks"]) == 3
    assert report["spread"] == 0.0
    assert report["min_score"] >= 0.0

    base = score_strategy(_result()["metrics_is"], _result()["metrics_oos"],
                          None)
    failed = {"skipped": False, "passed": False, "spread": 0.4}
    lower = score_strategy(_result()["metrics_is"], _result()["metrics_oos"],
                           None, seed_report=failed)
    assert lower < base
    breakdown = score_breakdown(_result()["metrics_is"],
                                _result()["metrics_oos"], None,
                                seed_report=report)
    assert breakdown["seed_spread"] == 0.0


def test_replay_record_matches_and_detects_drift(tmp_path, monkeypatch):
    m1, h4 = _synthetic_market(60)
    sym = tmp_path / "parquet" / "TEST"
    sym.mkdir(parents=True)
    m1.to_parquet(sym / "m1.parquet", index=False)
    h4.to_parquet(sym / "h4.parquet", index=False)
    monkeypatch.setattr(engine, "BARS", ParquetBars(root=tmp_path / "parquet"))
    cfg = default_config(["TEST"])
    ctx = engine.load_context("TEST", "H4", 40, cfg.session.model_dump(),
                              purge_days=2)
    res = engine.run_backtest(_spec(), ctx, engine.IndicatorCache())
    record = {
        "strategy_id": "s1", "symbol": "TEST", "timeframe": "H4",
        "spec": _spec(),
        "metrics_is": res["metrics_is"], "metrics_oos": res["metrics_oos"],
    }
    ok = replay_record(record, ctx)
    assert ok["matched"] is True
    assert ok["failed"] == []
    assert ok["checks"]

    drifted = {**record, "metrics_oos": {
        **record["metrics_oos"], "sharpe": record["metrics_oos"]["sharpe"] + 5.0}}
    bad = replay_record(drifted, ctx)
    assert bad["matched"] is False
    assert any(c["segment"] == "oos" and c["metric"] == "sharpe"
               for c in bad["failed"])
