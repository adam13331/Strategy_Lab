# Strategy Lab: speed improvements if the hot path is ported to Blood

**Status:** research note (not a plan of record). Blood is pre-alpha (0.0.22); see §7.
**Baseline (this repo):** `bench/RUST-PORT-REPORT.md`, `docs/FAIL-FAST-AUDIT.md`, `docs/SPEED-AND-MT5-PARITY-PLAN.md`.

---

## 1. Executive summary

Strategy Lab spends 93% of an attempt in two places: signal prep (indicator compute, ATR maps, M1 mapping) at 49% and metrics/trade packing at 44%. The M1 simulation kernel is 4%. Python is GIL-bound, so a 3-thread pool scales 0.96×.

A Rust port already exists and measures **9.64× per attempt** (1296 ms → 134.5 ms) and **18.9× pooled** on 3 threads, with 87% bit-identical results. Blood is a new systems language (Anomaly, Dec 2026) that targets the same niche (native code, no GC, ownership, parallelism) and publishes similar or larger wins in some workloads.

Conclusion: **Blood is not needed to hit the speed target.** The Rust port already clears the "10 attempts/s" goal. Blood's realistic value here is (a) a possible *second* backend that is easier to write than Rust (no lifetime annotations), (b) much faster developer iteration (incremental `blood check` ~0.2 s on 3.6 M lines), and (c) memory and WASM advantages. It should be treated as an experiment, not a rescue.

---

## 2. Where an attempt spends its time (measured)

Source: `bench/results/generation-20261119-120418.json`, USDJPY M30 over 4,392,425 M1 bars / 146,979 signal bars.

| Component | ms/attempt | Share |
| --- | ---: | ---: |
| Sampling + spec hash | 0.06 | 0% |
| Signal prep (indicator compute, ATR maps, M1 mapping) | 650.8 | 49% |
| M1 simulation kernel (numba, `nogil`) | 50.0 | 4% |
| Metrics, trade packing, timestamps | 581.1 | 44% |
| **Backtest + gates** | **1281.9** | 100% |

After the A1 indicator rewrite (numba kernels, 47 SQX ports), the mean attempt is ~160 ms with a shared cache, and `compute` is still ~91% of wall clock. So the lever is still indicator math and metrics, not the kernel.

---

## 3. What Blood is (relevant facts)

Published by Anomaly (team behind OpenCode), MIT, first public release 2026-12-22, version 0.0.22 as of 2026-12-24.

- Compiles to native code via Clang/LLVM and to WebAssembly.
- Memory safety checked at compile time: **no garbage collector, no lifetime annotations**, ownership checked at compile time.
- **Typed algebraic effects**: functions declare the services they use (file system, clock, RNG). The compiler resolves service calls at compile time. This makes functions testable by swapping services.
- **Incremental checks**: `blood check` reuses earlier results; `blood test` skips tests whose results cannot have changed. On Blood's own 3.6 M-line codebase, checking a one-line change to a compiler function takes ~0.2 s.
- **Structured concurrency**: tasks can race, run in parallel, or have a time limit; a scope waits for all of its tasks before returning.
- **Compile-time code generation** via `@derive` (JSON, CLI, HTTP).
- **Small WebAssembly**: benchmark module 25–27% smaller than the Rust version after gzip.
- Built-in verification: property-based testing and model checking (`verify` library).

Published benchmark highlights (self-published, contested; see §7):

- bgrep vs ripgrep: 2.37× faster on a 50 MB log regex search; 2.0× on a 472 MB log.
- 1BRC: pure memory-safe `blood-rel` completes in 2.432 s vs 1.983 s for C, but with ~714× lower peak RSS.
- Data infra (CDC): 462 ms vs 11.09 s for tuned Redpanda Connect (24×) on 4 threads; one Blood thread beats four tuned Redpanda Connect threads by 13×.
- Compile scale: warm no-op check 28.1 ms vs cargo check 179.2 ms (6.4×); comment edit → check 50.4 ms vs 7.93 s (157×).
- CLBG kernels: ~0.98× vs clang (essentially tied).

---

## 4. Improvements Blood could add here

Mapped to the existing programme (A1–A7, S0–S5).

### 4.1 Native, GC-free kernels (runtime speed)

Blood compiles to native code with no garbage collector. The indicator kernels (fisher, supertrend, hma, aroon, wma, kama) are the 71% of generation wall clock and are currently Python loops or numba. A Blood port would:

- Remove Python interpreter and pandas scalar overhead from the hot indicators (same gain as Rust: 136× on fisher measured in this repo).
- Remove GC pauses from the Monte Carlo / price-permutation stage of the stress pipeline, which today allocates many synthetic paths. Tail latency (p95) is 676 ms vs 58 ms median; a GC-free backend would flatten that.
- Expected: comparable to Rust's 9.6× per attempt, i.e. ~130 ms/attempt, ~7.5 attempts/s serial.

Blood has no measured advantage over Rust here; both are native and GC-free. The gain is "same as Rust, different implementation".

### 4.2 GIL-free structured concurrency (throughput)

Python's 3-thread pool scales 0.96× because indicator math holds the GIL. Rust's Rayon pool scales 1.94× on 4 cores. Blood's structured concurrency (scopes that wait for all tasks) is language-level and ownership-checked, so data races are prevented at compile time rather than by a runtime lock.

- Expected scaling: similar to Rust, ~2× on 4 cores, ~15 attempts/s pooled.
- Benefit over Rust: no `unsafe`/`Send`/`Sync` annotations; the compiler proves safety. This lowers the porting cost for the remaining 47 indicators and the metrics code.

### 4.3 Memory efficiency (cache longevity)

The indicator cache hits a 2,055 MB budget around 800 attempts and then evicts as fast as it fills, capping reuse at ~51%. Blood's 1BRC result shows ~714× lower peak RSS than C for a similar scan workload, implying much smaller per-entry overhead.

- If Blood entries are smaller, the same budget holds more entries, reuse rises above 51%, and the 2.8× convergence from caching survives longer (the A3/A4 goal).
- Rough estimate: if RSS per cached mask drops 2–4×, the plateau moves from ~800 to ~2,000–3,000 attempts. Not measured; this is the hypothesis to test.

### 4.4 Incremental compilation (developer speed, not runtime)

`blood check` reuses earlier results and takes ~0.2 s for a one-line change on 3.6 M lines. Cargo's warm no-op check takes ~179 ms on a smaller crate, and a body edit → check takes ~541 ms–7.57 s depending on module. Blood's incremental model is reported as 6–157× faster on these workflows.

- For Strategy Lab this affects CI and local iteration, not generation throughput.
- Value: faster porting and review cycles while moving the 47 indicators and metrics into a compiled backend.

### 4.5 WebAssembly target (distribution)

Blood's benchmark module is 25–27% smaller than Rust's after gzip, with zero `unsafe` and overflow traps on by default. Strategy Lab's UI is React on Vite.

- A Blood-compiled WASM module could run a *prefilter* (cheap TF-only signal masks) in the browser, offloading work from the Python server. This matches S5 "coarse-to-fine" and "multi-symbol search".
- Caveat: the engine needs ~4.4 M M1 bars per symbol (~200 MB), so browser prefiltering is limited to small subsets; the main value is the size reduction for any shipped binary.

### 4.6 Algebraic effects (testability and determinism)

Functions in Blood declare the services they use (file system, clock, RNG). The compiler resolves these calls at compile time, and tests can swap the implementation.

- The simulation kernel depends on an RNG (sampling), a clock (timestamps), and file I/O (parquet). With effects, each becomes an injectable service, so the kernel can be tested with a deterministic RNG and a fixed clock without mocking globals.
- This directly supports the parity gate (`bench/rust/parity.py`) and the golden-strategy fixtures: deterministic replay becomes a language feature, not a convention.

### 4.7 Built-in verification (correctness)

Blood ships property-based testing and model checking (`verify`). The simulation kernel has invariants that are currently checked only by tests: SL before TP in a bar, no overlapping trades, non-negative equity, forced close at the split bar, cooldown respected.

- Model checking could prove these invariants over a finite model of the bar walk.
- Value: catches regressions in the port before they reach the parity gate. This is the strongest *unique* argument for Blood over Rust here, because Rust has no equivalent in the toolchain today.

---

## 5. Proposed experiment (not a migration)

Follow the same `record → port → diff → bench → gate` loop already used for Rust (`bench/rust/`).

1. **Pick one kernel**: the fisher indicator (single worst, 25.1% of wall clock, 136× already measured as a numba rewrite). Port it to Blood as a standalone binary reading the same `context.bin` snapshot.
2. **Gate**: bit-identical output vs the Python golden on the recorded frames (tolerance 1e-5, matching the Rust gate).
3. **Bench**: ms/call on the H4 frame, cold and warm, vs numba and Rust.
4. **Decide**: only if Blood beats or matches Rust *and* the port is materially smaller/simpler, consider porting the full indicator set. Otherwise stop.

