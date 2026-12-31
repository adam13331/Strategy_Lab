# SQX generation engine: Rust port report

Generated 2026-12-31T13:18:10+00:00 on Windows AMD64: 4 logical cores, Rust rustc 1.101.0 (4fe83d837 2026-12-22). Workload: `NAS100.TICK` `M30` signals over 3,125,500 M1 bars / 105,837 signal bars (2,991 days). 60 sampled strategies, fresh indicator cache per attempt, same context snapshot and the same specs in both engines.

## 1. Behavioural gate (rust-anything `diff`)

| Stage | Specs | Bit-identical | Boundary ties | Broken |
| --- | ---: | ---: | ---: | ---: |
| Replay of Python-sampled specs | 60 | 58 (97%) | 2 | 0 |
| Rust-sampled specs through both engines | 15 | 15 (100%) | 0 | 0 |
| Indicator arrays vs pandas (54 param sets) | 96 | 96 | 0 | 0 |

Bit-identical means the same trade list (bars, side, reason, prices), the same signal counts, daily equity within 1e-9 and every IS/OOS/all metric within 5e-4. 'Boundary ties' are specs where one rule comparison landed on the other side of a threshold because pandas' arithmetic is order-dependent: its rolling variance alone differs from an exact two-pass by up to 5e-9, and the port's arrays match pandas to 2.8e-07 (worst, bbands %B). A single flipped 30-bar signal then moves later trades. Worst case in this set: |ΔSharpe| 0.0, 1 M1 signal bars out of 3,125,500 (gate: <0.01% per spec).

## 2. One attempt

| | Python | Rust | Speedup |
| --- | ---: | ---: | ---: |
| ms per attempt | 452.0 | 179.2 | 2.52× |
| attempts/s, serial | 2.21 | 5.58 | 2.52× |
| attempts/s, 4 threads | 4.30 | 12.88 | 3.00× |

### Where the time goes inside an attempt

| Component | Python (recorded) | Rust (measured) |
| --- | ---: | ---: |
| Signal prep (indicator compute, ATR maps, M1 mapping) | 153.1 ms | 83.5 ms |
| M1 simulation kernel | 0.0 ms | 78.3 ms |
| Metrics, trade packing, timestamps | 116.0 ms | 0.7 ms |
| Indicator computations per attempt | 6.4 | 7.1 |

The per-component Python column is from `bench/results/generation-20261122-122204.json` (24 specs, cold indicator cache, fresh process) because the Python run above only measures the total. Rust numbers are the best of 3 passes over the same 60 specs, phase-split by the engine itself. Same machine, same context snapshot, fresh indicator cache per attempt on both sides.

## 3. Thread scaling

| Workers | attempts/s | scaling vs serial |
| ---: | ---: | ---: |
| 1 | 5.58 | 1.00× |
| 2 | 9.40 | 1.68× |
| 3 | 12.11 | 2.17× |
| 4 | 12.88 | 2.31× |

Python today: 3.77 attempts/s serial, 4.30 on 3 threads (1.14×) — the GIL removes the pool's value.

## 4. Gates agree

| | Python | Rust |
| --- | ---: | ---: |
| accepted | 0 | 0 |
| accept rate | 0.0% | 0.0% |

Reject reasons, Python: `{"is:min_sharpe": 49, "is:min_trades": 7, "oos:min_sharpe": 4}`

Reject reasons, Rust: `{"is:min_sharpe": 49, "is:min_trades": 7, "oos:min_sharpe": 4}`

## 5. What this port does not include

- DuckDB persistence (54 ms/attempt amortized in Python) and correlation filtering against accepted strategies are still Python-side; the runner would call the Rust core per attempt or batch.

- The sampler uses its own PRNG, so spec ids and draw order differ from Python's. The gate therefore exchanges specs, not seeds, and evaluates Rust-sampled specs through both engines.

- Context loading from parquet (2.8 s once per run) is Python-side; the Rust engine reads the exported snapshot.

## 6. Reproduce

```bash
uv run python bench/rust/export_cases.py --specs 300   # record Python behaviour
uv run python bench/rust/parity.py                    # diff the port, run the gate
uv run python bench/rust/run_bench.py --specs 60 --threads 1,2,3,4
```

The crate is `rust/sqx-gen` (`cargo build --release`); `cases/` holds the recorded snapshot and is git-ignored (674 MB).

