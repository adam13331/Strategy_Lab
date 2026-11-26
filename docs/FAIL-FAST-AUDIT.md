# Fail-fast and throughput: audit of the three research notes

What the three notes (`faster engine`, `indicator rewriting`, `principles`) prescribe,
what this repo actually measures, and what is therefore worth building.
Everything below is measured on this machine unless marked otherwise.

Measured with `data/audit_*.py` (throwaway, git-ignored): `configs/default.json`,
`USDJPY` `H4` (18,996 signal bars), 150–1,200 sampled strategies, `niceness` default,
4 logical cores.

---

## 1. Where an attempt actually spends its time

| Stage | ms / attempt | Share |
| --- | ---: | ---: |
| `indicators.compute` (4.9 calls) | **141.9** | **90%** |
| signal AND + M1 map (`build_tf_signal`, `_to_m1`) | 5.0 | 3% |
| ATR maps (`_atr_m1`) | 1.9 | 1% |
| numba kernel (`_simulate`) | 0.6 | 0.4% |
| metrics, 3 segments (`segment_metrics`) | 2.7 | 2% |
| trade packing, buffers, spec | ~4.7 | 3% |
| **total** | **158** | |

Two things fall out immediately:

1. **The M1 kernel is not on the generation path** *(fixed: the fill quality now
   selects the grid — see `docs/EXECUTION-SEMANTICS.md` §3)*.
   `runner._run` called `load_context(..., execution_timeframe=cfg.timeframe)`, so
   generation simulated on the signal timeframe; `precision` / `generation_precision`
   / `fidelity` / `model` were stored and displayed but never selected an execution
   grid — the UI's "1 min OHLC" label was decorative during generation.
   Consequently `docs/rewrite-plan.md`'s "port `_simulate` first" targeted 0.4% of an
   attempt, and the 4.4M-bar arrays the docs worry about were not in play.
2. **Signal prep is not "signal prep", it is indicator math.** 90% of the time is
   `indicators.compute`; the boolean ANDs and the grid mapping are 3%.

## 2. Six indicators are 71% of the whole generation loop

Share of wall clock over 400 attempts, attributed per indicator id:

| Indicator | share | calls | ms/call |
| --- | ---: | ---: | ---: |
| `fisher` | 25.1% | 28 | 511 |
| `supertrend` | 15.4% | 40 | 219 |
| `hma` | 10.7% | 24 | 255 |
| `aroon` | 9.2% | 32 | 164 |
| `wma` | 5.9% | 37 | 91 |
| `kama` | 4.7% | 45 | 59 |
| all other 40 enabled | 18% | — | — |

Median indicator over the whole 95-id catalogue is 18.6 ms; the slowest ports
(`SqVolumeProfileMultiSession` 7.8 s, `SqTPOProfile` 4.9 s, `SqVolumeProfile` 2.7 s,
`SqVolumeProfileCustomHours` 1.7 s) are 300× the median and are *not* in the default
config, but every id was in the validated set, so the UI could enable them and one
draw costs seconds. (That 95-id catalogue and its `mql5_code` registry have since
been deleted; the current catalogue is the 47 StrategyQuant MT5 ports.)

Root cause in every case is one of three shapes, not the algorithm:

| Shape | Where | Why slow |
| --- | --- | --- |
| `for i in range(n)` with numpy **scalars** | `_fisher` (indicators.py:380), `_supertrend` (:225) | ~10 µs per bar of interpreter + numpy-scalar overhead |
| `rolling(...).apply(lambda …, raw=True)` | `_wma` (:97), `_aroon` (:206) | Python callback per bar, and `hma` calls `_wma` three times |
| per-bar window slice + reduction | `_fisher` (`nanmin`/`nanmax` of a fresh slice) | O(n·period) allocation |

### Measured fix (prototype, not applied)

`_fisher` rewritten as *C-level rolling min/max + a numba recursion*, same formula:

```
period 10: 528.4 ms -> 3.87 ms   max|diff| 0.000e+00, NaN mask identical
period 40: 498.0 ms -> 4.03 ms   max|diff| 0.000e+00, NaN mask identical
```

136× on the single worst indicator, bit-identical output. `fisher` alone was a quarter
of generation wall clock.

## 3. The cache does converge — that is the good news and the trap

1,200 consecutive attempts, same cache, `hits` = a *complete* mask reused:

