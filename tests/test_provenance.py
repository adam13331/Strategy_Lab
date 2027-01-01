from __future__ import annotations

from sqx.provenance import missing, provenance_for
from sqx.store import Store


def test_provenance_record_is_complete_and_sensitive(monkeypatch):
    monkeypatch.setenv("SQX_GIT_COMMIT", "abc123")
    spec = {"symbol": "EURUSD", "timeframe": "H4", "risk": {"balance": 10000}}
    a = provenance_for(spec, symbol="EURUSD", timeframe="H4", seed=42,
                       data_snapshot_id="snap1")
    b = provenance_for({**spec, "risk": {"balance": 20000}},
                       symbol="EURUSD", timeframe="H4", seed=42,
                       data_snapshot_id="snap1")
    assert missing(a) == []
    assert a["code_commit"] == "abc123"
    assert a["config_hash"] != b["config_hash"]
    assert a["fill_mode"] == "mt5_1min"
    gap = provenance_for(spec, data_snapshot_id="snap1", gap_fill=True)
    assert gap["fill_mode"] == "gap"


def test_missing_provenance_is_detected():
    assert set(missing({})) >= {"config_hash", "code_commit"}
    assert missing({
        "engine_version": "1", "code_commit": "unknown",
        "config_hash": "x", "data_snapshot_id": "d", "cost_model_version": "1",
    }) == ["code_commit"]


def test_store_roundtrips_provenance(tmp_path, monkeypatch):
    monkeypatch.setenv("SQX_GIT_COMMIT", "abc123")
    s = Store(tmp_path / "prov.duckdb")
    spec = {"symbol": "EURUSD", "timeframe": "H4"}
    prov = provenance_for(spec, seed=7, data_snapshot_id="snap")
    s.insert_strategy({
        "strategy_id": "sid1", "run_id": "run1", "spec": spec,
        "spec_hash": "h1", "symbol": "EURUSD", "timeframe": "H4",
        "direction": "both", "metrics_is": {"sharpe": 1.0},
        "metrics_oos": {"sharpe": 0.5}, "score": 10.0, "trades": 20,
        "provenance": prov,
    })
    got = s.get_strategy("sid1")
    assert got is not None
    assert got["provenance"]["config_hash"] == prov["config_hash"]
    assert got["provenance"]["code_commit"] == "abc123"
    listed = s.list_strategies("run1")
    assert listed and listed[0]["provenance"]["data_snapshot_id"] == "snap"

    s.create_bank("b1", "Bank", "run1", None, {}, group="initial_generation")
    s.add_bank_strategy("b1", {
        "strategy_id": "sid1", "source_run_id": "run1", "spec": spec,
        "symbol": "EURUSD", "timeframe": "H4", "direction": "both",
        "provenance": prov, "group": "initial_generation",
    })
    bank_row = s.get_bank_strategy("b1", "sid1")
    assert bank_row is not None
    assert bank_row["provenance"]["code_commit"] == "abc123"
    rows = s.list_bank_strategies("b1")
    assert rows and rows[0]["provenance"]["seed"] == 7
