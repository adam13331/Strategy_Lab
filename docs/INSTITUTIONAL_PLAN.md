# Institutional-grade plan

Plan to raise Strategy Lab from a strong single-user research tool to an
institutional research and portfolio platform. The plan is ordered by risk:
statistical validity first, then execution realism, then portfolio risk,
then platform and operations.

Status is tracked at the bottom of this file. Each phase has a measurable
acceptance check, so "done" means a test or a measured number, not a design
document.

## Phase 0 — Repair the baseline and guard the repository

Goal: every change starts from a green baseline.

- Fix the two failing stress tests:
  - the Monte Carlo round-range test must match the declared bounds (10..1000);
  - the cross-market pipeline test must use an alternate instrument whose
    contract size fits the synthetic price scale.
- Add CI for every push and pull request:
  - Python: `uv sync`, `uv run pytest -q`.
  - Web: `npm ci`, `npm run build` (includes TypeScript).
- Keep the CI cheap enough to run in minutes. Add Rust and indicator parity
  jobs when the CI runner can build the Rust binary and has data fixtures.

Acceptance: CI is green on the default branch and locally after this phase.

## Phase 1 — Statistical controls

Goal: stop mistaking data mining for edge.

Already started in `src/sqx/statistics.py`:

- **Combinatorial purged cross-validation (CPCV)** (`purged_cpcv_splits`):
  every split tests on a subset of contiguous blocks and removes a purge gap
  from training. This replaces one fixed holdout for model evaluation.
- **White's Reality Check** (`reality_check_p`): circular block-bootstrap test
  of the best candidate against the whole family of trials. Added to the
  robustness gate alongside PBO and Deflated Sharpe.
- **CSCV PBO** already exists and now runs with the Reality Check check.

Next in this phase:

1. **Holdout governance**: one atomic OOS holdout per generation run.
   - Add a `holdout_looks` ledger table: run id, strategy id, purpose, time.
   - Revalidation and retest use a "research" OOS slice or a new holdout, not
     the acceptance holdout.
   - Add a setting to lock the holdout after N looks and to require a new
     dataset version for another look.
2. **Generation-time statistical gate**:
   - Record the full trial count per run, including duplicates and errors.
   - Evaluate Deflated Sharpe, PBO and Reality Check on a rolling basis during
     a run, not only after banking.
   - Add a hard cap on accepted strategies per correlation cluster.
3. **CPCV evaluation mode**:
   - Add a CLI/API endpoint that scores a strategy spec across CPCV splits.
   - Report mean Sharpe, median Sharpe, share of profitable splits and the
     dispersion across splits.
4. **Seed robustness**: run a small fixed set of seeds and require the edge
   to survive all of them; add a "seed spread" metric to the strategy score.

Acceptance:
- unit tests cover CPCV splits (coverage, no overlap, purge) and Reality Check
  (no-skill null and real-edge detection);
- a strategy cannot enter a bank with a failing Reality Check when the
  robustness gate is on;
- the holdout ledger records every OOS evaluation and blocks repeated looks
  after the configured limit.

## Phase 2 — Execution and cost realism

Goal: fill assumptions survive contact with a broker.

1. **Gap-through-stop**:
   - when the bar opens through a stop level, fill at the open (plus slippage),
     not at the stop;
   - keep an explicit "MT5 1-minute tester" compatibility mode that fills at
     the stop so parity tests stay explicit about the difference.
2. **Spread and slippage series**:
   - carry per-bar spread from data into the engine and portfolio backtests;
   - fall back to an instrument spread model (session and volatility based)
     when no spread column exists;
   - record the cost model version in the strategy record.
3. **Order and fill model**:
   - limit orders respect a queue assumption (fill only when price trades
     through, or full fill on touch as a documented default);
   - partial fills, latency bars and rejection rate as explicit parameters;
   - margin and stop-out simulation at portfolio level.
4. **Tick and quote support**:
   - finish QDM tick import and derive M1 bars plus spread from ticks;
   - add quote-based fill checks for the MT5 parity path.
5. **Portfolio costs**:
   - turnover, rebalance frequency and transaction costs in portfolio tests;
   - lot rounding and free-margin checks in the portfolio EA export path.

Acceptance:
- engine and MT5 parity remain trade-identical under the chosen fill mode;
- a gap-through-stop test proves the worse fill is used when the gap mode is on;
- portfolio metrics include turnover cost and reject infeasible weights.

## Phase 3 — Portfolio risk model

Goal: portfolio weights are driven by a defensible risk model, not monthly
P&L alone.

1. **Daily correlation and covariance**:
   - compute selection correlation on daily returns (with a minimum history
     guard) and keep monthly only as a display view;
   - add Ledoit-Wolf shrinkage and a diagonal stress option.
2. **Optimizer constraints**:
   - turnover limit, max weight per strategy/family, sector/instrument caps,
     margin and leverage cap, expected shortfall constraint;
   - current p95 drawdown cap becomes a constraint in the optimizer, not only
     a post-hoc exposure scale.
