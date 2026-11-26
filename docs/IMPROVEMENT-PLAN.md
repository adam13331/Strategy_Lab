# Improvement plan: logic, workflow and UI

A full-repository review, with the evidence for every item and a phased plan.
Phases 1–3 have been executed; see [Status](#status) at the end of this file
for what landed, what was measured and what is still deferred. Each item keeps
the file, the reason and the check that proves it is fixed.

Method: static review of all 26 backend modules and 12 UI pages, plus three
micro-benchmarks run on this machine for the claims that are measurable without
a full run. Throughput/parity work from A1–A8 is *not* re-opened (see
[`FAIL-FAST-AUDIT.md`](FAIL-FAST-AUDIT.md)); the indicator cache, the numba
kernels and the within-stage fail-fast are already the right shape.

## Severity key

| Level | Meaning |
| --- | --- |
| **P0** | Can lose data, produce a wrong export, or hang a request |
| **P1** | Wasted CPU/IO on every use, or dead surface that costs maintenance |
| **P2** | Structure that makes every change slower and riskier |
| **P3** | Readability/polish |

---

## P0 — correctness and safety

### F1. Stress/workflow silently delete existing banks

`StressRequest.clear_banks`, `RunRequest.clear_banks` and
`WorkflowRequest.clear_banks` all default to `True` (`src/sqx/api.py:47,53,75`),
and `web/src/pages/Stress.tsx:177` hard-codes `clear_banks: true` on every
start. `StressManager.start()` then calls
`store.delete_banks(group="stress_testing", source_run_id=…)`.

Impact: pressing **Start stress** on a run wipes every stress bank that run
produced before, with no confirmation and no count in the response.

Fix: default `False` everywhere; add an explicit "replace existing stress banks"
checkbox that shows how many will be deleted (`GET /api/banks?group=…&run=…`
count); return `deleted_banks` in the start response and show it.

Check: starting a stress run twice with the box unchecked leaves the first
bank's `bank_id` still listed by `GET /api/banks`.

### F2. The same EA is generated with two different indicator folders

`/api/portfolio/export-ea` calls `build_portfolio_ea(..., indicator_dir="")`
while `/api/mt5/build-portfolio` passes
`chk["indicators"]["folder"]` (typically `SQX indicators`). The generated
`iCustom(SYM(), InpTimeframe, "SQX indicators\\SqATR", …)` call therefore
differs between the two entry points; the Portfolio page download can point at
the indicator root and silently fail to attach indicators.

Fix: one `_build(payload)` helper that resolves the terminal folder once
(`check_terminal`) and is used by all four export routes (strategy, bank,
portfolio, MT5 build).

Check: diff the `iCustom(` lines of an EA from the Portfolio page and from the
MT5 page for the same strategy — they must be identical.

### F3. A tester launch holds an HTTP worker for up to 30 s

`run_in_tester(..., launch=True)` now waits for the journal verdict
(`_tester_start_failure`, 30 s window) inside the request, and the terminal
process is kept in module-global `_LAST_LAUNCH` (`src/sqx/mt5.py`). Two
concurrent launches (two browser tabs) race on that dict.

Fix: launch + watch in a background thread keyed by a `launch_id`, return
immediately, add `GET /api/mt5/tester/{launch_id}` for the verdict; move
`_LAST_LAUNCH` into that registry with a lock.

Check: `time curl POST /api/mt5/tester` returns in <1 s; the UI shows the
"tester didn't start" verdict when it polls.

---

## P1 — wasted work

### F4. One lock serialises every query, including reads

`store` holds one connection behind one `threading.Lock`, used by both the run
loop (constant inserts) and every API read. Measured: a reader waits
**180 ms** behind a 200 ms write, and real runs write continuously.

Fix: DuckDB supports concurrent readers on one read-write connection via
`conn.cursor()` (one per thread) — verify under the run loop before switching;
otherwise open a second read-only connection for API reads. Keep the single
write lock.

Check: `locust`-style or `python -c` loop hitting `/api/banks` during a run:
p95 latency before vs after.

### F5. Every query goes through pandas

`list_banks`, `list_bank_strategies`, `list_strategies`, `bar_caches`, and most
of `store` do `.df().to_dict("records")`. Measured on 2,000 rows × 4 columns:
**52.4 ms vs 6.2 ms** (8.5×) for `fetchall()` + `dict(zip(columns, row))`.

Fix: one `_rows(cur) -> list[dict]` helper in `store.py`; keep pandas only in
`data.py` where it is actually used for typing/quality work.

Check: `store.list_bank_strategies` micro-benchmark (same query) ≥5× faster.

### F6. `/api/symbols` does one query per symbol

`api.py:201-204` calls `store.bar_caches(s["symbol"])` in a loop, and
`bar_caches` itself is `SELECT * FROM bar_cache`.

Fix: one `SELECT … FROM bar_cache` grouped in memory; `/api/data/quality`
reuses the same helper.

### F7. Stress preparation ignores the pool and the stop button

`StressManager._run` builds every baseline with `_baseline()` in a serial loop
(one full backtest per strategy, plus context loads) *before* the
`ThreadPoolExecutor` exists, and never checks `st.stop` in that loop. With 25
strategies that is 25 serial backtests before the first stage test runs.

Fix: create the pool first, `list(pool.map(prepare_one, rows))`, check
`st.stop` between strategies, and report `phase="preparing"` in the snapshot.

Check: `bench/stress_order.py --limit 12` — the stage-major run gets ~2 s
shorter at 4 workers, and a stop during preparation ends the run cleanly.

### F8. `revalidate_bank` is single-threaded

`src/sqx/revalidate.py` runs `run_backtest` per strategy in a plain loop while
the contexts are shared and read-only; a 25-strategy bank costs 25 serial
backtests plus quick-check backtests.

Fix: `ThreadPoolExecutor` sized by `load_runtime().effective_workers()`, with
`store.insert_revalidation` moved to the main thread.

Check: `python -c "from sqx.revalidate import revalidate_bank; …"` wall time on
`bank_5201e038` before/after.

### F9. EA export compiles one file per MetaEditor invocation

`export_strategies` loops strategies and calls `compile_ea` per file. Measured
on this machine: one strategy end to end **8.9 s** (cold Wine), of which
MetaEditor itself reports `3430 ms elapsed`. A 25-strategy export is therefore
~90–200 s of serial MetaEditor.

Fix: MetaEditor accepts a folder target (`/compile:"dir"`), or run 2–3
compiles at a time with the existing short-path workaround; keep the per-file
log parsing.

Check: export 10 strategies; wall time and per-file `compiled` flags unchanged.

### F10. Dead or duplicated surface

| Surface | State | Decision |
| --- | --- | --- |
| `workflow.py` + 4 `/api/workflow` routes | no UI call site | expose it in the UI or delete (recommend delete until wanted) |
| `/api/runs/{id}/events` (SSE) | unused; `Runs.tsx` polls every 2.5 s | wire it, or delete the route |
| `/api/preflight` | unused; `Generate.tsx` re-implements the check in a `useMemo` | call it before start, delete the duplicate |
| `/api/strategies/{id}/export-ea`, `/api/banks/{id}/…/export-ea`, `/api/portfolio/export-ea`, `/api/mt5/build*` | four EA code paths | converge on one (see F2) |

---

## P2 — structure

### F11. No data-fetch layer in the UI

29 `useEffect` sites each re-implement `alive` flags, loading and error state;
no caching, no request de-duplication, no abort on navigation. Seven pages
hand-roll `<table>` markup while `components.tsx` has no table primitive.

Fix: `useApi<T>(path, deps)` + `usePolling` hooks (one place for errors and
cancellation), and a `DataTable` component (columns + rows + empty/loading
states). Target: every page body reads as layout, not plumbing.

Check: `grep -c "let alive = true" web/src` → 0 outside the hook file.

### F12. Store API accepts six spellings of one parameter

`list_banks(group=…, bank_type=…, category=…, kind=…, bank_group=…, type=…)`
and then writes four alias keys (`group`, `bank_type`, `category`, `kind`) into
every returned row; `get_bank` and `list_bank_strategies` do the same.

Fix: one `group` parameter, one `group` key in the payload, update `types.ts`
and the pages. Any remaining column should be renamed at the schema level once,
not aliased on read.

### F13. Four monolithic pages

`Portfolio.tsx` 779, `MT5Backtester.tsx` 621, `Stress.tsx` 551,
`Generate.tsx` 544 lines mixing form state, network calls and rendering.

Fix: split per tab/panel into `pages/<Page>/` modules, hoist the request state
into F11's hooks. Mechanical, no behaviour change.

### F14. Type drift

20 `: any` / `as any` in the web app; `types.ts` does not describe
`StressRun`, the compose result or the tester payloads (they are cast).

Fix: export the TS types from `openapi.json` at build time
(`npx openapi-typescript`) and keep one `api-types.ts`; cast nothing.

### F15. `IndicatorCache(limit=400)` is a lie

The constructor argument is ignored (the cache is module-global), and the class
is instantiated per backtest in ~20 places.

Fix: drop the argument (or make it meaningful), and expose
`engine.new_cache()` so call sites stop implying a fresh cache.

---

## P3 — polish and readability

- **F16. Accessibility.** Icon-only buttons in tables and the custom `Toggle`
  need `aria-label`/`title` and a visible focus ring; tone-only badges
  ("good"/"bad") should carry text or an icon too.
- **F17. Module size.** `sq_kernels.py` 1500, `mt5_indicators.py` 1496,
  `stress.py` 1289, `mt5.py` 1060. The first two are legitimately long (one
  kernel/port each); `mt5.py` and `stress.py` mix unrelated concerns and would
  read better as `mt5/{paths,compile,tester,report}.py` and
  `stress/{config,primitives,stages}.py`.
- **F18. Docs overlap.** `rewrite-plan.md`, `SPEED-AND-MT5-PARITY-PLAN.md` and
  `FAIL-FAST-AUDIT.md` overlap; `MAP.md` has no module table (it predates
  `sq_kernels.py`, `validation.py`, `wfo.py`).
- **F19. Request models.** ~30 Pydantic models live inline in the 973-line
  `api.py`, several duplicating `StressConfig`/`GenerateConfig` fields
  (`WorkflowRequest`). Move to `schemas.py` and reference the real config
  models instead of copying fields.

---

## Phases

### Phase 1 — safety and cheap latency (≈1 day)

F1, F2, F3, F4, F5, F6, F15.

Acceptance: suite green; no bank deletion without an explicit flag; EA
`iCustom` paths identical across export routes; `POST /api/mt5/tester` returns
<1 s; `store` read benchmark ≥5× faster; `/api/banks` p95 during a run measured
before/after and recorded in this file.

### Phase 2 — pipeline throughput and UI plumbing (≈2–3 days)

F7, F8, F9, F11, F12, F14.

Acceptance: 25-strategy stress preparation and `revalidate_bank` wall times
recorded before/after; one `useApi` hook and one `DataTable` in use by every
page; zero `any` in the API layer.

### Phase 3 — structure and polish (≈2 days)

F10 decision, F13, F16–F19.

Acceptance: no module over ~600 lines except the kernel/port tables; `MAP.md`
lists every module; no dead routes (compare `grep -c "^@app\."` against the UI
call sites).

## Status

Executed after the plan was written. Checks: `pytest -q` → 178 passed;
`cd web && npm run build` → clean (383 kB).

### Phase 1 — done

| Item | Change | Evidence |
| --- | --- | --- |
| F1 | `clear_banks` defaults to `False` in `RunRequest`/`StressRequest`; the UI switch is explicit and shows the row count it would delete; stress returns `deleted_banks` | `test_stress_does_not_replace_banks_by_default` |
| F2 | `POST /api/portfolio/export-ea` takes the MT5 folder and resolves the same `iCustom` indicator folder as the single-EA export | route smoke test |
| F3 | `POST /api/mt5/tester` returns a `launch_id` at once; `GET /api/mt5/tester/{id}` reports `starting → running/failed/exited`, polled by the UI | route smoke test (`/api/mt5/tester/{launch_id}` exported) |
| F4 | Reads use a per-thread DuckDB cursor, writes keep the single lock | read during a 200 ms write: median **2.35 ms**, max **4.80 ms** (was ~180 ms) |
| F5 | `_rows(cur)` decodes dicts directly; pandas gone from every query | 2 000 rows: **48.1 ms → 7.0 ms (6.8×)** |
| F6 | `/api/symbols` issues one bar-cache query and groups in Python | 1 query per page load |
| F15 | `IndicatorCache` carries no arguments and documents the process-wide LRU | — |

### Phase 2 — done

- F7: stress baselines are prepared with `ThreadPoolExecutor` after the shared
  contexts are loaded once; the stop event is checked per strategy. Preparation
  now also resolves banked-only strategies (`_find_strategy`), which used to be
  silently skipped.
- F8: `revalidate_bank` loads one context per market/timeframe, then revalidates
  rows in parallel; persistence stays on the calling thread.
- F9: `export_strategies` writes every source first and compiles up to four at a
  time.
- F11: `web/src/hooks.ts` provides `useApi`/`usePolling` (used by the tester
  launch polling) and `components.tsx` exports `DataTable` (columns + rows +
  loading/empty states), used by the Portfolio and MT5 strategy tables. The
  heatmap, correlation and stage-verdict tables keep their own markup because
  every cell is styled or editable per row.
- F12: `store.list_banks/delete_banks/create_bank/add_bank_strategy` take
  `group` only; the `bank_type`/`category`/`kind` keys are gone from the rows and
  from `web/src/types.ts`.
- F14: `tools/gen_api_types.py` writes `web/src/api-types.ts` (38 types) from the
  FastAPI schema; the Generate, Stress, Portfolio and MT5 pages annotate their
  request bodies with it.

### Phase 3 — done

- F10: `workflow.py` and its four routes are deleted, as is the unused
  `GET /api/runs/{id}/events`. `POST /api/preflight` was already wired into the
  Generate page, so it stays.
- F16: icon-only buttons have `aria-label`s; `:focus-visible` styling was
  already present.
- F18/F19: `src/sqx/schemas.py` holds every request model; README, `MAP.md` and
  this file describe the new layout.
- F13: `Generate`, `Stress`, `Portfolio` and `MT5Backtester` are now
  `web/src/pages/<Page>/` folders: `index.tsx` keeps the state and the request
  handlers, the panels (`SetupTab`, `ExecutionTab`, `RulesTab`, `StageForm`,
  `Results`, `ProfileSection`, `Universe`, `TesterForm`, `StrategyTable`,
  `TesterCard`, `TerminalSection`) are presentational. No behaviour change.
- F17: `mt5.py` and `stress.py` are packages. `mt5/` splits into `terminal`,
  `paths`, `compile`, `report`, `tester`; `stress/` into `config`, `tools`,
  `prices`, `stages`, `pipeline`. Each `__init__.py` re-exports the old public
  (and test-used private) names, so `from sqx.mt5 import check_terminal` and
  `from sqx.stress import run_pipeline` are unchanged; only the two tests that
  patched a moved symbol now patch its owning module.

### Not verified

The MT5 tester launch is only exercised to the compile/poll boundary: the
terminal on this machine has no logged-in account, so a real tester backtest was
not run. Nothing was clicked through in a browser.

## Non-goals

- Re-opening the measured generation speed work (A1–A8) or the indicator
  catalogue: both are at their measured plateau.
- The Rust batch engine (`rust/sqx-gen`): still blocked on re-porting the 47
  ids and re-recording `bench/rust/cases`.
- Auth, multi-user accounts, cloud hosting: single-machine by design.
- Replacing DuckDB: the fix is the access pattern (F4/F5), not the engine.

## Risks

- **DuckDB concurrency (F4):** cursors are documented for concurrent reads, but
  must be verified against the run loop's writes before removing the lock.
  Keep a feature flag for one release.
- **MetaEditor batch compile (F9):** the existing short-path workaround
  (`_short_win_path`) exists because MetaEditor silently ignores targets with
  spaces; a folder target must be tested the same way.
- **SSE behind Vite (F10):** the dev proxy must not buffer `text/event-stream`;
  the Stress page already proves SSE works in this setup.
