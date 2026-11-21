# SQX conformance fixtures

The oracle compares this engine against StrategyQuant X running on your own
machine.  The fixtures here are descriptors, not data: SQX's exports are
produced from your licensed installation and your market data, so they are not
committed (and licensed `@` symbols must never leave the application).

## Produce a fixture

```bash
export SQX_HOME="/path/to/SQX_145_3228_linux_20261102"

# 1. what the project actually contains (no sqcli needed)
uv run python tools/sqx_oracle.py projects

# 2. run the project (or start it in the UI and wait), then export
uv run python tools/sqx_oracle.py run --project "GOLD BREAKOUT M30 - Dukascopy"
uv run python tools/sqx_oracle.py databank \
    --project "GOLD BREAKOUT M30 - Dukascopy" --name Results \
    --out bench/sqx-oracle/local/gold-m30-databank.csv

# 3. trade-level export for one strategy (the strongest comparison)
uv run python tools/sqx_oracle.py orders \
    --file "/path/to/Strategy 1.sq4" --out bench/sqx-oracle/local/gold-m30-orders.csv

# 4. align it with our own trades (bank or run parquet)
uv run python tools/sqx_oracle.py compare \
    --orders bench/sqx-oracle/local/gold-m30-orders.csv \
    --bank bank_xxx --strategy <strategy_id> --symbol XAUUSD --pip-size 0.1
```

`local/` is git-ignored by convention: keep exports out of version control.

## Descriptors

| File | Project | Symbol / TF | Why it is in the set |
| --- | --- | --- | --- |
| `gold-m30.json` | GOLD BREAKOUT M30 - Dukascopy | XAUUSD / M30 | non-JPY 5-digit pricing, ATR orders, long retest chain |
| `gbpjpy-h4.json` | GBPJPY BREAKOUT H4 - Dukascopy | GBPJPY / H4 | 3-digit JPY pip size, different instrument maths |
| `nq-h1.json` | NQ CFD H1 - Dukascopy | NQ / H1 | index CFD, wider spread/cost model |

Each descriptor records the project name, the task chain found in its
`config.xml`, and which comparison to run.  The first real run should replace
"expected" placeholders with measured values; until then the fixtures are a
procedure, not a pass mark.

## Reading a result

`compare` prints `PASS`/`FAIL` with counts (matched, missing in SQX, extra in
SQX, side flips, outside tolerance) and the max entry/exit time and price
deltas.  A systemic offset in entry times is a fill-timing difference; a
handful of unmatched trades at the ends is usually an IS/OOS boundary or a
session-close rule, not a bug in the metric layer.