3. **Tail risk**:
   - replace trade-shuffle-only p95 with block-bootstrap of the combined daily
     returns and a correlated multi-strategy shock scenario;
   - report expected shortfall and worst historical window.
4. **Benchmark and attribution**:
   - optional benchmark (cash, index, 60/40);
   - report alpha, beta, tracking error and factor exposure.
5. **Capacity**:
   - estimate capacity from average daily volume and slippage curve;
   - show estimated capacity next to each candidate.

Acceptance:
- daily correlation test replaces the 6-month Pearson test;
- optimizer cannot return a weight set that breaches the p95 drawdown,
  turnover or margin constraints;
- portfolio report includes benchmark-relative metrics and capacity.

## Phase 4 — Reproducibility and experiment registry

Goal: every stored strategy can be reproduced bit-for-bit later.

1. **Strategy provenance record**:
   - store code commit, config hash, data snapshot id, seed, engine version
     and cost-model version with every strategy and archive;
   - block promotion if provenance is missing.
2. **Immutable data snapshots**:
   - write a manifest per imported dataset (files, hash, row counts, quality);
   - reference the manifest id in runs, stress results and portfolios.
3. **Experiment registry**:
   - every attempt already persisted; extend it with the trial family id and
     the parent hypothesis/template;
   - add export/import of the registry for review.
4. **Deterministic replay**:
   - a CLI command that re-runs one strategy from its record and compares
     metrics with a tolerance.

Acceptance:
- replay of a stored strategy matches metrics and trades;
- a strategy with missing provenance cannot be exported to an EA or archived.

## Phase 5 — Live feedback and monitoring

Goal: detect decay before capital is lost.

1. **Paper trading / incubation mode**:
   - record forward signals and fills from the MT5 EA journal;
   - compare live trade distribution against the backtest envelope.
2. **Decay alarms**:
   - rolling tracking error, Sharpe decay, slippage drift, correlation drift;
   - alert in the app and by Telegram.
3. **Kill switch**:
   - a per-strategy and per-portfolio risk state that pauses new entries
     after a breach of daily loss, drawdown or model-health limits.
4. **Post-mortem workflow**:
   - attach a root cause to every paused strategy (cost, regime, data, bug).

Acceptance:
- the app shows live-vs-backtest drift for at least one paper account;
- a breach triggers the kill switch in the recorded state.

## Phase 6 — Platform and operations

Goal: a team can work on the same research platform safely.

1. **Storage and jobs**:
   - move metadata to a transactional database with migrations;
   - keep DuckDB/Parquet for analytics; remove JSON blobs from hot paths;
   - add a job queue with retries, idempotency and per-experiment cost limits.
2. **Security and governance**:
   - SSO or multi-user accounts with roles (researcher, validator, admin);
   - encrypted secrets for broker and Telegram credentials;
   - audit log for data access, promotions, deletes and exports.
3. **Observability**:
   - structured logs, run metrics, failed-job alerts and backup verification.
4. **Documentation truth**:
   - generate the indicator count and endpoint list from code;
   - add a docs test that checks README counts against the catalogue.
5. **Model risk management**:
   - independent validation checklist, model inventory, periodic
     revalidation and sign-off records.

Acceptance:
- two users can work in parallel without write contention;
- an audit query returns every promotion and holdout look for a strategy;
- README indicator/endpoint counts match code.

## Status

| Phase | Item | Status |
| --- | --- | --- |
| 0 | Fix failing stress tests | done |
| 0 | Add CI (Python tests + web build) | done |
| 1 | CPCV split helper + Reality Check with tests | done |
| 1 | Reality Check in robustness gate config | done |
| 1 | Holdout ledger and look budget (`SQX_HOLDOUT_MAX_LOOKS`, `/api/holdout/*`) | done |
| 1 | Purged CPCV evaluation report + `/api/validation/cpcv` | done |
| 1 | Generation-time deflated Sharpe gate using full trial count | done |
| 1 | Rolling PBO and Reality Check during generation | done |
| 1 | Seed robustness helper + seed spread in score | done |
| 2 | Gap-through-stop fill (`gap_fill` option; default keeps MT5 1-minute fill) | done |
| 2 | Spread source (data / flat / volatility model) and cost model metadata | done |
| 2 | QDM tick CSV import to M1 bars plus spread | done |
| 2 | Portfolio rebalance cost (turnover + bps) | done |
| 2 | Order/fill partials, latency, rejection; lot rounding/free margin | done |
| 3 | Daily correlation selection with minimum-history guard | done |
| 3 | Tail risk: expected shortfall, worst 60-day window, block-bootstrap drawdown | done |
| 3 | Optimizer constraints, benchmark, capacity | done: symbol weight cap, benchmark attribution, capacity estimate (turnover/ES limits remain open) |
| 4 | Strategy provenance record and block on missing provenance for export/archive | done |
| 4 | Deterministic replay (`replay_record`, CLI `replay`) | done |
| 4 | Data import manifest (`ds_...` id stored on symbols, included in data fingerprint) | done |
| 4 | Registry export/import (`registry_export`, `registry_import`, CLI commands) | done |
| 5–6 | Live monitoring, platform | skipped for now |