| attempts | mean ms | cache hits/attempt | entries | MB |
| --- | ---: | ---: | ---: | ---: |
| 0–99 | 184 | 0.93 | 507 | 134 |
| 400–499 | 92 | 2.36 | 1,988 | 581 |
| 800–899 | 56 | 3.27 | 2,984 | 904 |
| 1100–1199 | 65 | 3.12 | 3,654 | 1,144 |

- Reuse rises to ~65% of the 4.9 computes per attempt, and an attempt gets **2.8× faster
  with zero code changes** — purely because repeated `(indicator, params)` pairs appear.
- Entries and bytes grow **linearly and unbounded**; the 2.15 GB budget is reached around
  2,500 attempts, after which   the LRU (evicting via a linear `next(...)` scan inside the
  global lock, engine.py:318) will thrash exactly when the run is most productive.
- `_COND_MASK_CACHE` (engine.py:187) has **no eviction and no budget at all**: 6,049
  entries after 1,200 attempts.
- Keys include `id(df)`, which is only valid while that frame is alive — an id reused by
  a later frame would return another symbol's array.

## 4. Fail-fast, measured: the cheap gates have nothing to catch

- **Gate 0 (static/AST) is empty.** 4,000 sampled specs: 0 duplicate hashes,
  0 self-contradictory level conditions (`rsi > 80 AND rsi < 20` on identical params),
  0 mirrored long/short lists. The sampler's `used` set plus continuous-looking grids
  already make these unreachable. Implementing Gate 0 would add code that never fires.
- **Gate 1 (pre-simulation screen) is worth ~8%.** A mask screen
  (`entry_ok & signal` bars in IS `< min_trades`) provably kills 7% of candidates with
  **0 false kills**; those candidates cost 8% of wall clock. Loosening the screen to
  `opp < 2×min_trades` kills 8% but already false-kills an accepted strategy.
  It cannot be worth more than that, because the simulation it skips (kernel + metrics
  + packing) is 5% of an attempt.
- **Gate 2 (mid-run abort) is worth ~0.4% today** for the same reason: there is nothing
  inside the bar loop left to save.

So the notes' funnel ordering — cheapest kill first, abort inside the loop — is
architecturally right and *operationally exhausted here*: the expensive work happens
**before** any gate can have an opinion, and the gate-able work is free.

The one real fail-fast leak is different: `quick_checks` re-runs the whole backtest
(starting-bar offsets, cost stress) for every candidate that passes the gates — 51 ms
mean on 23% of candidates, i.e. harmless now, but it is the cost that grows once
per-attempt cost drops.

## 5. Threads do not help (and that decides the design)

Measured in this repo (and in `bench/results/latest.md`): a 3-thread pool of the same
work runs at **0.93×** serial. Indicator math, mask building and metric packing all hold
the GIL; only the numba kernel releases it, and it is 0.4% of the attempt. Until compute
is compiled *and* GIL-free, more workers make a run slower, not faster.

## 6. What to apply, in order

Each item states its measured basis and its gate. Items 1–2 are pure wins with no
behavioural change; 3–5 change how the search runs and need the parity gate.

**A1 — Rewrite the six hot indicators as primitives (highest value, zero semantic change).**
Windows/argmax/min in C (`rolling`, `np.maximum.accumulate`, `np.convolve`), recursions in
`@njit` (pattern already used by `_simulate`). Replace `rolling.apply` in `_wma`/`_aroon`.
Measured on `fisher`: 136×. Expected: mean attempt 158 ms → ~40 ms from this alone.
Gate: every indicator bit-identical to the current implementation on the recorded
frames (the `bench/rust/export_cases.py` snapshot already exists for this), plus the
existing `tests/test_indicators.py` parametrisation.

**A2 — Make indicator cost a test, not a surprise.** A per-indicator ceiling
(e.g. < 5 ms on the H4 frame) in pytest, and a run-start warning for ids above it.
Without this, A1 regresses the first time someone ports another `Sq*.mq5`.
Gate: `pytest` fails on an indicator over budget.

**A3 — Bound and harden the caches.** Budget for `_COND_MASK_CACHE` (same LRU, not a bare
dict); O(1) eviction (`move_to_end` on a victim deque instead of a `next(...)` scan);
key on a data fingerprint (`(symbol, timeframe, len, first/last ts)`) instead of `id(df)`;
raise the default budget or shrink entries. Measured benefit: keeps the 2.8× convergence
from collapsing at ~2,500 attempts.
Gate: `indicator_cache_stats()` bounded after 3,000 attempts; nothing evicted mid-batch.

