# SQX generation-engine speedtest and Rust projection

Generated 2026-11-21T09:33:41+00:00 on Linux x86_64: 4 logical cores, Python 3.12.3, numba 0.68.1, numpy 2.5.5, duckdb 2.0.0.

Workload: `USDJPY` H4 signals over 4,392,425 M1 bars / 18,996 signal bars (11.79 years, 3,687 days). 24 sampled strategies per timing pass, 40 attempts in the generation loop, 2 reps.

## Generation-engine measurements

| Phase | Measured |
| --- | --- |
| Context load (M1 + H4 parquet, arrays, session masks) | 6091 ms |
| Sample strategy + spec hash | 0.147 ms (6800/s) |
| One attempt, cold indicator cache | 387.8 ms |
| One attempt, shared indicator cache | 455.7 ms |
| First numba `_simulate` call (JIT compile) | 547 ms |
| Persistence batch of 25 | 1223 ms insert + 35 ms run update (48.9 ms/attempt amortized) |
| Generation loop (backtest + gates) | 1.48 attempts/s, accept rate 2.5% |
| Throughput, serial | 2.39 attempts/s |
| Throughput, 3-thread pool | 2.21 attempts/s (0.93× scaling) |

## Cost of one attempt

Indicator/ATR computations per attempt (sampled rules + policies): 6.3; the shared-cache pass keeps 134 computed arrays.

| Component | ms | Share |
| --- | --- | --- |
| Sampling + spec hash | 0.1 | 0% |
| Signal prep (indicator compute, ATR maps, M1 mapping) | 108.8 | 25% |
| M1 simulation kernel (numba, nogil) | 0.0 | 0% |
| Metrics, trade packing, timestamps | 279.0 | 64% |
| Persistence | 48.9 | 11% |
| **Total per attempt** | **436.9** | 100% |

Reject reasons in the measured funnel: is:min_trades 22, is:min_sharpe 12, is:stagnation 4, oos:min_sharpe 1, accepted 1.

## If the engine were Rust

Assumed per-component speedups (low/mid/high) are in the appendix; each scenario rewrites only its listed components and leaves the rest at the measured cost. Wall clock is for 200 accepted strategies at this run's 2.5% accept rate (8000 attempts), measured on only 40 attempts, so the accept rate itself carries small-sample uncertainty.

Measured today: 2.39 attempts/s serial, 2.21 attempts/s on 3 threads (0.93× scaling — the loop is GIL-bound in Python). The Rust pool columns assume 2.7× scaling without the GIL.

### A. hot path only (signals + metrics in Rust)

| Case | ms/attempt | Speedup | attempts/s | Rust pool attempts/s | 200 accepted, serial | 200 accepted, pooled |
| --- | --- | --- | --- | --- | --- | --- |
| low | 186 | 2.35× | 5.39 | 14.55 | 24.7 min | 9.2 min |
| mid | 117 | 3.72× | 8.52 | 23.01 | 15.6 min | 5.8 min |
| high | 83 | 5.25× | 12.02 | 32.46 | 11.1 min | 4.1 min |

Baseline for comparison: 388 ms/attempt, 2.39 attempts/s serial, 58.2 min for 200 accepted today.

### B. attempt loop in Rust (sample + signals + sim + metrics)

| Case | ms/attempt | Speedup | attempts/s | Rust pool attempts/s | 200 accepted, serial | 200 accepted, pooled |
| --- | --- | --- | --- | --- | --- | --- |
| low | 186 | 2.36× | 5.39 | 14.56 | 24.7 min | 9.2 min |
| mid | 117 | 3.73× | 8.53 | 23.04 | 15.6 min | 5.8 min |
| high | 83 | 5.26× | 12.04 | 32.51 | 11.1 min | 4.1 min |

Baseline for comparison: 388 ms/attempt, 2.39 attempts/s serial, 58.2 min for 200 accepted today.

### C. attempt loop + persistence in Rust

| Case | ms/attempt | Speedup | attempts/s | Rust pool attempts/s | 200 accepted, serial | 200 accepted, pooled |
| --- | --- | --- | --- | --- | --- | --- |
| low | 186 | 2.36× | 5.39 | 14.56 | 24.7 min | 9.2 min |
| mid | 106 | 4.13× | 9.44 | 25.50 | 14.1 min | 5.2 min |
| high | 59 | 7.46× | 17.07 | 46.08 | 7.8 min | 2.9 min |

Baseline for comparison: 388 ms/attempt, 2.39 attempts/s serial, 58.2 min for 200 accepted today.

## How to read this

- The simulation kernel is 0% of an attempt and is already compiled by numba. If the Python side became free and the kernel stayed as it is, attempts/s could rise by at most None×; the realistic range is the 2–7× in the tables, because the kernel cost is the floor.

- Today the 3-thread pool buys only 0.93× because signal preparation and metrics hold the GIL; only the numba kernel releases it. Moving the whole attempt into Rust makes the pool the main lever: on these 4 cores a GIL-free pool is worth roughly another 2.7× on top of per-attempt gains.

- rust-anything's 3–20× figures are for glue-heavy work called in batches. A PyO3 call per indicator would burn much of that in boundary crossing; the model assumes one batched call per attempt, as its docs recommend ('find the loop worth moving, and move it').

- The pooled column is an assumption, not a measurement: today the 3-thread pool gains nothing (0.96×), because everything except the numba kernel runs under the GIL. A Rust core would need its own worker pool (rayon or std threads) to reach the assumed 2.7× scaling.

- Excluded: correlation filtering against already-accepted strategies, result-file writes per accepted strategy and the web UI. Correlation cost grows with the accepted list and is small at the sizes measured.

- These are estimates from measured shares, not a Rust build. The verification path is rust-anything on one unit at a time: `record` the engine functions, `bridge` the crate, write the port, `diff` every recorded case, `bench` against this script, then `gate`.

## Appendix: assumed speedups

| Component | Low | Mid | High |
| --- | --- | --- | --- |
| sampling | 3.0× | 8.0× | 15.0× |
| signals | 2.5× | 5.0× | 10.0× |
| simulate | 1.0× | 1.15× | 1.35× |
| overhead | 3.0× | 6.0× | 12.0× |
| persist | 1.0× | 1.3× | 2.0× |