Do not port metrics, the runner, or persistence first; those are Python-side by design (DuckDB single writer).

---

## 6. Expected gains summary

| Lever | Current (Python) | After Rust (measured) | After Blood (estimated) |
| --- | ---: | ---: | ---: |
| ms/attempt, serial | 1281.9 | 134.5 | ~130 (no advantage expected) |
| attempts/s, serial | 0.77 | 7.51 | ~7.5 |
| attempts/s, 4 threads | 0.77 | 14.56 | ~15 |
| ms/attempt, shared cache mean | 160 | n/a | ~150 |
| Indicator cache plateau (attempts) | ~800 | n/a | ~2,000–3,000 (hypothesis) |
| Dev check time, one-line change | seconds (pytest) | ~0.5–7 s (cargo) | ~0.2 s (claimed) |
| WASM module size | n/a | baseline | 25–27% smaller (claimed) |

Blood does not beat Rust on raw throughput on the evidence available. Its advantages are developer speed, memory, WASM size, testability via effects, and verification.

---

## 7. Risks and caveats (read before acting)

- **Pre-alpha**: Blood 0.0.22. The developers state the ownership checker still accepts some unsafe programs, and cryptography/TLS are unaudited. Do not use for production data or secrets.
- **Windows is experimental**: this project runs on Windows (the dev machine is Windows 11). Blood's Windows target is marked experimental; the Linux/macOS paths are the tested ones.
- **No Python interop**: there is no PyO3-equivalent. Integration means a C-ABI boundary (ctypes/cffi) or a standalone binary exchanging files, like `rust/sqx-gen`. Either adds friction the Rust port does not have.
- **Self-published benchmarks**: the headline numbers (2.37× ripgrep, 24× Redpanda Connect, 714× RSS) come from Anomaly's own repos or sympathetic posts. Independent re-runs (bitdoze, nexuain, Sulat) show mixed results: bgrep loses on small files (37 ms startup), LZ4 is slightly slower, JSON is inconclusive, and the 1BRC Blood arm is slower on wall clock than C/Rust. Treat all Blood numbers as "to be verified on our own machine".
- **Ecosystem**: no DuckDB, Arrow, or Parquet bindings are known for Blood. Context loading (2.8 s once per run) would have to stay in Python or be reimplemented.
- **Cost of a second backend**: maintaining Rust *and* Blood indicator implementations doubles the parity surface. The FAIL-FAST audit's lesson (A1) was to shrink the parity surface, not grow it. A Blood port should *replace* the Rust experiment, not sit beside it.

---

## 8. Recommendation

1. Do not migrate Strategy Lab to Blood now. The Rust port already meets the speed target (7.5 attempts/s serial, 14.6 pooled) and is wired into the existing record/parity/bench workflow.
2. Run the §5 experiment (fisher in Blood) on Linux, on this repo's recorded frames, and measure. This costs a few days and produces a defensible number.
3. If Blood matches Rust and is materially simpler to write (no lifetimes), consider making Blood the *single* compiled backend and retiring the Rust crate, to keep one parity surface.
4. If Blood does not match, keep Rust and close the experiment. Either way, keep Python as the reference implementation behind `SQX_ENGINE=python`.
5. Revisit when Blood reaches a stable release with Windows support and a C-ABI/FFI story, and when independent benchmarks confirm the throughput and memory claims.

---

## 9. Sources

- Blood repository and docs: https://github.com/anomalyco/blood (dev branch), https://blood-lang.org
- Blood benchmarks: https://github.com/anomalyco/blood-benchmarks
- Blood 0.0.19 release notes: https://github.com/anomalyco/blood/releases/tag/v0.0.19
- Independent write-ups: bitdoze.com (2026-12-24), flaviocopes.com (2026-12-24), linuxiac.com (2026-12-25), nexuain.com (2026-12-24), nihardaily.com (2026-12-26), sangeetmishra.in (2026-12-25)
- This repo: `bench/RUST-PORT-REPORT.md`, `bench/RUST-PORT-PLAN.md`, `docs/FAIL-FAST-AUDIT.md`, `docs/SPEED-AND-MT5-PARITY-PLAN.md`, `docs/rewrite-plan.md`, `MAP.md`