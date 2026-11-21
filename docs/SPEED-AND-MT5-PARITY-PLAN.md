# SQX: Strategy Generation Speed + MT5 Export Parity Plan

**Status:** proposal for approval
**Goal:** make generation fast enough to be useful for daily research, and make an
exported EA reproduce the SQX backtest closely enough that MT5 validation
confirms the strategy instead of contradicting it.

The two problems are independent. Parity is mostly correctness work and is cheap
relative to speed work, so it goes first: there is no point generating thousands
of strategies if a fraction of them change identity on export.

---

## 0. Executive summary

| | Current | Target |
| --- | --- | --- |
| Generation throughput | 0.72–0.80 attempts/s (3-thread pool ≈ 1×, GIL-bound) | 10–30 attempts/s on 4 cores |
| 200 accepted @ 5% accept | ~89 min | ~5–10 min (speed × accept-rate gains) |
| MT5 parity | Aggregate-only check, many structural differences | Trade-level parity gate on a fixture corpus |
| Indicator export coverage | 26/53 have real MQL5 code; 26 fall back to `close`; 1 placeholder | 53/53 validated against Python |
| EA execution model | Market-only, no cooldown, different bar units/clock | Same M1 state machine as the Python engine |

Recommended sequence:

1. **Parity foundation** (P0–P3): harness, indicators, execution model, clock/data.
2. **Speed quick wins** (S1): vectorize metrics, cache condition masks, early exits.
3. **SQX-style search** (S2–S3): building-block cache + genetic evolution.
4. **Batched Rust engine** (S4): wire the existing `rust/sqx-gen` work into the app.

Each workstream ends with a numeric gate so progress is measurable, not vibes.

---

## 1. What the code says today

### 1.1 Speed

Measured in `bench/results/latest.md`:

- 0.72 attempts/s in the generation loop; 0.80/s serial; 0.77/s on 3 threads (0.96×).
  The pool gains nothing because signal prep and metrics run under the GIL.
- Per-attempt cost: signal prep **49%**, metrics/trade packing **44%**,
  numba simulation **4%**, persistence **4%**.
- Cold attempt 1282 ms, shared-indicator-cache attempt 370 ms. The generation
  loop runs closer to cold, so most attempts are recomputing indicators instead
  of reusing them (parameter diversity and/or cache eviction).
- `rust/sqx_core` already provides `simulate`, `build_context` and
  `best_correlation`, but `rust/sqx-gen` (the full sampler/signals/metrics
  engine, ~10× per attempt and ~19× pooled in the report) is **not wired into the
  app**.
- The rewrite plan (`docs/rewrite-plan.md`) correctly identified Rust, but the
  measured cost profile says the first wins are in Python-side signal prep and
  metrics, not the kernel.

### 1.2 MT5 export parity

These are concrete, separate causes of "two different strategies".

**A. The comparison itself is wrong before the engine is compared.**

- `mt5.compare_with_sqx` benchmarks the MT5 tester report against the strategy's
  **OOS-only** metrics, while the generated tester config
  (`mt5.run_in_tester`) runs from 2015 to today, i.e. the **full** history.
- SQX `max_dd` / `return_dd` come from **daily** equity; MT5 "equity drawdown
  maximal" is **intrabar/tick** equity. They are different statistics.
- SQX Sharpe is annualized daily-return Sharpe (`sqrt(252)`); MT5 tester Sharpe
  is its own trade/equity definition. Direct comparison is not meaningful.

So a perfect EA would still look wrong through the current comparator.

**B. Indicator translation is incomplete and partly broken.**

- 26 of 53 indicators have no MQL5 implementation and silently emit
  `buf[i] = close[i]` (`mql5_code.CALC` miss): `roc`, `momentum`, `tsi`,
  `ultimate`, `awesome`, `fisher`, `demarker`, `trix`, `keltner`, `donchian`,
  `stddev`, `histvol`, `cmf`, `volume`, `breakout`, `patterns`, `higher`,
  `body`, `range`, `gap`, `iHigh`, `iLow`, `iDailyHigh`, `iDailyLow`,
  `iMonthlyHigh`, `iMonthlyLow`.
