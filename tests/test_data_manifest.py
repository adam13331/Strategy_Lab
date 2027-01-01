from __future__ import annotations

from sqx.snapshots import get_data_manifest, write_data_manifest


def test_data_manifest_is_stable_and_written(tmp_path):
    quality = {"rows": 100, "invalid_rows": 0}
    a = write_data_manifest("EURUSD", "EURUSD-M1.csv", "abc", 100,
                            "2024-01-01", "2024-02-01", quality,
                            directory=tmp_path)
    b = write_data_manifest("EURUSD", "EURUSD-M1.csv", "abc", 100,
                            "2024-01-01", "2024-02-01", quality,
                            directory=tmp_path)
    assert a["manifest_id"].startswith("ds_")
    assert a["manifest_id"] == b["manifest_id"]
    loaded = get_data_manifest(a["manifest_id"], directory=tmp_path)
    assert loaded is not None
    assert loaded["sha256"] == "abc"
    assert loaded["quality"]["rows"] == 100
    changed = write_data_manifest("EURUSD", "EURUSD-M1.csv", "def", 100,
                                  "2024-01-01", "2024-02-01", quality,
                                  directory=tmp_path)
    assert changed["manifest_id"] != a["manifest_id"]
