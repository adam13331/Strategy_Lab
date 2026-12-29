<div align="center">

# Strategy Lab

**A local, self-hosted strategy research lab in the spirit of StrategyQuant X.**

Import M1 data → generate rule-based strategies → gate them in-sample → stress them → bank the survivors → compose a portfolio → export an EA for MetaTrader 5.

![Python](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![DuckDB](https://img.shields.io/badge/DuckDB-FFF000?logo=duckdb&logoColor=black)

[Overview](#overview) · [Data](#data) · [Generate](#generate) · [Runs](#runs) · [Validate](#validate) · [Portfolio](#portfolio) · [Library](#library) · [Quick start](#quick-start) · [Execution model](#execution-model) · [Robustness](#robustness-pipeline) · [MetaTrader 5](#metatrader-5) · [CLI](#cli) · [API](#http-api) · [Layout](#project-layout)

</div>

## Overview

One FastAPI + DuckDB engine and a React workbench on `127.0.0.1:8000`. No cloud, no accounts, no telemetry.

![Overview](docs/screenshots/overview.png)

- **Pipeline, not a pile of scripts** — Ingest → Generate → Validate → Bank → Compose, each a page in the sidebar.
- **Every rejection is counted** — the funnel shows *why* 314k tested ideas produced 133 survivors.
- **One machine, one process** — one writable DuckDB store; the UI keeps reading while a run writes.

## Data

![Data](docs/screenshots/data.png)

- **CSV ingest** — scans `data/raw/`, detects the symbol from the filename, imports each M1 file, reports invalid rows, duplicate timestamps, gaps > 1 min and > 1 day, and bars per year.
- **Timeframes** — resample M1 to `M5 · M15 · M30 · H1 · H4 · D1`; signals use any of them, fills always use M1.
- **Instrument economics** — contract size, pip size, tick size, digits, quote/account currency, `quote` / `inverse_price` / `static` conversion, commission per lot, default spread. These drive the engine's money maths and the exported EA.
- **Format** — CSV header `Date,Time,Open,High,Low,Close,Volume` (e.g. `20150101,220000,119.800,119.810,119.795,119.805,12`); dates are UTC, the expected week opens Sunday 22:00 and closes Friday 22:00. The inferred source timezone is shown next to the assumed one.

## Generate

![Generate](docs/screenshots/generate-setup.png)

- **Five tabs** — Setup, Execution, Rules, Acceptance, Indicators, with a preflight that reports indicator variants and a rough duration before anything starts.
- **Templates** — save the whole config by name, load it, delete it. Stored server-side in `data/generation_templates.json`, so a restarted server still lists it.
- **Quality presets** — **Few / Normal / Too much** next to the accepted target. One click sets the IS gates, the OOS/IS decay ratios and the builder cross-checks together; the target count is left alone, and every value stays editable in Acceptance.
- **Holdout split** — OOS share slider, no-trade purge gap, OOS `report only` or `enforced`.
- **Rule shape** — 1–6 entry conditions per side, optional exit conditions, opposite-signal policy, SL/TP as fixed pips or ATR, optional ATR trailing, max bars, cooldown.
- **Execution** — market, limit or stop entries; up to 3 pending orders per signal with OCO; fixed-pip or ATR distance and expiry; sizing by fixed lot or risk %; spread, slippage, commission; session hours and traded days.

![Indicators](docs/screenshots/indicators.png)

- **47 indicators** — exactly the StrategyQuant MT5 custom-indicator set, grouped by Trend / Volatility / Momentum / Volume / Price Action. Per-indicator enable switch and a numeric parameter grid (min · max · step) per parameter; the preflight adds up the variants and estimates the cost before the search starts.

## Runs

![Runs](docs/screenshots/runs.png)

- **Live run** — progress against the target, tested count, throughput, elapsed time, IS/OOS split rail, funnel with per-reason bars. The accepted list refreshes silently every 2.5 s while the run is producing.
- **Filter from the header** — every IS and OOS metric column (Sharpe, return/DD, profit factor, trades) carries a caret that opens its own min/max range. The IS and OOS ranges are independent, an empty bound means no limit on that side, and a `Clear filters` button removes them all at once.
- **Sort, search and page** — click a column label to sort on that column (click again to flip the order); 50 rows per page; text match on id, symbol or side; correlation column and score.
- **Stop and resume** — a stopped, failed or interrupted run keeps its accepted strategies and its tested-spec history. **Resume run** continues under the same `run_id`, restores attempts/accepted/target/elapsed, skips everything already tested and rebuilds the final bank.

![Strategy detail](docs/screenshots/strategy-detail.png)

![Equity and trades](docs/screenshots/equity-trades.png)

- **Rules** — long/short entries, **separate long and short exits**, SL/TP/trailing, opposite-signal policy, order plan, max bars.
- **Metrics side by side** — IS used for selection, OOS never used; trades, net return, max DD, R/DD, Sharpe, stagnation, profit factor, win rate, average trade.
- **Equity** — daily mark-to-market with the IS/OOS boundary marked; 500 trades listed with exit reason (stop, target, trailing, exit signal, opposite signal, session end, max bars, OOS split).
- **Export** — strategy JSON, or a ready MQ5 EA. **Stress** hands this one strategy to the validation pipeline.

## Validate

![Validate](docs/screenshots/validate.png)

- **Per-strategy or per-run** — test a whole run's accepted set, or tick individual strategies (also reachable from a run or the library). Progress streams live over SSE and any run can be stopped.
- **Ten stages, five on by default** — parameter sensitivity, price & cost sensitivity, trade shuffling, Monte Carlo price permutation, cross-market validation; plus optional skip-trades, block randomization, degrade execution, random start bar and spread/slippage retests.
- **Verdicts** — per strategy and per stage, first failure rejects, later stages recorded as not run. Survivors are written to a **new bank**; the source run is never modified.
- **Tabs** — Pipeline (stage configuration with target scenario count), Stress runs (history), Strategy verdicts (survivors first, "Failed at" column).

## Portfolio

![Portfolio](docs/screenshots/portfolio.png)

- **Built from MT5 reports** — upload MT5 backtest reports (HTML), each becomes a portfolio candidate with its monthly P&L.
- **Three profiles** — Personal account (Sharpe, Sortino, Calmar, drawdown, underwater time), Prop firm (FTMO-style stage 1 / stage 2 / funded simulation with daily and overall loss limits, best-day consistency), Darwinex DARWIN (6.5% monthly VaR, risk stability, 6-month momentum, track record). Every threshold is editable.
- **Constraints** — max pairwise correlation, min/max strategies; excluded strategies say why.
- **Results** — monthly return heatmap, correlation matrix, composed metrics, prop-firm stage pass rates, and EA export for the composed portfolio.

## Library

- **Banks** are the output: generation banks, stress-survivor banks, retests, and a hall of fame for hand-picked strategies.
- **Sort and filter** a bank by score/Sharpe/R/DD/net return/profit factor/win rate/drawdown/trades, on IS or OOS, with min-trades and min-Sharpe cut-offs; robustness medians and 5th percentiles are shown per strategy.
- **Retest a bank** — re-run the stored specs unchanged on another symbol/timeframe or with multiplied spread, slippage and commission; results land in a separate retest bank.
- **New strategy from JSON** — edit a spec, backtest it, then store it in the selected bank (or the hall of fame).
- **Export** — MQ5 EA or JSON per strategy, delete a bank, import a strategy JSON.

## Settings

![Settings](docs/screenshots/settings.png)

- **Memory budget** — automatic, or a fixed MB ceiling (the indicator cache gets ~35% of it), with presets for half and 75% of physical RAM.
- **Performance profile** — low memory / balanced / high throughput; explicit worker threads.
- **Cache** — entries, bytes in use, budget, clear now, and clear-after-run.
- **Databanks** — count across all groups, with a delete-everything action.

## Quick start

Requires Python 3.12+ with [uv](https://docs.astral.sh/uv/), and Node with npm for the UI.

```bash
uv sync                                   # backend + CLI
cd web && npm install && npm run build && cd ..

uv run sqx data import "USDJPY-M1-No Session.csv"
uv run sqx data resample USDJPY --timeframes M5,M15,M30,H1,H4,D1

uv run sqx serve                          # http://127.0.0.1:8000
```

For UI development keep `uv run sqx serve` running and start `npm run dev` in `web/` — Vite proxies `/api` to port 8000.

## Execution model

1. **Sample** direction, 1–N entry conditions per side, optional indicator exits, opposite-signal policy, SL/TP policy, trailing, max bars and cooldown from a coarse parameter grid (≤6 stops per numeric parameter, so results stay cacheable).
2. **Place orders** — market fills at the next M1 open; limit/stop become pending orders at a sampled fixed-pip or ATR distance, expiring after a sampled number of bars, several per signal with OCO.
3. **Walk M1** bar by bar; stop loss is checked before take profit inside a bar (conservative).
4. **Gate** the time-split IS region, then apply the OOS/IS decay ratios and the builder cross-checks (later start bar, multiplied costs, skipped trades).
5. **De-duplicate** structurally; record each survivor's maximum IS daily-return correlation to the accepted bank.
6. **Persist** strategy, metrics, daily equity and trades — then the loop continues until the target or Stop. There is no attempt cap.

## Robustness pipeline

Five stages run in order; the first failure rejects the strategy. Five further retests are off by default.

| # | Stage | What it does |
| --- | --- | --- |
| 1 | Parameter sensitivity | perturbs indicator, ATR, fixed-pip and trade-length parameters ±10–20%; bounded Sharpe/PF drop, ≥80% of variants profitable |
| 2 | Price & cost sensitivity | Gaussian H/L/C noise, then 2–3× baseline slippage and commission, must stay profitable |
| 3 | Trade shuffling | reshuffles trade returns; p95/p99 drawdown must stay within a multiple of the historical drawdown |
| 4 | Monte Carlo price permutation | block-bootstrap or GARCH(1,1) synthetic M1 paths; a share of them must be profitable |
| 5 | Cross-market validation | unchanged rules on alternate instruments; average profit factor above one |
| + | Skip trades · Block randomization · Degrade execution · Random start bar · Spread & slippage | the StrategyQuant cross-checks, each individually enabled |

Defaults are editable on the **Validate** page, through `POST /api/stress`, or with `sqx stress`.

## MetaTrader 5

- Compile an exported EA with MetaEditor and run the strategy tester from the app; the launch is asynchronous (`launch_id`, polled every second).
- Read the tester report and journal back into the app.
- Compare the MT5 trade list against ours trade by trade (`src/sqx/parity.py`, `tools/mt5_parity.py`): matched / missing / extra trades, side flips, entry and exit time and price drift in pips.
- Exported EAs attach the ported indicators with `iCustom` (handle name = indicator id, inputs in MQL5 order). The **Indicator pack** download zips one self-contained `SQX_Indicators` folder with all 54 `.mq5` sources (SQX ports plus MT5 built-ins). Paste that folder into `MQL5/Indicators` and compile the files; EAs find the indicators in that folder, at the Indicators root, or in the folder detected from the MT5 data folder. Sources live in `data/sq_source/`.

Trade-level parity is the acceptance criterion for any execution change: a difference is only "fixed" when the two trade lists agree.

## SQX parity

- **`src/sqx/metrics.py`** — SQX `DatabankColumn` definitions (ProfitFactor, SQN, SQN Score, Stability, Ret/DD, Calmar, Ulcer, Recovery, R-expectancy, Exposure, Symmetry, Stagnation, …), including SQX's rounding and its rule that dependent metrics read rounded values.
- **Indicators** — all 47 ports are verified bit-identical (tolerance `1e-9`) against recorded SQX outputs: `python data/verify_goldens.py`.
- **`tools/sqx_oracle.py`** — drives an installed `sqcli` (databank/order export, project run) and aligns an export against one of our banks. Needs a licensed `SQX_HOME`; the ports, the metric port, the goldens and the test suite do not.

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

`src/sqx/api.py` serves the API (70 route handlers); the built UI is mounted from `web/dist` at `/`.

| Area | Endpoints |
| --- | --- |
| Health & settings | `GET /api/health`, `GET/POST /api/settings`, `POST /api/settings/clear-cache`, `POST /api/settings/clear-banks` |
| Data & instruments | `GET /api/symbols`, `/api/instruments`, `PUT /api/instruments/{symbol}`, `GET /api/data/quality`, `/api/data/files`, `POST /api/data/import`, `/api/data/resample` |
| Indicators | `GET /api/indicators`, `GET /api/indicators/export` (indicator pack) |
| Generation | `GET /api/config/default`, `GET/POST /api/generation-templates`, `DELETE /api/generation-templates/{name}`, `POST /api/preflight`, `POST /api/runs`, `GET /api/runs[/active|/{id}]`, `POST /api/runs/{id}/stop`, `POST /api/runs/{id}/resume` |
| Strategies | `GET /api/strategies[/{id}]` + `/equity`, `/trades`, `/export`, `/export-ea`, `POST /api/strategies/import`, `/validate`, `/manual`, `/{id}/optimize`, `/{id}/optimization-profile`, `/{id}/whatif`, `POST /api/retest` |
| Banks | `GET /api/banks`, `/api/banks/{id}`, strategies/equity/trades/export-ea, `DELETE /api/banks/{id}`, `POST /api/banks/clear`, `/api/banks/hall-of-fame/add` |
| Stress | `GET /api/stress/defaults`, `POST /api/stress`, `GET /api/stress[/{id}]`, `POST /api/stress/{id}/stop`, `GET /api/stress/{id}/events` (SSE) |
| Validation | `POST /api/validation/revalidate`, `GET /api/validation/revalidations`, `POST /api/validation/walk-forward` |
| Portfolio | `GET /api/portfolio/profiles`, `/api/portfolio/mt5/strategies`, `POST /api/portfolio/mt5/upload`, `/compose`, `/compose-mt5`, `/export-ea`, `DELETE /api/portfolio/mt5/strategies/{id}` |
| MetaTrader 5 | `POST /api/mt5/check`, `/build`, `/build-portfolio`, `/tester`, `/compare`; `GET /api/mt5/tester/{launch_id}` |

### Request semantics worth knowing

- **Push, don't poll, except where it matters.** Stress runs stream over SSE; run progress and the accepted list poll every 2.5 s while the run is live, silently (no spinner or error flash).
- **Resume is a continuation, not a replay.** `/api/runs/{id}/resume` accepts `stopped`, `failed` and `interrupted` runs, restores state from the store and skips every spec hash already tested — so attempts and accepted strategies carry over rather than being recomputed.
- **Replacing banks is opt-in.** `POST /api/runs` and `POST /api/stress` take `clear_banks` (default `false`); the UI shows what would be deleted next to the switch.
- **Reads do not block writes.** One writer behind a lock, every thread with its own DuckDB cursor, rows decoded straight into dicts.
- **Bank groups have one name.** `group` (`initial_generation`, `stress_testing`, `hall_of_fame`) is the only key.
- **Request types are generated.** `tools/gen_api_types.py` writes `web/src/api-types.ts` from the FastAPI schema.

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
| Return correlation | Pearson ≥ 0.95, enforced by portfolio composition |
| Parameter grid | ≤6 stops per numeric indicator parameter |
| IS gates | ≥20 trades, Sharpe ≥0.1, return/DD ≥0.2, stagnation ≤1500 d |
| OOS gates | ≥10 trades, Sharpe ≥0.05, return/DD ≥0.1, stagnation ≤1700 d |

All of these are editable in the UI; `configs/default.json` is a complete example config accepted by `sqx run`.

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
  runner.py         background run loop, resume, funnel, de-duplication
  metrics.py        SQX-compatible metric registry (DatabankColumn port)
  stress/           pipeline: config, tools, prices, stages, optional retests
  stress_runner.py  background orchestration and survivor banking
  validation.py     IS/OOS validation records
  revalidate.py     re-running strategies and banks on fresh data
  wfo.py            walk-forward optimisation
  whatif.py         single-strategy parameter sweeps
  retest.py         re-running a bank on another market or costlier execution
  portfolio.py      composition, weights, correlation, prop-firm simulation
  profiles.py       personal / prop firm / Darwinex rule sets
  templates.py      server-side generation templates
  schemas.py        pydantic request bodies for the HTTP API
  runtime.py        runtime and cache settings (data/runtime.json)
  mql5_ea.py        exported Expert Advisor (with trade journal)
  mt5/              terminal check, Wine paths, compile, report, tester
  parity.py         trade-level comparison (MT5 and SQX exports)
  api.py            FastAPI routes (SSE for stress)
  cli.py            Typer commands
web/                React + Vite UI (pages/<Name>/ = container + panels),
                    api-types.ts generated from the FastAPI schema
rust/sqx_core/      optional PyO3 helpers (best_correlation); numba otherwise
rust/sqx-gen/       batch-generator experiment, not wired into the app
tools/              mt5_parity.py, parity_fixtures.py, sqx_oracle.py, gen_api_types.py
bench/              speedtests, Rust port plan/report, oracle fixtures
data/               raw CSVs, parquet bars, results, sqx.duckdb (git-ignored)
docs/screenshots/   the images in this README
```

## Documentation

| Document | What it covers |
| --- | --- |
| [`MAP.md`](MAP.md) | where everything lives; module-by-module ownership |
| [`docs/FAIL-FAST-AUDIT.md`](docs/FAIL-FAST-AUDIT.md) | the ranked speed programme (A1–A7) with measured status |
| [`docs/EXECUTION-SEMANTICS.md`](docs/EXECUTION-SEMANTICS.md) | normative fill/stop/modelling rules |
| [`docs/sqx-parity/`](docs/sqx-parity/00-inventory.md) | SQX 145 evidence base: inventory, settings, plugins, data model |
| [`docs/SPEED-AND-MT5-PARITY-PLAN.md`](docs/SPEED-AND-MT5-PARITY-PLAN.md) | performance and parity programme |
| [`docs/rewrite-plan.md`](docs/rewrite-plan.md) | moving the hot path to Rust |

## Tests

```bash
uv run pytest -q
```

Covers the engine (fills, gates, pending orders, execution grid), all 47 indicator ports with their cost ceiling, resampling, the sampler, stress records, the store, parity comparison, walk-forward, what-if and the SQX metric ports.

> DuckDB is opened in single-writer mode. Stop `sqx serve` before running the tests or a second CLI process against the same database.

## Notes and limits

- Single-process engine with a bounded thread pool; roughly 4–6 attempts/s on a 4-thread laptop at H4 with a warm indicator cache, about 270 ms per cold attempt (see `bench/results/latest.md`).
- Correlation is measured on IS daily returns only — OOS is never used for selection.
- Walk-forward and what-if sweeps are single-strategy tools available through the CLI and API; the generation loop is unchanged by them.
- The SQX oracle needs a licensed StrategyQuant X installation; everything else works without it.
- No `LICENSE` file is present in this repository. Ported SQX snippets keep their original headers and licence text — see [`docs/sqx-parity/04-open-questions.md`](docs/sqx-parity/04-open-questions.md).