- `stochrsi` is an explicit placeholder that returns close.
- `macd` requests three buffers from `iMACD`, which has two; `CopyBuffer` fails
  and the indicator returns without valid data.
- `supertrend` uses a `static` trend inside a full-array loop, so repeated
  `OnCalculate` calls continue state from the previous end of the array.
- `ichimoku` maps MT5's displaced Senkou buffers directly, while Python uses
  unshifted causal values.
- Warmup `EMPTY_VALUE` is not filtered before comparisons; Python explicitly
  masks non-finite indicator values.
- ATR/RSI/ADX/EMA warmup and smoothing differ between pandas `ewm` and MT5's
  built-in recursion. They converge, but not on the first bars, and one early
  trade difference can cascade.

**C. The EA execution model is not the engine's model.**

| Behaviour | Python `engine._simulate` | Exported EA |
| --- | --- | --- |
| Entry orders | market, limit, stop, up to 3, OCO, expiry | market only |
| Order expiry | M1 bars | none |
| Cooldown | `cooldown_bars` after exit | absent |
| `max_bars_in_trade` | M1 bars (`i - entry_i`) | signal-TF bars (`iBarShift`) |
| Signal/trade timing | evaluated per M1 bar | evaluated once per signal-TF bar |
| Trailing | updated every M1 bar from adjusted close, checked against M1 high/low | updated on new signal bar from bid/ask |
| Opposite signal = reverse | close at open and re-enter on the same bar | close, then suppress re-entry (`longSignal = false`) |
| Session end | first M1 bar at `hour == end_hour && minute == 0` | any tick while `hour == end_hour` |
| Session bounds | `[start, end)` (`hour < end_hour`) | `[start, end]` (`hour <= end_hour`) |
| Risk sizing | fixed lot or risk % (with pip-value approximation) | always `InpLots`, risk % ignored |
| Commission/slippage | explicit per side | broker/tester only |
| OOS split force-close | forced close at `split_idx` (reason 8) | absent |
| Contract/pip | hardcoded 100000; pip from symbol suffix | broker symbol, but `pips * 10 * _Point` assumes 5/3 digits |

**D. Clock, data and price conventions.**

- SQX timestamps are treated as UTC; MT5 `TimeCurrent()`/`iTime()` are broker
  **server time**. Session checks and day-of-week are therefore shifted whenever
  the server is not UTC.
- SQX resamples H4/H1 bars on epoch-anchored boundaries; MT5 anchors bars to the
  server/session day. H4 bars may be offset by 2–3 hours, which changes every
  indicator and every signal.
- The Python backtest walks M1 OHLC deterministically (stop before target); MT5
  with tick modelling produces a different intrabar path. The tester model must
  be fixed for validation ("1 minute OHLC" or real ticks), and both sides must
  see the same broker history.
- `contract = 100000` and the symbol-suffix pip rule are wrong for indices,
  metals and some FX conventions.

---

## 2. The contract to fix first: one execution semantics

Before touching either engine, write and version a normative document
(`docs/EXECUTION-SEMANTICS.md`, `schema: 2`) that both the Python engine and the
EA implement. It must pin down:

1. **Clock and calendar.** All spec times are UTC. The spec carries an explicit
   `server_utc_offset_minutes` and `bar_anchor` so both sides can align.
2. **Signal timing.** A condition is evaluated on a *closed* signal-TF bar.
   Entries become eligible at the open of the next M1 bar.
3. **Execution granularity.** One deterministic state machine per completed M1
   bar, in this order: forced exit → indicator exit → reverse → pending-order
   trigger → entry → SL → TP → trailing → mark-to-market. This order is already
   what `_simulate` does; the EA must mirror it, not re-express it as broker
   orders with different timing.
