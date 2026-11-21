"""Tests for the SQX oracle harness: export parsing, project summaries, relabel.

The CSV fixture is synthetic and shaped like an ``orderstocsv`` export (SQX
writes a header row with printed timestamps); it is not produced by the
licensed application, which is why ``load_sqx_orders`` matches header aliases
rather than fixed names.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

import sqx_oracle  # noqa: E402

from sqx import parity  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "sqx-orders-sample.csv"


def test_load_sqx_orders_reads_the_export():
    df = parity.load_sqx_orders(FIXTURE)
    assert len(df) == 4
    assert df["side"].tolist() == ["long", "short", "long", "short"]
    assert df["profit"].tolist() == [475.0, 510.0, -265.0, 450.0]
    # 2024.01.02 10:00:00 UTC
    assert df["entry_ts"].iloc[0] == 1704189600
    assert df["entry"].iloc[0] == 2061.35
    assert df.iloc[0]["lots"] == 0.10


def test_load_sqx_orders_accepts_epochs_and_milliseconds(tmp_path):
    path = tmp_path / "orders.csv"
    path.write_text(
        "OpenTime,CloseTime,Direction,OpenPrice,ClosePrice,PL\n"
        "1704193200,1704202200,Buy,1.1,1.2,10\n"
        "1704279600000,1704286800000,Sell,1.2,1.1,-4\n")
    df = parity.load_sqx_orders(path)
    assert df["entry_ts"].tolist() == [1704193200, 1704279600]
    assert df["exit_ts"].tolist() == [1704202200, 1704286800]
    assert df["profit"].tolist() == [10.0, -4.0]


def test_load_sqx_orders_names_the_missing_columns(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("foo;bar\n1;2\n")
    with pytest.raises(ValueError) as exc:
        parity.load_sqx_orders(path)
    assert "entry_ts" in str(exc.value)
    assert "headers seen" in str(exc.value)


def test_load_sqx_orders_honours_a_column_map(tmp_path):
    path = tmp_path / "custom.csv"
    path.write_text("When In;When Out;Dir;P/L Net\n"
                    "2024-02-01 10:00;2024-02-01 11:00;long;25\n")
    df = parity.load_sqx_orders(path, column_map={
        "entry_ts": "When In", "exit_ts": "When Out",
        "side": "Dir", "profit": "P/L Net",
    })
    assert len(df) == 1
    assert df["profit"].iloc[0] == 25.0
    assert df["entry"].iloc[0] == 0.0  # no price columns in that export


def test_relabel_moves_the_counterpart_side_to_sqx():
    result = {
        "passed": False,
        "counts": {"python": 2, "mt5": 1, "missing_in_mt5": 1,
                   "extra_in_mt5": 0, "matched": 1},
        "summary": {"python": {"trades": 2}, "mt5": {"trades": 1}},
        "missing_in_mt5": [{"entry_ts": 1}],
        "extra_in_mt5": [],
        "mismatches": [{"entry_ts": 5, "py": {}, "mt5": {}}],
    }
    out = parity.relabel(result)
    assert out["counterpart"] == "sqx"
    assert out["counts"]["missing_in_sqx"] == 1
    assert "missing_in_mt5" not in out["counts"]
    assert "mt5" not in out["summary"] and "sqx" in out["summary"]
    assert "mt5" not in out["mismatches"][0]
    assert "sqx" in out["mismatches"][0]
    # the input is untouched
    assert "missing_in_mt5" in result["counts"]


def test_compare_against_ours_passes_on_identical_trades(tmp_path):
    orders = tmp_path / "orders.csv"
    orders.write_text(
        "Open time;Close time;Direction;Open price;Close price;Profit\n"
        "2020-01-06 10:00:00;2020-01-06 12:00:00;Buy;1.1000;1.1050;5\n")
    py = parity.load_python_trades(pd.DataFrame({
        "entry_ts": ["2020-01-06 10:00:00"],
        "exit_ts": ["2020-01-06 12:00:00"],
        "side": ["long"], "entry": [1.1000], "exit": [1.1050],
        "pnl": [5.0], "reason": [2],
    }))
    sqx = parity.load_sqx_orders(orders)
    result = parity.relabel(parity.compare_trades(py, sqx, pip_size=0.0001))
    assert result["passed"]
    assert "PASS" in parity.format_report(result)


def _make_cfx(path: Path) -> None:
    config = """<Project name="Demo project" version="145.3228">
  <Tasks>
    <Task type="Build" name="Build strategies" taskXMLFile="Build-Task1.xml" active="true" />
    <Task type="Retest" name="Retest strategies" taskXMLFile="Retest-Task2.xml" active="true" title="OOS" />
  </Tasks>
  <Databanks>
    <Databank name="Results" view="Default" syncType="Auto-sync never" />
    <Databank name="Final strategies" view="Default" syncType="Auto-sync every 1 hour" />
  </Databanks>
</Project>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("config.xml", config)
        zf.writestr("Build-Task1.xml", "<Settings/>")
        zf.writestr("Retest-Task2.xml", "<Settings/>")


def test_read_project_summarises_tasks_and_databanks(tmp_path):
    cfx = tmp_path / "project.cfx"
    _make_cfx(cfx)
    summary = sqx_oracle.read_project(cfx)
    assert summary["name"] == "Demo project"
    assert summary["version"] == "145.3228"
    assert [t["type"] for t in summary["tasks"]] == ["Build", "Retest"]
    assert summary["tasks"][1]["title"] == "OOS"
    assert [b["name"] for b in summary["databanks"]] == ["Results", "Final strategies"]


def test_read_project_rejects_a_zipped_folder(tmp_path):
    cfx = tmp_path / "nested.cfx"
    with zipfile.ZipFile(cfx, "w") as zf:
        zf.writestr("project/config.xml", "<Project name='x'/>")
    with pytest.raises(ValueError):
        sqx_oracle.read_project(cfx)


def test_dry_run_prints_the_sqcli_command(tmp_path, capsys):
    code = sqx_oracle.main([
        "--install", str(tmp_path), "--dry-run", "databank",
        "--project", "GOLD BREAKOUT M30 - Dukascopy", "--name", "Results",
        "--out", str(tmp_path / "out.csv"),
    ])
    assert code == 0
    printed = capsys.readouterr().out
    assert "-databank" in printed
    assert "action=export" in printed
