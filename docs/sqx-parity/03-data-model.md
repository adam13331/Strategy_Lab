# 03 — Data model

SQX keeps market data and instrument metadata in SQLite/H2, and strategy
results in per-project databanks. This is the file that decides whether our
money maths can stop hard-coding `contract = 100000`.

Evidence: read-only SQLite on `user/data/data.db` (SQLite 3.31, page size 1024).

## `user/data/data.db` (SQLite)

| Table | Rows | Meaning |
| --- | ---: | --- |
| `INSTRUMENTS` | 988 | per-symbol contract economics |
| `DATA` | 125 | imported symbol/timeframe datasets (one row per series) |
| `SESSIONS` | 1,080 | named sessions (per broker/profile) |
| `ELEMENTS` | 6,502 | session definitions (per weekday, from/to, EOD) |
| `BROKER` | 10 | broker profiles |
| `BROKER_STOCK` | 1,296 | broker ↔ stock mapping |
| `STOCK` | 30,519 | stock universe rows (Stockpicker) |
| `STOCK_GROUP` | 10 | stock baskets |

### `INSTRUMENTS` (the important one)

```sql
CREATE TABLE INSTRUMENTS (
  INSTRUMENT VARCHAR(40) PRIMARY KEY NOT NULL,
  DESCRIPTION VARCHAR(255),
  POINTVALUE DOUBLE NOT NULL,
  TICKSIZE DOUBLE NOT NULL,
  TICKSTEP DOUBLE NOT NULL,
  DEFAULTSPREAD DOUBLE DEFAULT 0,
  COMMISSIONS TEXT,
  DATATYPE INT NOT NULL,
  EXCHANGE VARCHAR(50),
  COUNTRY VARCHAR(50),
  SECTOR VARCHAR(100),
  DEFAULTSLIPPAGE DOUBLE DEFAULT 0,
  SWAP TEXT DEFAULT NULL,
  ORDERSIZEMULTIPLIER DOUBLE DEFAULT 1,
  ORDERSIZESTEP DOUBLE DEFAULT 0,
  BROKER_ID INT DEFAULT -1,
  MIN_DISTANCE DOUBLE DEFAULT 0.0,
  COT VARCHAR(100) DEFAULT NULL
)
```

Observed rows — note that `POINTVALUE` is per *point*, not per pip, and differs
between FX and JPY pairs:

| Instrument | PointValue | TickSize | TickStep | DefaultSpread |
| --- | ---: | ---: | ---: | ---: |
| EURUSD | 100000.0 | 0.0001 | 0.00001 | 2.0 |
| USDJPY | 1000.0 | 0.01 | 0.001 | 3.0 |

### `DATA`

One row per imported series: `CONNECTION`, `SYMBOL`, `INSTRUMENT`, `TIMEFRAME`,
`TIMEZONE`, `FILENAME`, `DATEFROM`/`DATETO` (epoch ms), `DATATYPE`, `ROWS`,
`DECIMALS`, `SOURCE`, `SECONDS_RECORDS`, `REMOVE_WEEKENDS`, `BASKET_ID`,
`BROKER_ID`. `SOURCEDATA_ID` links a resampled series to its base series —
SQX stores each timeframe separately rather than resampling on the fly.

### `SESSIONS` / `ELEMENTS`

A session is `(SESSION, BROKER_ID)`; each `ELEMENTS` row is
`(SESSION, DAYFROM, TIMEFROM, DAYTO, TIMETO, EOD)`. This is what the
`SessionOption` task setting references (e.g. `No Session`, or
`XAUUSD_dukascopy` seen in the GOLD project's `MarketOpenSession`).

Stock/futures universes live in `data_stock.h2.db` / `data_futures.h2.db`
(H2, not SQLite) and are out of scope for parity until the Stockpicker module
is ported.

## Databanks (results)

Per project, in `user/projects/<name>/`; contents are exposed through
`sqcli -databank action=list|export` rather than a documented file format.
Exports (CSV/XLSX) are the parity bridge: one row per strategy, one column per
databank column (`docs/sqx-parity/01-settings-schema.md` lists the columns).

## Mapping to this repository

| SQX | Here | Gap |
| --- | --- | --- |
| `INSTRUMENTS.POINTVALUE/TICKSIZE/DEFAULTSPREAD` | `instruments` table (`src/sqx/instruments.py`): contract size, pip/tick size, digits, quote currency, conversion mode, cost defaults. Inferred on import, editable in Data | **implemented**; `engine.run_backtest` no longer assumes 100 000 units and FX suffix pips. Swap and per-side commission defaults are stored but swap is not modelled (v1 has no swap) |
| `DATA` (one row per series) | `symbols` + `bar_cache` (DuckDB) + `data/parquet/<SYM>/<tf>.parquet` | our resampling is on demand; harmless, but date ranges must be compared per timeframe |
| `SESSIONS`/`ELEMENTS` | `spec["session"]` (hours/weekdays in the config) | SQX sessions are named, per-broker and weekday-aware |
| databank rows | `strategies` + `bank_strategies` tables | ours is one flat table per run/bank, no per-column views |
| `.cfx` project | none | Stage 5 (`src/sqx/cfx.py`) |

### Recommendation for Stage 4

Implemented: an `instruments` table (symbol, contract size, pip/tick size,
digits, min lot/step, quote currency, conversion mode/rate, cost defaults) is
inferred on import and editable from the Data page. `engine.run_backtest` and
the EA export take contract economics from it instead of the `100000` literal;
`quote`, `inverse_price` (JPY quote on a USD account) and `static` conversions
are supported. Parity fixtures are now meaningful for non-FX symbols (gold,
indices) as well. Swap remains unmodelled, as in v1.
