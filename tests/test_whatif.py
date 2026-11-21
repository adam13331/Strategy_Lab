from __future__ import annotations

from sqx.whatif import UNSUPPORTED, summarize, variants


def _trade(i: int, pnl: float, side: str = "long") -> dict:
    day = i % 28 + 1
    return {"pnl": pnl, "side": side, "entry_ts": f"2020-01-{day:02d} 10:00:00",
            "exit_ts": f"2020-01-{day:02d} 12:00:00"}


def _result(n: int = 20) -> dict:
    trades = []
    for i in range(n):
        pnl = 40.0 if i == 3 else (-30.0 if i == 7 else (5.0 if i % 3 else -4.0))
        trades.append(_trade(i % 28, pnl, "short" if i % 2 else "long"))
    return {"trades": trades, "day_ts": [1577836800, 1577923200],
            "risk": {"balance": 10_000.0}}


def test_every_supported_variant_is_reported():
    report = variants(_result(), 10_000.0)
    ids = {v["id"] for v in report["variants"]}
    assert {"exclude_best_1", "exclude_worst_1", "exclude_best_5pct",
            "exclude_worst_5pct", "exclude_short", "every_second",
            "exclude_overlapping", "max_1_per_day"} <= ids
    assert report["trades"] == 20
    assert report["baseline"]["NumberOfTrades"] == 20


def test_excluding_the_best_trade_lowers_net_profit():
    report = variants(_result(), 10_000.0)
    by_id = {v["id"]: v for v in report["variants"]}
    base_net = report["baseline"]["NetProfitInPct"]
    assert by_id["exclude_best_1"]["metrics"]["NetProfitInPct"] < base_net
    assert by_id["exclude_best_1"]["delta"]["NetProfitInPct"] < 0
    assert by_id["exclude_worst_1"]["metrics"]["NetProfitInPct"] > base_net


def test_side_and_every_second_reductions():
    report = variants(_result(), 10_000.0)
    by_id = {v["id"]: v for v in report["variants"]}
    assert by_id["exclude_short"]["trades"] == 10
    assert by_id["every_second"]["trades"] == 10
    assert by_id["max_1_per_day"]["trades"] <= 20


def test_unsupported_variants_are_named_not_approximated():
    report = variants(_result(), 10_000.0)
    assert set(report["unsupported"]) == set(UNSUPPORTED)
    assert "RemoveBalanceTransactions" in report["unsupported"]


def test_buckets_group_trades():
    report = variants(_result(), 10_000.0)
    assert report["buckets"]["by_hour"][0]["key"] == 10
    assert sum(b["trades"] for b in report["buckets"]["by_weekday"]) == 20


def test_empty_trade_list_is_safe():
    report = variants({"trades": [], "day_ts": []}, 10_000.0)
    assert report["trades"] == 0
    assert report["variants"] == []
    assert "What-If: 0 trades" in summarize(report)
