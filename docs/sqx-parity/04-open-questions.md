# 04 — Open questions and recorded approximations

Every item here is either unverified or a deliberate approximation in
`src/sqx/metrics.py`. None of them is silently papered over in code: each has a
comment or a matching entry in `UNSUPPORTED`.

## Needs verification against the running app

1. **`EODExitTime` / `FridayExitTime` unit.** The values seen
   (`83040`, `74400`) look like seconds since midnight, but `FridayCloseTime`
   is `2300` (same field family, different magnitude). Port the unit only after
   reading it in the Campaign/Builder UI (`internal/web/BUILDER` +
   `Settings*` plugin).
2. **Month/year conventions.** `CAGR`, `AvgTradesPerMonth` and
   `AnnualPctReturn` depend on SQX's day-count (`SQTime.getDaysBetween` and the
   `TotalDataMonths/Years` stat, both inside encrypted libs). `metrics.py` uses
   calendar days divided by `365.25/12`; a 1–2 % CAGR difference is expected
   until measured.
3. **`PctDD` per order.** `UlcerIndex` sums `order.PctDD`, computed by
   `DrawdownPct` as drawdown-at-close ÷ equity-at-peak. Our implementation
   reconstructs the same path from trade closes; intrabar drawdown is not
   represented (SQX's own `DrawdownPct` is also close-based, so this should
   match — confirm on a real export).
4. **SQX export headers.** `-databank action=export` / `-tools action=orderstocsv`
   column names are not documented. `parity.load_sqx_orders` matches aliases and
   raises with the header list when it cannot; the first real export should
   either fit the aliases or be handled with `column_map`.
6. **Order "reason" codes.** SQX's close reasons are not the same integer set as
   our `engine._simulate` reasons (1..10). Comparisons currently ignore reasons;
   map them before using reason codes as a parity signal.
7. **`Stability` for a single-trade or flat system.** SQX returns 0 for empty
   input; behaviour for a constant equity curve is `r = 0` (division guarded).
   Not yet cross-checked.

## Deliberate approximations in the port

| Item | Approximation | Why |
| --- | --- | --- |
| `NetProfitInPct` | falls back to balance-relative net return when per-trade `PctPL` is unavailable | engine trades carry money P/L only |
| `Exposure` | hour resolution, union of `[entry, exit)` | SQX uses chart history bounds in ms; hour granularity is what a trade list supports |
| `AmbiguousTrades` / `AvgBarsInTrade` | need `bars`; report 0 when absent | avoiding a silent guess |
| MFE/MAE metrics | absent, listed in `UNSUPPORTED` | no per-trade excursion data yet |
| `SharpeRatio` | left to `engine.segment_metrics` (252-day, daily equity) | SQX's own Sharpe is stat-driven; changing it would move existing gates |
| `Symmetry == 1` for equal sides | replicated | SQX behaviour, see `01-settings-schema.md` |
| `round2` | decimal half-up | Java `SQUtils.round2`, not Python banker's rounding |

## Boundaries

- The eight `.jar.enc` files stay encrypted. Any deeper engine work is a
  separate, licence-sensitive decision and is not part of this programme.
- Snippet sources carry a licence that permits copy/modify/derivative work for
  SQX licence owners; keep the header when porting a file verbatim, and confirm
  before redistributing outside your own use.
- Licensed `@` symbols and their data must never leave the application, so no
  export from those instruments belongs in this repository.
- **REA has not been run yet** (MCP server not registered here). The evidence in
  `00`–`03` is static inspection; REA workflows should corroborate it before
  Stage 3 (block catalogue) relies on it.