4. **Units.** `max_bars_in_trade` and `cooldown_bars` are in **signal-TF bars**
   (this matches SQX and user intuition). The current M1 interpretation is a bug;
   changing it will change existing results, so version the spec.
5. **Orders.** Market/limit/stop, distance (fixed pips / ATR), expiry in M1 bars,
   OCO, and "a new signal replaces stale pendings".
6. **Costs.** Half-spread + half-slippage on each side, commission per lot per
   side; no swap for Phase 1.
7. **Session.** `[start, end)` UTC, close at the first bar at `end`.
8. **Position model.** One net position per symbol; hedging not supported in v2.
9. **Instrument metadata.** `digits`, `point`, `pip_size`, `contract_size`,
   `tick_value`, `commission_per_lot`, `spread_pips`, `slippage_pips`,
   `leverage`, `balance` live in the spec, not in code.
10. **Validation mode.** Explicit "no IS/OOS split" mode so the EA is not
    compared against a split-forced-close backtest.

Anything not in this contract is undefined and must not be relied on.

---

## 3. Parity workstream

### P0 — Trade-level parity harness (first, ~1–2 days)

Replace the aggregate-only comparison with a reproducible trade diff.

- **EA trade journal.** Add an `InpTradesFile` input; in `OnTester`/`OnDeinit`
  write a CSV of every position: `signal_bar_time`, `entry_time`, `exit_time`,
  `side`, `entry_price`, `exit_price`, `lots`, `sl`, `tp`, `reason`, `pnl`.
  Include a reason code that mirrors `engine` reasons 1–10.
- **Python reference dump.** For a strategy, write the same columns from
  `run_backtest` (it already has entry/exit indices and reasons).
- **Runner script** `tools/mt5_parity.py`:
  1. load a bank strategy and its Python result;
  2. generate `InpValidateFrom/To` and a "no split" run;
  3. launch the tester (model = 1-minute OHLC, same dates, same symbol settings,
     fixed spread, commission as configured);
  4. parse the HTM report **and** the trade CSV;
  5. align trades by bar timestamp; report missing/extra trades, side flips,
     price deltas, reason mismatches, then metric deltas.
- **Fixture corpus.** 20–30 strategies chosen to cover: every indicator family,
  market/limit/stop, OCO, expiry, trailing, reverse, session close, risk %,
  fixed/ATR SL/TP, multiple timeframes.
- **Gate.** Per fixture: 0 missing/extra trades, same side, entry bar identical,
  exit bar within 1 bar, price within 1 pip (or 0.5×ATR for ATR policies),
  metrics within 5%. Corpus gate: ≥90% strategies pass.

This harness is the single most valuable deliverable: every later fix is judged
by it.

### P1 — Indicator parity (1 week)

Do not hand-maintain two independent indicator libraries as the long-term
solution.

**Recommended architecture:** one declarative indicator definition with two
renderers.

- Extend `Indicator` with a small computation IR (rolling window, EMA/RMA,
  shift, comparison, arithmetic) or a per-indicator `mql5` renderer that is
  generated from the same primitives the Python implementation uses.
- Generate MQL5 from that IR, so warmup, smoothing and offset cannot drift.
- Keep the Python catalogue as the metadata source of truth for the UI/sampler.
- Build a primitive library in MQL5 (`sqx_rma`, `sqx_ema`, `sqx_rolling_max`,
  `sqx_shift`, `sqx_nan_guard`) and implement indicators with those primitives.
- Where a platform built-in is used (`iMA`, `iRSI`, `iATR`), verify it against the
  Python definition first. If it differs on warmup, either seed it identically or
  implement the recursion manually.

Work items:

1. Implement the 26 missing indicators + `stochrsi`; delete the `close` fallback
   (make a missing implementation a **compile-time/export-time error**, not a
   silent stub).
2. Fix `macd` (2 buffers + histogram = `macd - signal`), `supertrend`
   (no `static`), `ichimoku` (unshifted causal Senkou), `alligator`, `bbands`
   mapping.