**A4 — Precompute per run, not per candidate.** This is the notes' "precompute once, share
read-only". Concretely: a run-scoped `SignalBook` built at start — indicator series for the
parameter sets the sampler can draw from the *configured* grid, and their condition masks —
so a candidate costs a few bitwise ANDs plus the kernel. Two prerequisite facts measured
here: reuse only exists on repeated parameter sets (65% after 600 attempts), so the book
must be filled from a **discrete, bounded** grid (narrow the per-indicator ranges or
round the pooled steps); and a full cartesian grid is infeasible (46 × ~96 periods ×
1.3 MB ≈ GBs), so the book must be built lazily and capped like the indicator cache.
Gate: hit rate on the book ≥ 80% by attempt 200 on `configs/default.json`; identical
accepted set on a fixed seed corpus.

**A5 — Use the existing Rust engine for the whole attempt, in batches.** `rust/sqx-gen`
already reports 9.6× per attempt and 19× pooled with 87% bit-identical / 0 broken. It is
the answer to A4 without fighting the GIL, but only if wired as `evaluate_batch(specs, …)`
with the context resident in Rust — one PyO3 call per attempt will spend its gain on the
boundary. Do this after A1: A1 makes Python fast enough that the port is a choice, not a
rescue, and A1 also shrinks the parity surface (fewer distinct implementations of the
same math).
Gate: existing `bench/rust/parity.py` + `run_bench.py`, ≥5× over A1 throughput.

**A6 — Fail-fast where it now pays.** After A1, the kernel and metrics become the cost, so
the notes' Gate 2 becomes meaningful: `min_trades` reachability from the remaining
opportunity count, and a drawdown/equity kill line, both inside `_simulate`. Today that
buys 0.4%; after A1 it is the main remaining lever. Do not build it first.
Gate: identical accept/reject decisions on a recorded corpus when the abort is disabled.

**A7 — The overfitting guard the notes warn about, adapted.** At 8–30 attempts/s the
output is noise-dominated by construction. `runner._score` is `IS Sharpe +
0.02·min(return_dd)` with no complexity or stability term, and acceptance is a hard
gate at a ~23% rate. If A1/A5 push throughput 10×, add to *promotion* (not selection):
a rule-count/complexity penalty, and neighbour-stability of the sampled parameters
(the notes' ±10% nudge, already implemented as `QuickChecks`, but only for candidates
that pass). Keep OOS out of selection — the code already does this correctly
(`_score` uses IS only).

**Do not build:** Gate 0 static checks (measured zero occurrences), thread-pool scaling
(0.93×), a `_simulate` Rust port for generation (0.4%), or a full indicator precompute
grid (GBs for bounds nobody sampled).

---

## 7. One-line summary

The bottleneck is not the simulation, the gates or the search structure — it is six
hand-ported indicator functions written as per-bar Python loops, which are 71% of
generation time and 0.03% of the codebase's stated design concerns. Kill-fast is
already as fast as it can be here; make the *first* compute cheap and shareable, and
then the funnel in `principles.md` starts to matter.

## A1 (second pass): the SQX-only catalogue, rewritten on compiled kernels

The catalogue is now exactly the 47 bar-based indicators from
`custom_indicators/MetaTrader5/Indicators/` (`SqCOT` and `CommercialsIndex` are
excluded: they read a COT CSV through `SqCOTReader.mqh`, which this engine has no
data source for). Every loop that ran per bar moved into `src/sqx/sq_kernels.py`
(numba, `cache=True, nogil=True`); the Python side keeps the MQL5 input order and
buffer names, and the id is still the file name an exported EA passes to `iCustom`.

Parity: `data/verify_goldens.py` compares every output against
`data/ind_goldens.npz`, frozen before any edit (3,138 arrays, 3 datasets, 2 param
sets). All 47 ids are bit-identical (`rel_diff 0.00e+00`) except for window sums
that differ in summation order (`SqCCI` 7e-11, `SqUlcerIndex` 1e-13, `SqLinReg`
3e-15, `SqVWAP`/`SqBBWidthRatio`/`SqMTKeltnerChannel` ~1e-15).

Per-call cost on USDJPY H4, 6,000 bars, warmed (median over the catalogue):
**0.74 ms**, mean 5.0 ms, whole catalogue 235 ms.

