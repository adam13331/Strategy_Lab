# Execution Semantics v1 (SQX Strategy Lab)

**Status:** normative. Both `src/sqx/engine.py` and the exported EA in
`src/sqx/mql5_ea.py` must implement exactly this.  Any deviation is a bug.

This document describes the **v1** semantics, which keep the existing Python
engine behaviour as the reference.  v2 may change the units of `max_bars` /
`cooldown` (see §6) but that is a separate, versioned migration.

## 1. Clock and calendar

- All spec times are **UTC**.  Session bounds and day-of-week use UTC.
- The EA uses `TimeGMT()` (broker-independent UTC) for session/day logic, never
  `TimeCurrent()` (broker server time).
- H4/H1 bars are resampled on **epoch-aligned** boundaries (`origin="start_day"`
  in pandas), matching the Python loader.  MT5 validation must use bars exported
  from SQX or MT5 history re-sampled identically; the tester must not be run on
  a timeframe whose anchoring differs.
- `server_utc_offset_minutes` and `bar_anchor` are reserved spec fields for v2.

## 2. Signal timing

- A condition is evaluated on a **closed** signal-TF bar (shift 1 in buffers).
- Entries become eligible at the open of the next M1 bar (`entry_ok`).

## 3. Execution granularity

- One deterministic state machine per completed M1 bar, in this order:
  1. forced exit (session end, split, random close, max-bars, cooldown gate)
  2. indicator exit
  3. reverse on opposite signal
  4. pending-order trigger (limit/stop)
  5. new entry
  6. stop loss
  7. take profit
  8. trailing stop update + check
  9. mark-to-market / daily equity
- The EA must run with `Period=M1` and read signals from `InpTimeframe`, walking
  M1 OHLC.  It must never be run on the signal timeframe.
- The Python engine selects the same grid from the spec's fill quality
  (`meta.precision`, the UI's *Fills* setting) via
  `engine.execution_timeframe`: `m1_ohlc` (the default, and the only quality the
  UI offers) simulates on M1 bars; `base` simulates on the signal bars and can
  only fill at a signal-bar close, so it is an approximation that must not be
  used for MT5 parity comparisons.  Generation, validation, manual specs,
  retest, revalidation, optimisation and walk-forward all resolve the grid this
  way.

## 4. Units

- `max_bars_in_trade` and `cooldown_bars` are in **M1 bars** (v1).  The EA
  counts M1 bars since entry using the M1 bar index, not `iBarShift` on the
  signal timeframe.
- v2 may switch these to signal-TF bars; that requires a spec schema bump and a
  re-generation of affected banks.

## 5. Orders

- Market, limit and stop orders, up to 3 per side, with optional OCO.
- Limit fills at `min(open, price)`; stop fills at `max(open, price)`.
- Pending orders expire after `expiry_bars` M1 bars; a new signal replaces stale
  pendings.

## 6. Costs

- Half-spread + half-slippage on each side, commission per lot per side.
- No swap in v1.

## 7. Session

- `[start_hour, end_hour)` UTC.  Close at the first M1 bar whose hour equals
  `end_hour` (and minute 0).  Day filter from `session.days`.

## 8. Position model

- One net position per symbol.  Hedging accounts are not supported in v1.

## 9. Instrument metadata

- Each symbol has an instrument record (`src/sqx/instruments.py`) with
  `contract_size`, `pip_size`, `tick_size`, `digits`, `min_lot`, `lot_step`,
  `quote_currency`, `account_currency`, `conversion` and `conversion_rate`.
  It is inferred on import and editable from the Data page; the engine reads
  it instead of assuming 100 000 units and a JPY suffix heuristic.
- `contract_size` is quote-currency P/L per 1.0 price move per lot.  Quote P/L
  becomes account P/L according to `conversion`:
  - `quote` - same currency, no conversion (EURUSD on USD, XAUUSD, indices).
  - `inverse_price` - divide by the trade price (USDJPY on a USD account).
  - `static` - multiply by `conversion_rate` (an edited cross rate).
- `commission_per_lot`, `spread_pips`, `slippage_pips` and `leverage` remain
  spec/risk values; the instrument cost fields are broker defaults shown in
  the Data page.  The EA receives `InpPipSize`, `InpContractSize`, `InpDigits`,
  `InpSpreadPips`, `InpSlippagePips`, `InpCommissionPerLot`.  Pip size is never
  inferred from `_Point * 10`.

## 10. Validation mode

- `InpValidateFrom` / `InpValidateTo` restrict the EA's effective history;
  no OOS split and no split-forced close in validation mode.
- Parity target: identical trade list under identical data + 1-minute OHLC +
  identical costs.  Real-tick modelling differences are expected and documented,
  not treated as failures.

## 11. Indicator parity

- Every indicator referenced by a condition must have a validated MQL5
  implementation (see `bench/indicator_parity.py`).  Export is blocked
  otherwise; no silent `close` fallback.
