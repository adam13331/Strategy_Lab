from __future__ import annotations

from dataclasses import replace

import numpy as np

from sqx import engine
from sqx.bars import ParquetBars
from sqx.strategy import default_config
from test_engine import _spec, _synthetic_market


def _context(tmp_path, monkeypatch):
    m1, h4 = _synthetic_market(60)
    sym = tmp_path / "parquet" / "TEST"
    sym.mkdir(parents=True)
    m1.to_parquet(sym / "m1.parquet", index=False)
    h4.to_parquet(sym / "h4.parquet", index=False)
    monkeypatch.setattr(engine, "BARS", ParquetBars(root=tmp_path / "parquet"))
    cfg = default_config(["TEST"])
    return engine.load_context("TEST", "H4", 40, cfg.session.model_dump(),
                              purge_days=2)


def test_cost_metadata_and_spread_models(tmp_path, monkeypatch):
    ctx = _context(tmp_path, monkeypatch)
    flat = engine.run_backtest(_spec(), ctx, engine.IndicatorCache())
    assert flat["cost_model"]["spread_source"] == "flat_model"
    assert flat["cost_model"]["version"] == "1"
    assert flat["fill_mode"] == "mt5_1min"

    vol = engine.run_backtest(
        _spec(), ctx, engine.IndicatorCache(),
        {"spread_model": "volatility"})
    assert vol["cost_model"]["spread_source"] == "volatility_model"

    data_ctx = replace(
        ctx, m1_spread=np.full(len(ctx.m1_ts), 0.0002, dtype=np.float64))
    data = engine.run_backtest(_spec(), data_ctx, engine.IndicatorCache())
    assert data["cost_model"]["spread_source"] == "data"
