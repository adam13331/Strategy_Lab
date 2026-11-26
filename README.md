<div align="center">

# Strategy Lab

**A local, self-hosted strategy research lab in the spirit of StrategyQuant X.**

Generate rule-based strategies → gate them in-sample/out-of-sample → stress them for robustness → compose a portfolio → take it to MetaTrader 5.

![Python](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![DuckDB](https://img.shields.io/badge/DuckDB-FFF000?logo=duckdb&logoColor=black)

[Overview](#overview) · [Indicators](#indicators) · [Quick start](#quick-start) · [How a run works](#how-a-run-works) · [Robustness](#robustness-pipeline) · [MetaTrader 5](#metatrader-5) · [SQX parity](#sqx-parity) · [API](#http-api) · [Layout](#project-layout) · [Docs](#documentation)

</div>

## Overview

SQX Strategy Lab ingests broker M1 CSVs, generates rule-based strategies from a
configurable indicator pool, and backtests every fill on the original 1-minute
bars. Candidates are split by time into in-sample and out-of-sample segments,
gated independently on both, de-duplicated structurally, and only then persisted
as results.

Everything runs on one machine: FastAPI + DuckDB + Parquet on the backend, a
React UI, no cloud, no accounts.

- **Execution-first backtests** — signals on any timeframe, fills on M1 with
  spread, slippage, commission, pending/OCO orders and ATR or fixed-pip stops.
- **Search with a funnel, not a wishlist** — every rejected attempt is counted
  with its reason, so a run reports *why* strategies fail. Speed is treated as
  a feature: see [`docs/FAIL-FAST-AUDIT.md`](docs/FAIL-FAST-AUDIT.md).
- **Robustness before promotion** — a five-stage stress pipeline, then optional
  MetaTrader 5 re-testing with trade-level parity.
- **Measured against StrategyQuant X** — its indicator sources, databank metric
  definitions and a conformance oracle live in this repo rather than being
  assumed correct.

## Indicators

The indicator pool is exactly the bar-based custom indicator set of
StrategyQuant X (`custom_indicators/MetaTrader5/Indicators`): 47 indicators, one
`iCustom` id per `.mq5` file name, so a strategy spec, the engine and an exported
EA all name the same thing.

- **Ports** — `src/sqx/mt5_indicators.py` keeps MQL5 input order and buffer names
  for each indicator; every per-bar loop is a numba kernel in
  `src/sqx/sq_kernels.py` (`cache=True, nogil=True`).
- **Parity** — all 47 are verified bit-identical (tolerance `1e-9`) against
  recorded SQX outputs with `python data/verify_goldens.py`.
- **Excluded** — `SqCOT` and `CommercialsIndex` read COT CSVs through
  `SqCOTReader.mqh`, so they are not bar-only and are not part of the pool. No
  hand-written or built-in MT5 indicators are available: the catalogue is the
  only source of conditions.

## Quick start

Requires Python 3.12+ with [uv](https://docs.astral.sh/uv/), and Node with npm for the UI.

```bash
uv sync                                   # backend + CLI
cd web && npm install && npm run build && cd ..

# put broker CSVs in data/raw/ (symbol is detected from the filename)
uv run sqx data import "USDJPY-M1-No Session.csv"
uv run sqx data resample USDJPY --timeframes M5,M15,M30,H1,H4,D1

uv run sqx serve                          # http://127.0.0.1:8000
```

For UI development, keep `uv run sqx serve` running and start `npm run dev` in
`web/` — Vite proxies `/api` to port 8000.

## How a run works

1. **Sample** a strategy: direction, 1–N entry conditions per side, optional
   indicator exits, opposite-signal policy, SL/TP policy (fixed pips or ATR),
   optional ATR trailing, max bars in trade, cooldown. Parameters are drawn from
   a coarse grid (at most six stops per numeric parameter), so the same
   indicator settings are revisited and their results stay cacheable.
2. **Place orders.** Market entries fill at the next M1 open; limit and stop
   entries become pending orders at a sampled fixed-pip or ATR distance and
   expire after a sampled number of bars. Several pending orders may be placed
   for one signal (OCO: first fill cancels the rest).
3. **Map signals.** Indicators are computed on the chosen timeframe, mapped to
   M1, and filled at the next M1 open or when a pending order triggers.
4. **Walk M1.** SL/TP/trailing are evaluated bar by bar; stop loss is checked
   before take profit inside one bar (conservative).
5. **Gate.** History is split by time (default 40% OOS, purge bar before the
   boundary) and IS/OOS gates are applied independently.
6. **De-duplicate.** Exact structural duplicates are dropped. Each survivor's
   maximum IS daily-return correlation to the accepted bank is recorded
   (`correlation_max`, `nearest_id`); the correlation limit itself is enforced
   when composing a portfolio.
7. **Persist** the strategy, metrics, daily equity and trades.

The loop has no attempt cap: it runs until the accepted target is reached or you
stop it.

## Defaults

| Setting | Default |
| --- | --- |
| Timeframe | H4 signals, M1 execution |
| Direction | both |
| Sizing | fixed lot 0.10 (or risk % per trade) |
| Balance / leverage | 10,000 / 30× |
| Spread / slippage | 0.3 pips round-turn / 0 |
| Entry orders | market, limit, stop (up to 2 pending per signal) |
| Session | Mon–Fri, 00–23 UTC, close at end |
| OOS share | 40% |
| Accepted target | 200 |
| Structural de-dupe | always |
| Return correlation | Pearson ≥ 0.95, filter used by portfolio composition |
| Parameter grid | ≤6 stops per numeric indicator parameter |
| IS gates | ≥20 trades, Sharpe ≥0.1, return/DD ≥0.2, stagnation ≤1500 d |
| OOS gates | ≥10 trades, Sharpe ≥0.05, return/DD ≥0.1, stagnation ≤1700 d |

All of these are editable in the UI; `configs/default.json` is a complete example
config accepted by `sqx run`.

## Robustness pipeline

Accepted strategies can be promoted through five stages, run in order — the
first failure rejects the strategy:

| # | Stage | What it does |
| --- | --- | --- |
| 1 | Parameter sensitivity (15–50 rounds) | perturbs indicator, ATR, fixed-pip and trade-length parameters ±10–20%; median Sharpe and profit factor may drop no more than the tolerance, ≥80% of variants must stay profitable |
| 2 | Price & cost sensitivity (1–50 rounds) | 0.05–0.1% Gaussian noise on H/L/C (Sharpe drop ≤25%), then 2–3× baseline slippage and commission (must stay profitable) |
| 3 | Trade shuffling (1,000–5,000 rounds) | permutes trade returns; 95th/99th percentile drawdown must stay within 1.5–2× the historical drawdown |
| 4 | Monte Carlo price permutation (500–1,000 rounds) | block-bootstrap or GARCH(1,1) synthetic M1 paths; 70–80% must be profitable |
| 5 | Cross-market validation | unchanged rules on alternate imported instruments; average profit factor above one |

Survivors are written to a new strategy bank. Defaults are editable on the
**Stress test** page, through `/api/stress`, or with `sqx stress`.

The pipeline also runs on a single strategy: open a run or a bank, pick a
strategy and send it to **Stress** (its own bank is created, the source run is
left untouched). **Validate** re-runs one strategy or a whole bank on fresh
data through `POST /api/validation/revalidate`.

## MetaTrader 5

The MT5 bridge closes the loop between this engine and the platform you would
trade on:

- compile an exported EA with MetaEditor and run the strategy tester;
- read the tester's report and journal back into the app;
- compare the MT5 trade list against ours trade-by-trade
  (`tools/mt5_parity.py`, `src/sqx/parity.py`) and report matched / missing /
  extra trades, side flips, and entry/exit time and price drift in pips.

Exported EAs attach the ported indicators with `iCustom` (handle name =
indicator id, inputs in MQL5 order), so the EA reads the indicators installed
from the StrategyQuant package and this engine computes the same numbers. The
indicator sources are not redistributed.

Trade-level parity is the acceptance criterion for any execution change: a
backtest difference is only "fixed" when the two trade lists agree.

## SQX parity

This lab is measured against StrategyQuant X 145 rather than assumed correct.

- **`src/sqx/metrics.py`** — the SQX `DatabankColumn` definitions (ProfitFactor,
  SQN, SQN Score, Stability, Ret/DD, Calmar, Ulcer, Recovery, R-expectancy,
  Exposure, Symmetry, Stagnation, …) computed from a trade list and the data
  window, including SQX's own rounding and its rule that dependent metrics read
  *rounded* values. `compute()` returns SQX column ids; `legacy()` maps them onto
  the nine keys the engine already stores.
- **`tools/sqx_oracle.py`** — drives an installed `sqcli` (databank export, order
  export, source generation, project run) and aligns an export against one of
  our banks through `parity.compare_trades`. Fixture descriptors live in
  `bench/sqx-oracle/`.

```bash
uv run python tools/sqx_oracle.py projects            # what the projects contain
uv run python tools/sqx_oracle.py --dry-run databank --project "<name>" \
    --name Results --out /tmp/results.csv
uv run python tools/sqx_oracle.py compare --orders /tmp/orders.csv \
    --bank <bank_id> --strategy <strategy_id> --symbol XAUUSD --pip-size 0.1
```

The oracle needs a licensed installation (`SQX_HOME`); the indicator ports, the
metric port and their goldens do not.

## CLI

```bash
uv run sqx data import <csv> [--symbol SYM]
uv run sqx data resample <symbol> --timeframes M5,H1,H4
uv run sqx data list
uv run sqx defaults configs/default.json
uv run sqx run configs/default.json
uv run sqx stress <run_id> [--parameter-rounds 30] [--shuffle-rounds 2000] [--mc-rounds 500]
uv run sqx whatif <strategy_id> [--bank-id B] [--max-per-day N]
uv run sqx walkforward <strategy_id> [--is-days 252] [--oos-days 63] [--candidates 8]
uv run sqx revalidate <bank_id> [--limit N] [--no-quick-checks]
uv run sqx serve [--host 127.0.0.1] [--port 8000] [--reload]
```

## HTTP API

`src/sqx/api.py` serves the API (52 route handlers); the built UI is mounted
from `web/dist` at `/`. The main groups:

| Area | Endpoints |
| --- | --- |
| Health & settings | `GET /api/health`, `GET/POST /api/settings`, `POST /api/settings/clear-cache`, `POST /api/settings/clear-banks` |
| Data | `GET /api/symbols`, `GET /api/data/quality`, `GET /api/data/files`, `POST /api/data/import`, `POST /api/data/resample` |
| Indicators | `GET /api/indicators` (catalogue + defaults) |
| Generation | `POST /api/preflight`, `POST /api/runs`, `GET /api/runs[/{id}]`, `POST /api/runs/{id}/stop` |
| Strategies | `GET /api/strategies[/{id}]`, `/equity`, `/trades`, `/export`, `/export-ea`, `POST /api/strategies/import` |
| Banks | `GET /api/banks`, `/api/banks/{id}`, strategies/equity/trades/export-ea, `DELETE /api/banks/{id}`, `POST /api/banks/clear` |
| Stress | `GET /api/stress/defaults`, `POST /api/stress`, `GET /api/stress[/{id}]`, `POST /api/stress/{id}/stop`, `GET /api/stress/{id}/events` (SSE) |
| Validation | `POST /api/validation/revalidate`, `GET /api/validation/revalidations`, `POST /api/validation/walk-forward`, `POST /api/strategies/{id}/whatif` |
| Portfolio | `GET /api/portfolio/profiles`, `POST /api/portfolio/compose`, `POST /api/portfolio/export-ea` |
| MetaTrader 5 | `POST /api/mt5/check`, `/build`, `/build-portfolio`, `/tester`, `/compare`; `GET /api/mt5/tester/{launch_id}` |

### Request semantics worth knowing

- **Replacing banks is opt-in.** `POST /api/runs` and `POST /api/stress` take
  `clear_banks` (default `false`); the UI shows what it would delete next to the
  switch, and the stress response reports `deleted_banks`.
- **Tester launches are asynchronous.** `POST /api/mt5/tester` returns a
  `launch_id` immediately; poll `GET /api/mt5/tester/{launch_id}` for
  `starting → running | failed | exited` (the UI does this every second).
- **Reads do not block writes.** The store keeps one writer behind a lock, and
  every thread reads through its own DuckDB cursor, so the UI stays responsive
  while a run inserts. Rows are decoded straight into dicts.
- **Bank groups have one name.** `group` (`initial_generation`,
  `stress_testing`, `hall_of_fame`) is the only key; the old `bank_type`,
  `category` and `kind` aliases are gone.
- **Request types are generated.** `tools/gen_api_types.py` writes
  `web/src/api-types.ts` from the FastAPI schema, and the pages annotate their
  request bodies with it.

## Data format

CSV with header `Date,Time,Open,High,Low,Close,Volume`, for example
`20150101,220000,119.800,119.810,119.795,119.805,12`. Dates are treated as UTC;
the expected trading week opens Sunday 22:00 and closes Friday 22:00.

## Project layout

```
src/sqx/
  settings.py       paths, timeframe map, pip helpers
  store.py          DuckDB schema and read/write helpers (single writer)
  data.py           CSV import, quality report, resampling
  indicators.py     catalogue, probe costs, cost ceiling
  mt5_indicators.py 47 StrategyQuant MT5 ports (bar-for-bar; EAs call iCustom)
  sq_kernels.py     numba kernels for every per-bar loop
  strategy.py       Pydantic config, sampler, structural hash, rule text
  engine.py         context loading, M1 simulation, metrics, gates, mask cache
  runner.py         background run loop, funnel, de-duplication, persistence
  metrics.py        SQX-compatible metric registry (DatabankColumn port)
  stress/           five-stage pipeline: config, tools, prices, stages, pipeline
  stress_runner.py  background orchestration and survivor banking
  validation.py     IS/OOS validation records
  revalidate.py     re-running strategies and banks on fresh data
  wfo.py            walk-forward optimisation
  whatif.py         single-strategy parameter sweeps
  portfolio.py      portfolio composition, weights, challenge simulation
  profiles.py       acceptance profiles and criteria evaluation
  schemas.py        pydantic request bodies for the HTTP API
  runtime.py        runtime and cache settings (data/runtime.json)
  mql5_ea.py        exported Expert Advisor (with trade journal)
  mt5/              MT5 bridge: terminal check, Wine paths, compile, report, tester
  parity.py         trade-level comparison (MT5 and SQX exports)
  api.py            FastAPI routes (SSE for stress only)
  cli.py            Typer commands
web/                React + Vite UI (pages/<Name>/ = container + panels)
                    api-types.ts = generated from the FastAPI schema,
                    components.tsx = widgets and DataTable
rust/sqx_core/      optional PyO3 helpers (best_correlation); numba otherwise
rust/sqx-gen/       batch-generator experiment, not wired into the app
tests/              pytest suite
tools/              mt5_parity.py, parity_fixtures.py, sqx_oracle.py, gen_api_types.py
bench/              speedtests, Rust port plan/report, oracle fixtures
data/               raw CSVs, parquet bars, results, sqx.duckdb (git-ignored)
```

## Documentation

| Document | What it covers |
| --- | --- |
| [`MAP.md`](MAP.md) | where everything lives; module-by-module ownership |
| [`docs/FAIL-FAST-AUDIT.md`](docs/FAIL-FAST-AUDIT.md) | the ranked speed programme (A1–A7) with measured status |
| [`docs/PHASE1_PLAN.md`](docs/PHASE1_PLAN.md) | original design notes |
| [`docs/EXECUTION-SEMANTICS.md`](docs/EXECUTION-SEMANTICS.md) | normative fill/stop/modelling rules |
| [`docs/sqx-parity/`](docs/sqx-parity/00-inventory.md) | SQX 145 evidence base: inventory, settings, plugins, data model, open questions |
| [`docs/SPEED-AND-MT5-PARITY-PLAN.md`](docs/SPEED-AND-MT5-PARITY-PLAN.md) | performance and parity programme |
| [`docs/rewrite-plan.md`](docs/rewrite-plan.md) | moving the hot path to Rust |
| [`bench/RUST-PORT-REPORT.md`](bench/RUST-PORT-REPORT.md) | measured Rust port results |
| [`bench/sqx-oracle/README.md`](bench/sqx-oracle/README.md) | producing and reading SQX conformance fixtures |

## Tests

```bash
uv run pytest -q
```

The suite covers the engine (fills, gates, pending orders), all 47 indicator
ports with their cost ceiling, resampling, the sampler, stress records, the
store, parity comparison and the SQX metric ports.

> DuckDB is opened in single-writer mode. Stop `sqx serve` before running the
> tests or a second CLI process against the same database.

## Notes and limits

- Single-process engine with a bounded thread pool; a warm indicator cache runs
  at roughly 4–6 attempts/s on a 4-thread laptop at H4, cold attempts cost about
  270 ms (see `bench/results/latest.md`).
- Correlation is measured on IS daily returns only — OOS is never used for
  selection, and the limit is applied in portfolio composition.
- Result files without a `segment` column derive the split from the stored run
  config.
- Walk-forward optimisation (`wfo.py`) and what-if sweeps (`whatif.py`) are
  single-strategy tools; the generation loop itself is unchanged by them.
- The SQX oracle requires a licensed StrategyQuant X installation. The indicator
  ports, the metric port, their goldens and the whole test suite do not.
- No `LICENSE` file is present in this repository. Ported SQX snippets keep
  their original headers and licence text — see
  [`docs/sqx-parity/04-open-questions.md`](docs/sqx-parity/04-open-questions.md).