3. Add `bench/indicator_parity.py`: for each indicator and a set of random
   params, dump MT5 indicator buffers (via a small dump-EA) and compare against
   Python on the same bars. Report max absolute/relative error over the last N
   bars and over the warmup region.
4. Make generation refuse to enable an indicator whose parity status is not
   `pass` (config/UI warning; CLI hard error).
5. Add an export-time check that every condition references a validated
   implementation; block export otherwise.

**Gate:** 53/53 indicators within 1e-6 relative tolerance after warmup
(and explicit, documented warmup behaviour).

### P2 — EA execution parity (1–2 weeks)

Rewrite the generated EA around the M1 state machine, not around broker orders.

1. **Always run the EA on M1.** Set the tester `Period=M1` and pass the signal
   timeframe via `InpTimeframe`. The EA then sees every M1 bar and can mirror
   `_simulate` exactly. Do not run the tester on the signal timeframe.
2. **Implement the M1 loop** (one pass per completed M1 bar):
   forced/session exit → indicator exit → reverse → pending trigger → entry →
   SL → TP → trailing → mark-to-market. Use `CopyRates` for M1 OHLC and the
   exported indicators for signal-TF buffers at shift 1.
3. **Pending orders.** Place broker limit/stop orders for live compatibility,
   but compute their trigger/fill logic from the M1 bar exactly as the engine
   does (limit fills at `min(open, px)`, stop at `max(open, px)`, etc.),
   including expiry, OCO cancellation and replacement by a fresh signal.
4. **Cooldown and `max_bars`** in signal-TF bars, measured from the entry bar.
5. **Reverse policy** closes and re-enters on the same bar.
6. **Trailing** updates per M1 bar from the adjusted close, clips to the SL, and
   checks against M1 high/low.
7. **Session** `[start, end)` in UTC, close at the first bar at `end`.
8. **Risk sizing**: implement `risk_percent` lot sizing from `InpPipSize`,
   `InpContract`, stop distance and account equity; keep `fixed_lot`.
9. **Instrument inputs**: `InpPipSize`, `InpContractSize`, `InpServerOffset`,
   `InpSpreadPips`, `InpSlippagePips`, `InpCommissionPerLot`; set them from the
   spec in the `.set` file. Do not infer pips from `_Point * 10`.
10. **Validation mode**: `InpValidateFrom/InpValidateTo`, no OOS split, no
    split-forced close.
11. **One position only.** Reject/handle hedging accounts explicitly; v2 is
    netting.

Python-side fixes needed to match:

- `max_bars_in_trade`/`cooldown_bars` → signal-TF bars.
- session `[start, end)` and exact end-bar close.
- add `no_split` mode for parity runs.
- move `contract`, `pip_size`, `digits`, `tick_value` into the spec/context.
- remove the hidden `contract = 100000` and symbol-suffix pip inference.

**Gate:** P0 fixture corpus passes (≥90% trade-level identical, 100% within
tolerance), then a 100-strategy corpus from a real run passes at ≥95%.

### P3 — Clock and data alignment (part of P2, 2–4 days)

1. Add `server_utc_offset_minutes` and `bar_anchor` to import/config/spec.
   Convert session/day logic to the same clock on both sides.
2. **Use one history as the source of truth.** Either:
   - import MT5 history for generation (recommended), or
   - export SQX bars as an MT5 custom symbol so both engines replay identical
     bars.
3. Add a bar-parity check: compare SQX `H1/H4/D1` OHLCV against MT5-exported bars
   for the same symbol/period; fail the run if bars differ.
4. Add symbol metadata fetch (Python `MetaTrader5` package when available) or an
   explicit symbol-settings JSON in the export.
5. Validation protocol: same dates, same symbol, model 1 (1-minute OHLC), fixed
   spread equal to the spec, custom commission equal to the spec, leverage and
   deposit equal to the spec.

**Residual risk:** under real-tick modelling, MT5 will always differ on intrabar
paths. Do not promise tick-identical results; promise "same trades on 1-minute
OHLC with identical data and costs", and document the rest.

