#!/usr/bin/env python3
"""Trade-level MT5 parity harness for an exported SQX strategy.

Typical use (terminal closed or idle):

    uv run python tools/mt5_parity.py \
        --terminal "/path/to/MetaTrader 5" \
        --bank bank_dad89b87 \
        --strategy 6864fd62b50a-0001 \
        --symbol USDJPY --from 2015-01-01 --to 2026-10-15 \
        --model 1

It compiles the EA, runs the MT5 strategy tester, waits for the journal written
by ``OnTester``, then aligns MT5 trades against the bank's Python trades.

Use ``--journal PATH`` to compare an existing file without launching MT5, and
``--prepare-only`` to only write the tester config.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sqx.parity import (  # noqa: E402
    compare_trades,
    format_report,
    load_python_trades,
    load_trade_journal,
)


def _epoch(value: str, default: datetime) -> int:
    text = (value or "").strip()
    if not text:
        dt = default
    else:
        try:
            dt = datetime.strptime(text.replace(".", "-"), "%Y-%m-%d")
        except ValueError as exc:
            raise SystemExit(f"invalid date: {value}") from exc
    return int(dt.replace(tzinfo=timezone.utc).timestamp())


def _bank_trades_path(bank_id: str, strategy_id: str,
                      source_run_id: str | None) -> Path | None:
    from sqx.settings import RESULTS_DIR

    bank = RESULTS_DIR / "banks" / bank_id / f"{strategy_id}_trades.parquet"
    if bank.is_file():
        return bank
    if source_run_id:
        run = RESULTS_DIR / source_run_id / f"{strategy_id}_trades.parquet"
        if run.is_file():
            return run
    return None


def _wait_for_journal(mql5: Path, strategy_id: str, timeout: int,
                      not_before: float) -> Path | None:
    from sqx.mt5 import find_journal

    deadline = time.time() + max(1, timeout)
    while time.time() < deadline:
        found = find_journal(mql5, strategy_id)
        if found is not None:
            try:
                if found.stat().st_mtime >= not_before - 1:
                    return found
            except OSError:
                pass
        time.sleep(2)
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--terminal", default="", help="MT5 terminal folder (or data folder)")
    ap.add_argument("--bank", required=True, help="bank id that holds the strategy")
    ap.add_argument("--strategy", required=True, help="strategy id inside the bank")
    ap.add_argument("--symbol", required=True, help="tester symbol")
    ap.add_argument("--from", dest="from_date", default="2015-01-01")
    ap.add_argument("--to", dest="to_date", default="")
    ap.add_argument("--model", type=int, default=1,
                    help="0 every tick, 1 1-min OHLC, 2 open, 3 math, 4 real ticks")
    ap.add_argument("--deposit", type=float, default=10000)
    ap.add_argument("--leverage", default="1:30")
    ap.add_argument("--prepare-only", action="store_true",
                    help="write the tester config but do not launch the terminal")
    ap.add_argument("--journal", default="", help="compare this CSV and skip MT5")
    ap.add_argument("--wait", type=int, default=900,
                    help="seconds to wait for the tester journal")
    ap.add_argument("--time-tolerance", type=int, default=0,
                    help="allowed entry/exit time skew in seconds")
    ap.add_argument("--match-window", type=int, default=300,
                    help="pair leftover trades inside this entry-time window, "
                         "then report them as drift instead of missing/extra")
    ap.add_argument("--price-tolerance", type=float, default=2.0,
                    help="allowed entry/exit price skew in pips")
    ap.add_argument("--pip-size", type=float, default=0.0,
                    help="override pip size (default: engine.pip_size(symbol))")
    ap.add_argument("--json-out", default="", help="write the full result JSON here")
    args = ap.parse_args(argv)

    # Importing sqx.store opens DuckDB. Do it only after parsing, and keep this
    # tool's own failure messages readable.
    from sqx import mt5
    from sqx.engine import pip_size as symbol_pip_size
    from sqx.store import store
    from sqx.settings import RESULTS_DIR

    rec = store.get_bank_strategy(args.bank, args.strategy)
    if not rec:
        raise SystemExit(f"strategy {args.strategy} not found in bank {args.bank}")
    spec = rec.get("spec") or {}
    strategy_id = args.strategy
    symbol = args.symbol.strip().upper()

    trades_path = _bank_trades_path(args.bank, strategy_id, rec.get("source_run_id"))
    if trades_path is None:
        raise SystemExit(
            "no Python trades file for this strategy; re-run the bank copy or "
            "pass a different bank")

    start = _epoch(args.from_date, datetime(2015, 1, 1))
    end = _epoch(args.to_date, datetime.now(timezone.utc))
    end_inclusive = end + 86399
    pip = args.pip_size or symbol_pip_size(spec.get("symbol") or symbol)
    py = load_python_trades(trades_path, from_ts=start, to_ts=end_inclusive)

    print(f"Python trades: {len(py)} from {trades_path}")
    print(f"Window: {datetime.fromtimestamp(start, timezone.utc).date()} .. "
          f"{datetime.fromtimestamp(end, timezone.utc).date()}  pip={pip}")

    if args.journal:
        journal_path = Path(args.journal)
        if not journal_path.is_file():
            raise SystemExit(f"journal not found: {journal_path}")
    else:
        if not args.terminal:
            raise SystemExit("--terminal is required unless --journal is given")
        chk = mt5.check_terminal(args.terminal)
        if not chk["mql5"]["ok"]:
            raise SystemExit("MQL5 data folder not found; check the terminal path")
        mql5 = Path(chk["mql5"]["path"])

        exported = mt5.export_strategies(args.terminal, args.bank, [strategy_id])
        item = exported["results"][0]
        if not item.get("compiled") and not item.get("file"):
            raise SystemExit(f"export failed: {item.get('error') or item.get('log')}")
        if not item.get("compiled"):
            print(f"warning: MetaEditor did not compile: "
                  f"{item.get('error') or (item.get('log') or '')[-400:]}")
            ex5 = Path(str(item.get("file", ""))).with_suffix(".ex5")
            if not ex5.exists():
                raise SystemExit("EA is not compiled, so the tester cannot run it")

        stale = mt5.find_journal(mql5, strategy_id)
        if stale is not None:
            try:
                stale.unlink()
            except OSError:
                pass

        prepared = mt5.run_in_tester(
            args.terminal, args.bank, strategy_id, symbol,
            args.from_date, args.to_date, args.deposit, args.leverage,
            args.model, launch=not args.prepare_only,
        )
        print(f"tester config: {prepared['config']}")
        print(f"tester report: {prepared['report']}")
        if args.prepare_only:
            return 0
        not_before = time.time()
        journal_path = _wait_for_journal(mql5, strategy_id, args.wait, not_before)
        if journal_path is None:
            raise SystemExit(
                f"no trade journal after {args.wait}s; check the tester log and "
                f"that InpJournal=true. Expected {mt5.journal_name(strategy_id)} "
                f"under {mql5.parent}")
        print(f"MT5 journal: {journal_path}")

    mt5_full = load_trade_journal(journal_path)
    mt5_trades = mt5_full[
        (mt5_full["entry_ts"] >= start) & (mt5_full["entry_ts"] <= end_inclusive)
    ].reset_index(drop=True)
    print(f"MT5 trades: {len(mt5_trades)} (window-filtered from {len(mt5_full)})")

    result = compare_trades(
        py, mt5_trades, pip,
        time_tolerance_sec=args.time_tolerance,
        price_tolerance_pips=args.price_tolerance,
        match_window_sec=args.match_window,
    )
    result["context"] = {
        "bank": args.bank,
        "strategy": strategy_id,
        "symbol": symbol,
        "spec_symbol": spec.get("symbol"),
        "timeframe": rec.get("timeframe") or spec.get("timeframe"),
        "from": args.from_date,
        "to": args.to_date,
        "model": args.model,
        "python_trades": str(trades_path),
        "mt5_journal": str(journal_path),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    print()
    print(format_report(result))

    out = Path(args.json_out) if args.json_out else (
        RESULTS_DIR / "parity" /
        f"{strategy_id}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, default=str))
    print(f"\nresult: {out}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