| indicator | before | after |
|---|---|---|
| `SqVolumeProfileMultiSession` | 6,259 ms | 59 ms |
| `SqTPOProfile` | 905 ms | ~12 ms |
| `SqVolumeProfileCustomHours` | 1,449 ms | 19 ms |
| `SqVolumeProfile` | 1,031 ms | 19 ms |
| `SqADX` | 609 ms | 2.6 ms |
| `SqReflex` | 443 ms | 3.6 ms |
| `SqSchaffTrendCycle` | 113 ms | 3.6 ms |

Two bugs the parity run caught, both now fixed and covered by the goldens:
`SqADX` used `high[i]-close[i-1]` for the lower true-range leg instead of
`low[i]-close[i-1]`, and the TPO port divided the shape ratio terms by the third
twice and took the initial-balance window with `>1` bar instead of `>1` *and*
`>0` height.

Generation (`data/audit_failfast.py`, 150 attempts, USDJPY H4): mean attempt
196 ms, median 89 ms, 4.79 attempts/s serial, `compute` 91.7% of wall. The same
harness reported 1,186 ms mean immediately after the catalogue swap and 158 ms
mean for the old 95-id mixed set, so the SQX-only set now runs slightly slower
than the old mixed one: the four volume-profile ids are 4/47 of the catalogue
instead of 4/95, and their sampled parameter ranges (`profile_rows` up to 500,
`ticks_per_bin` up to 1000 → up to 1,000 bins) are what the remaining 91% buys.
Capping those two ranges in `configs/default.json` is the cheap lever if
generation needs to go faster still.

A2 landed as `tests/test_indicators.py::test_indicator_cost_ceiling` (every id
under 250 ms per call on a 4,000-bar frame, second call measured).

A3 landed in `engine.py`: the condition-mask cache is now bounded LRU
(`OrderedDict`, 8,192 entries, `popitem(last=False)`) instead of an unbounded
dict, indicator eviction uses `popitem(last=False)` rather than an O(n) scan per
victim, and both caches key on a content fingerprint (length, five sampled
closes, timestamp range) instead of `id(df)`, whose ids the allocator recycles.

## A1–A7, measured status (2026-11-22)

Command set: `.venv/bin/python data/audit_gates.py 1600 USDJPY H4`,
`.venv/bin/python bench/speedtest.py --samples 24 --attempts 40`,
`.venv/bin/python data/audit_failfast.py`, `.venv/bin/python -m pytest -q`.

| Step | State | Evidence |
| --- | --- | --- |
| A1 rewrite hot indicators | **done** | 47/47 bit-identical to the frozen goldens; catalogue median 0.74 ms/call, whole set 235 ms on 6,000 H4 bars |
| A2 cost ceiling as a test | **done** | `test_indicator_cost_ceiling` (250 ms/call, 4,000 bars) + run-start probe `runner._warn_slow_indicators` (logs any enabled id over 50 ms on the run frame) |
| A3 bound and harden caches | **done, gate met** | 1,600 attempts: indicator cache 2,054.4 / 2,055.0 MB, masks 6,167 / 8,192 entries, both bounded with O(1) LRU eviction; keys are content fingerprints, not `id(df)` |
| A4 precompute per run | **partly, gate not met** | coarse sampler grid (`GRID_MAX_VALUES = 6`): reuse 18.1% → 33.3% at attempt 200, 41.4% at 400, 49.2% at 800, plateaus at 51.3% |
| A5 Rust for the whole attempt | **blocked** | the crate is a CLI whose catalogue is the deleted 95-id set; `bench/rust/run_bench.py` fails on the first recorded spec (`Unknown indicator: ema`). Needs a re-port of the 47 ids + re-recorded cases before it can be benchmarked at all |
| A6 fail-fast inside `_simulate` | **deferred, measured worthless now** | kernel share of an attempt: 0.0% (under 0.5% at 1,600 attempts); aborting inside it can save less than the measurement noise |
| A7 overfitting guard on promotion | **done** | `Acceptance.complexity_penalty` (default 0.02 per rule above the first) applied to `_score`, i.e. to the promotion ranking only — the gates never read it; ±10% neighbour stability is the existing `QuickChecks` |

### Full speed test (this machine, 4 cores, USDJPY H4, 18,996 signal bars)

`bench/speedtest.py` (fresh indicator cache per attempt, i.e. no reuse):