### P4 — Metrics definitions and comparison (small, do with P0)

- Compute the comparison baseline over the **same date range** as the MT5 run
  (or run MT5 only over the OOS window; prefer same full range with `no_split`).
- Add SQX metrics that match MT5 definitions where possible:
  intrabar equity DD, trade-based Sharpe/PF, net profit, absolute profit.
- Compare only like-for-like; report both "SQX definition" and "MT5 definition"
  side by side instead of a single similarity ratio.
- Store MT5 validation results per strategy in the bank (spec hash + data hash +
  report path + trade diff summary) so a strategy cannot silently drift.

---

## 4. Speed workstream

The measured profile says: stop recomputing signals (49%) and stop looping in
Python over daily metrics (44%). The numba/M1 kernel is only 4%; making it Rust
alone cannot fix generation speed.

### S0 — Instrument the loop (0.5 day)

- Add stage timers to `runner._run`: sample/hash, signal build, M1 mapping, ATR
  maps, kernel, IS metrics, OOS metrics, trade packing, persistence.
- Extend `bench/speedtest.py` to report cache hit rate and evictions.
- Record a baseline JSON before any change.

### S1 — Quick wins, expected 3–6× (2–4 days)

1. **Vectorize `segment_metrics`.** Replace the Python stagnation loop and
   per-trade packing with NumPy:
   - returns from `np.diff`, Sharpe with `std(ddof=1)`;
   - drawdown with `np.maximum.accumulate`;
   - stagnation via cumulative-max change points and day deltas;
   - trade vector already exists in the kernel output.
   This removes most of the 44% overhead.
2. **Cache condition masks, not just indicator outputs.** Key:
   `(indicator, params, output, operator, operand, data_id)`. On the TF grid
   there are only ~147k bars for M30/H4, so a boolean mask is ~18 KB packed.
   Warm `build_tf_signal` becomes a few bitwise ANDs.
3. **Cache ATR maps per `(period, mult)`** (or per period before mult) so
   repeated SL/TP/order ATRs are not remapped over 4.4M bars.
4. **Fix the indicator cache.** Add hit/miss counters, proper LRU eviction, a
   sane default budget (current 768 MB but entries include 4.4M-bar maps), and
   do not clear per attempt. Reuse one cache for the whole run.
5. **Early reject.** Split `run_backtest` into "IS pass" and "full result":
   - run the kernel once (it must walk the history anyway);
   - compute IS metrics first and reject before building OOS metrics/trade dicts;
   - for accepted candidates, build the trade list and parquet.
6. **Avoid M1 mask materialization.** Change the kernel signature to accept
   signal-TF masks plus `tf_to_m1` and check signal membership per M1 bar, or
   precompute a compact per-M1 "signal index" array. Avoid four 4.4M-element
   `_to_m1` fills per attempt.
7. **Batch sampling/hash/dedup** in one Python call or precompute a batch of
   specs; spec hashing is cheap but JSON/pydantic is not free.
8. **Persistence** is already async; keep writes in the Python thread and never
   block the compute pool.

**Gate:** ≥3× throughput over baseline with identical accepted strategies on a
fixed corpus (bit-identical metrics).

### S2 — SQX-style building blocks and precomputation (1–2 weeks)

This is the structural change that gets generation into the tens of attempts/s.

- At run start, enumerate the enabled building blocks and precompute:
  - indicator series on the signal TF;
  - every condition mask for the operands the sampler can produce;
  - packed bitsets keyed by `(indicator, params, output, operator, operand)`.
- A strategy is then a tiny expression over cached masks. Evaluating a strategy
  costs: a few bitwise ANDs over 147k bits + one kernel pass over 4.4M M1 bars.
- Keep a per-symbol/per-TF `SignalBook` owned by Rust or NumPy; expose it to the
  runner as an opaque handle.
- Cache the mapped ATR arrays and session arrays in the same book.
- Add "random groups" / building-block subsets (SQX terminology) so different
  templates can restrict the pool.

