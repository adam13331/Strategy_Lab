from __future__ import annotations

import numpy as np
import pandas as pd

from sqx import engine
from sqx.bars import ParquetBars
from sqx.cpcv import _blocks, cpcv_report
from sqx.strategy import default_config
from test_engine import _spec, _synthetic_market


def test_blocks_are_contiguous_ranges():
    assert _blocks(np.array([1, 2, 3, 7, 8, 10])) == [(1, 4), (7, 9), (10, 11)]
    assert _blocks(np.array([], dtype=int)) == []


def test_cpcv_report_stays_inside_in_sample(tmp_path, monkeypatch):
    m1, h4 = _synthetic_market(60)
    sym = tmp_path / "parquet" / "TEST"
    sym.mkdir(parents=True)
    m1.to_parquet(sym / "m1.parquet", index=False)
    h4.to_parquet(sym / "h4.parquet", index=False)
    monkeypatch.setattr(engine, "BARS", ParquetBars(root=tmp_path / "parquet"))
    cfg = default_config(["TEST"])
    ctx = engine.load_context("TEST", "H4", 40, cfg.session.model_dump(),
                              purge_days=2)
    report = cpcv_report(_spec(), ctx, groups=4, test_groups=1,
                         purge_days=2, seed=7)
    summary = report["summary"]
    assert summary["splits"] == 4
    assert summary["scored"] >= 1
    assert summary["oos_holdout_used"] is False
    for row in report["splits"]:
        assert row["blocks"]
        for start, end in row["blocks"]:
            assert 0 <= start < end <= ctx.split_day
        assert row["trades"] >= 0
    assert report["config"]["purge_days"] == 2
    assert summary["mean_sharpe"] >= summary["median_sharpe"] - 10.0