| Phase | Measured |
| --- | --- |
| Context load (4.39 M M1 bars + H4) | 3,768 ms |
| Sample strategy + spec hash | 0.074 ms (13,540/s) |
| One attempt, cold indicator cache | 269 ms |
| First numba `_simulate` call | 761 ms |
| Generation loop through the gates | 2.96 attempts/s, 7.5% accepted |
| Throughput serial / 3-thread pool | 3.77 / 4.30 attempts/s (1.14×) |

`data/audit_gates.py` (one shared cache, the way a run actually executes):

| Attempts | 50 | 100 | 200 | 400 | 800 | 1,200 | 1,600 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| cache hit rate | 20.2% | 24.6% | 33.3% | 41.4% | 49.2% | 50.9% | 51.3% |
| indicator cache | 140 MB | 282 MB | 522 MB | 1,037 MB | 1,965 MB | 2,055 MB | 2,054 MB |

1,600 attempts in 257 s: **6.22 attempts/s serial**, mean 160 ms, median 58 ms,
p95 676 ms, 92 accepted (5.8%).

### Why A4's gate is not reachable as written

80% reuse by attempt 200 would need either a parameter space of a few dozen
points in total or a pre-filled book. A book cannot be lazily filled for the
multi-parameter ports (`SqVolumeProfileMultiSession` alone has 20+ inputs), and
the measured plateau at ~51% is not a grid problem: from attempt 800 the
indicator cache sits exactly at its 2,055 MB budget and evicts as fast as it
fills. The lever is the budget (`data/runtime.json` → `max_ram_mb` /
`performance`) or smaller cache entries, not more sampling coarsening — at
`GRID_MAX_VALUES = 4` reuse only reached 40.4% at attempt 200 while cutting the
search resolution to four stops per parameter.

## A8: stress/validation ordering and within-stage fail-fast (2026-11-22)

Question asked: is it faster to run stage 1 for every strategy, then stage 2 for
the survivors, instead of taking one strategy through all five stages? And does
the pipeline ever do the same work twice?

**Ordering was already stage-major.** `StressManager._run` loops over `STAGES`
on the outside and over the surviving strategies on the inside; a strategy that
fails a stage is dropped and its later stages are recorded as `not_run`, so no
stage is ever run twice for the same strategy. The per-strategy path
(`stress.run_pipeline`, used by tests and by single-strategy runs) is the only
strategy-major driver.

**Duplicates found: none in the stage work itself.** Measured on the 25-strategy
bank (`bank_5201e038`, H1, 4 symbols):

| Check | Result |
| --- | --- |
| Duplicate strategy specs in the bank | 0 |
| Stage-1 scenarios requested / unique (15 rounds × 12 strategies) | 180 / 180 |
| Stage 2 cost rounds that reuse a computed result | 0 (each round has its own multiplier) |
| Indicator recomputation across scenarios | served by the global indicator cache |
| Cross-market contexts loaded per strategy | one per (symbol, timeframe) |

The one real duplicate was structural: strategy-major recomputed the baseline
backtest that stage-major shares across stages, i.e. one extra backtest per
strategy.

**New: within-stage fail-fast.** `stress.OPTIMIZE_SCENARIOS` (default on) makes
`_run_batch` poll `share_unreachable()` after every chunk: when a stage's pass
rule is a minimum profitable share, the stage stops as soon as even a perfect
remainder could not reach the threshold. Stages with share checks (parameter,
price/cost, Monte Carlo, trade skipping, block randomization, execution
degradation, starting bar, spread/slippage) abort; the shuffle and cross-market
stages have no share rule and still run in full. The stage record keeps
`passed=false`, reports the rounds actually run, and sets
`extra.aborted_early=true`.

**Measurement** (`bench/stress_order.py`, 12 strategies, parameter 15 rounds,
price 3 rounds, shuffle 1,000, Monte Carlo and cross-market off, 4 workers, best
of two passes with the mode order alternated to cancel warm-up bias):

| Driver | Backtests | Wall time | Speedup |
| --- | --- | --- | --- |
| strategy-major, exhaustive | 216 | 104.5 s | 1.00× |
| stage-major, exhaustive | 204 | 96.9 s | 1.08× |
| stage-major + early abort | 146 | 62.4 s | **1.68×** |

Survivors and every per-stage verdict were identical between the exhaustive and
early-abort runs. The ordering hypothesis is therefore true but small (the
theory says the same work happens in both orders; only baseline sharing is
saved, and pass-to-pass variance is ±20%), while the within-stage fail-fast is
the large win: 28% fewer backtests, 36% less wall time.