Expected per-attempt cost: kernel ~50 ms + mask evaluation <1 ms + vectorized
metrics <2 ms. On 4 cores, roughly 20–50 attempts/s.

### S3 — Genetic evolution on top of random generation (2–3 weeks)

Adopt SQX's two-phase model directly.

```
random generation ──► initial population bank ──► genetic evolution ──► databank
        (already)                (already)             (new)
```

- Add `build_mode: random | genetic` to `GenerateConfig`.
- **Individual:** a spec (same JSON).
- **Fitness:** configurable weighted score over IS metrics (Sharpe, return/DD,
  PF, trade count penalty). Keep OOS strictly for final gates to avoid
  overfitting. Optionally use a light "consistency across time segments" score.
- **Selection:** tournament or rank; elitism.
- **Crossover:** swap entry condition lists per side and independent policy
  blocks (SL/TP/trailing/orders/max bars).
- **Mutation:** replace a condition (indicator/params/operator/operand), tweak a
  parameter, toggle an exit policy, change order type/distance, change
  max-bars/cooldown.
- **Islands:** independent sub-populations with migration every N generations
  (SQX default: population 10–100, islands 1–10, migrate every ~10 generations).
- **Fresh blood:** replace X% of weakest each generation; replace duplicates
  (spec hash) with random individuals; detect stagnation and restart evolution.
- **Decimation:** generate N× the initial population and keep the best N.
- **Diversity:** keep the existing structural hash and return-correlation filter;
  add an island-level correlation cap so the output bank stays varied.

Expected effect: accept rate from ~5% to ~10–25% and higher-quality survivors.
This reduces wall clock as much as a 2–4× engine speedup, and it is the main
"SQX-like" capability the project currently lacks.

**Gate:** on a fixed budget of attempts, genetic mode produces ≥1.5× the accepted
strategies and a better median OOS score than random mode; OOS is never used in
fitness.

### S4 — Batched Rust engine (2–3 weeks)

Wire the already-built `rust/sqx-gen` into the app rather than rewriting from
scratch. Its parity gate reports 87% bit-identical / 0 broken, ~10× per attempt,
~19× pooled.

- Wrap `sqx-gen` in a PyO3 module (extend `rust/sqx_core` or add a second crate).
- One call per **batch** of specs, not per indicator: `evaluate_batch(specs,
  signal_book, context_handle)` with Rayon inside.
- Keep `Context`/`SignalBook` in Rust; pass results back as compact NumPy arrays
  or Arrow; Python remains orchestration/persistence.
- Preserve the Python fallback behind `SQX_ENGINE=python` and a feature flag.
- Use the existing record → port → diff → bench workflow
  (`bench/rust/export_cases.py`, `parity.py`, `run_bench.py`) to gate the wiring.
- Deal with the 13% boundary ties explicitly: define a tolerance per metric and
  a "boundary tie" classification instead of requiring bit-identical floats.

**Gate:** ≥5× generation throughput with unchanged accept rate and metrics within
the documented tolerance; full pytest suite green.

### S5 — Optional later

- Coarse-to-fine: cheap TF-only prefilter, exact M1 simulation for survivors.
- Walk-forward generation and portfolio construction (Phase 3 in the original plan).
- Multi-symbol search with per-symbol signal books.
- Distributed workers (shard by island/spec range; DuckDB remains single-writer).

---

## 5. What to take from StrategyQuant X

