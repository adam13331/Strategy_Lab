from __future__ import annotations

from sqx.registry import export_registry, import_registry
from sqx.store import Store


def test_registry_export_import_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("SQX_GIT_COMMIT", "abc123")
    src = Store(tmp_path / "src.duckdb")
    spec = {"symbol": "EURUSD", "timeframe": "H4", "entry": {"long": []}}
    prov = {
        "engine_version": "2.1.0", "code_commit": "abc123",
        "config_hash": "cfg", "data_snapshot_id": "ds_1",
        "cost_model_version": "1",
    }
    src.insert_strategy({
        "strategy_id": "sid1", "run_id": "run1", "spec": spec,
        "spec_hash": "h1", "symbol": "EURUSD", "timeframe": "H4",
        "direction": "both", "metrics_is": {"sharpe": 1.0},
        "metrics_oos": {"sharpe": 0.5}, "score": 12.0, "trades": 30,
        "provenance": prov,
    })
    out = export_registry(tmp_path / "registry.json", store_obj=src)
    assert out["count"] == 1

    dst = Store(tmp_path / "dst.duckdb")
    res = import_registry(tmp_path / "registry.json", store_obj=dst)
    assert res["count"] == 1
    got = dst.get_strategy("sid1")
    assert got is not None
    assert got["spec"]["symbol"] == "EURUSD"
    assert got["provenance"]["config_hash"] == "cfg"
    assert got["metrics_oos"]["sharpe"] == 0.5