| SQX technique | How it maps here |
| --- | --- |
| Random building-block generation | Already implemented (`strategy.sample_strategy`). |
| Building blocks with validity constraints | Keep the typed condition/operand model; add random groups and template placeholders later. |
| Genetic evolution | S3: population, fitness, crossover/mutation, islands, migration, fresh blood, decimation, restart on stagnation. |
| Initial-population databank | Already have banks; feed a bank into a genetic run as its initial population. |
| Switchable platform backtest engines | Adopt: add an `MT5 execution model` mode to the Python simulator (M1 state machine + MT5 costs/clock), instead of two unrelated engines. |
| Test precision setting | Adopt: explicit `precision` (`base TF` / M1 OHLC / real ticks) so the user chooses fidelity. |
| Per-block translation templates | P1: generate MQL5 from one indicator definition, not by hand. |
| Export-time block validation | P1: refuse export if any building block lacks a validated translation. |
| SQX itself warns results may differ | Be honest: parity target is same trades under identical data + 1-min OHLC + identical costs; tick-level differences are expected. |

---

## 6. Milestones and rough effort

| Milestone | Contents | Effort | Exit gate |
| --- | --- | --- | --- |
| M0 | Semantics doc, baseline benchmark, trade journal, `mt5_parity.py` | 2–3 days | Fixture harness runs end-to-end |
| M1 | Indicator parity (53/53), MACD/supertrend/ichimoku fixes, export block validation | ~1 week | Indicator parity gate 53/53 |
| M2 | EA M1 state machine, orders/OCO/cooldown/units/session/risk, clock+data alignment | 1.5–2 weeks | ≥90% fixtures trade-identical; ≥95% on 100-strategy corpus |
| M3 | Speed S1 quick wins (metrics, caches, early reject, no M1 mask fill) | 3–5 days | ≥3× throughput, identical results |
| M4 | S2 signal book + SQX-style search, S3 genetic mode | 2–4 weeks | ≥10 attempts/s; genetic ≥1.5× accept quality |
| M5 | S4 Rust batch wiring | 2–3 weeks | ≥5× over M3, parity tolerance met |

Parity (M0–M2) should be completed before any large generation campaign,
because M2 legitimately changes accepted strategies.

---

## 7. Decisions needed before starting

1. **Canonical data source:** generate on MT5 broker history, or export SQX bars
   to an MT5 custom symbol? (Recommend: MT5 history as source of truth for
   strategies intended to be validated/traded there.)
2. **`max_bars` / `cooldown` units:** signal-TF bars (recommended, SQX-like) or
   M1 bars (current behaviour)? This is a v2 change either way.
3. **Contract:** is v2 netting-only (recommended) or must hedging be supported?
4. **Parity target:** 1-minute OHLC with identical data and costs (recommended)
   or real-tick equivalence (not realistically attainable, especially with Wine
   and broker feed differences)?
5. **Effort priority:** parity first (recommended) or speed first? If speed first,
   expected accepted strategies may not survive MT5 validation.

---

## 8. Immediate next actions (this week)

- [x] Write `docs/EXECUTION-SEMANTICS.md` (v1) and pin M1-bar units.
- [x] Add EA trade journal + `tools/mt5_parity.py` + `src/sqx/parity.py`.
- [x] Freeze 24 fixture strategies (`tools/parity_fixtures.py`).
- [x] Make the comparator use the same date range and metric definitions (`equity_metrics` window baseline).
- [x] Fix `macd`, `supertrend`, `ichimoku` MQL5 translations.
- [x] Vectorize `segment_metrics` (stagnation) and add LRU + hit/miss counters to the indicator cache.
- [ ] Implement or disable the 26 missing indicators (no silent `close` fallback) — P1.
- [ ] Re-run `bench/speedtest.py` and record the new baseline.

---

## 9. Tracking metrics

Keep a small table updated after every milestone:

| Metric | Baseline | Target |
| --- | --- | --- |
| Attempts/s (4 cores, serial) | 2.39 (new baseline, was 0.72–0.80) | ≥10 |
| Wall clock for 200 accepted | 58.2 min (new baseline, was ~89 min) | ≤10 min |
| Accept rate | ~5% | ≥10% (genetic) |
| Indicator parity | 26/53 real, 1 placeholder | 53/53 |
| Fixture trade parity | not measured | ≥90% |
| 100-strategy trade parity | not measured | ≥95% |
| Metric definition alignment | OOS vs full, daily vs intrabar DD | like-for-like |
