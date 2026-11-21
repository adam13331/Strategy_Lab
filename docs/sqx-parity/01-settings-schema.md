# 01 — Settings and metric schema

Two things a clone must reproduce exactly: the task settings vocabulary, and
the metric definitions a databank row shows. Both are readable without the
encrypted jars.

## Task settings (`<Settings>` documents inside a `.cfx`)

Real example: `user/projects/GOLD BREAKOUT M30 - Dukascopy/project.cfx`
(entry `Build-Task1.xml`, 1.9 MB). Shape:

```xml
<Settings>
  <Options customSettings="false">
    <BuildTradingOptions>
      <Params>
        <Param key="..." className="...">value</Param>
      </Params>
    </BuildTradingOptions>
  </Options>
  <WhatToBuild>
    <StrategyType type="template" additionalCharts="1"
                  templateFile="highest_breakout.sqx" improveType="strategy"
                  architecture="sq4" improveDatabank="Results" />
    <RulesComplexity useDifferentSettings="false">
      <Chart name="Main chart" minConditions="1" maxConditions="2"
             minExitConditions="1" maxExitConditions="3"
             minExitTypes="1" maxExitTypes="5"
             minPeriod="14" maxPeriod="400" minShift="1" maxShift="3" />
    </RulesComplexity>
  </WhatToBuild>
</Settings>
```

`Param` is always `key` + `className` (the trading-option snippet that owns the
key) + text value, so a settings model is a typed map keyed by
`(className, key)`. Observed `BuildTradingOptions` keys:

| className | keys seen |
| --- | --- |
| `DontTradeOnWeekends` | `DontTradeOnWeekends`, `FridayCloseTime`, `SundayOpenTime` |
| `ExitAtEndOfDay` | `ExitAtEndOfDay`, `EODExitTime` |
| `ExitOnFriday` | `ExitOnFriday`, `FridayExitTime` |
| `LimitTimeRange` | `LimitTimeRange`, `SignalTimeRangeFrom`, `SignalTimeRangeTo`, `ExitAtEndOfRange`, `OrderTypeToExit` |
| `MaxDistanceFromMarket` | `MaxDistanceFromMarket`, `MaxDistancePct` |
| `MaxTradesPerDay` | `MaxTradesPerDay` |
| `MinMaxSLPT` | `MinimumSL`, `MaximumSL`, `MinimumPT`, `MaximumPT` |
| `UseInitialSLPT` | `UseInitialSLPT` |
| `SessionOption` | `Session` (e.g. `No Session`, or `<SYMBOL>_<broker>`) |
| `ReservedBars` | `ReservedBars` |
| `StoreChartData` | `StoreChartData` |
| `RealisticGapsHandling` | `RealisticGapsHandling` |
| `StockpickerOptions` | `PickerEntryType`, `PickerExitType`, `PickerEndOfDayLong/Short`, `PickerMaxOpenPositionsLong/Short`, `PickerStoreLogs` |
| `BrokerOption` | `PickerBroker` |
| `MarketOpenSession` | `MarketOpenSession` |

Times are **seconds since midnight** (`FridayCloseTime 2300` = `23:00`,
`EODExitTime 83040` = `23:04`? — verify against the UI before porting; the unit
is seconds, the reference point is not yet confirmed, see `04-open-questions.md`).

### Project archive rules (from `docs/custom-projects/cfx-format.md`, verified on real files)

- Plain ZIP, flat entries, `config.xml` at the root; project root `<Project>`,
  task template root `<Task>`.
- Task entries named `<Type>-Task<N>.xml`, `N` unique across *all* types.
- Every `<Task taskXMLFile=...>` needs its entry, and vice versa.
- Root carries `version="<major>.<build>"`, rewritten on every save.
- Real project chains observed: `Build`, `Retest` ×6 (titles: OOS 1, OOS 2,
  M15, H1, Slippage, Parameters), `ClearDatabanks`, `GoToTask`.

### Task types present in the build (`internal/plugins/Task*`)

Build, Retest, Optimize, CreatePortfolio, FilterStrategies, ClearDatabanks,
GoToTask, SaveToFiles, LoadFromFiles, CallExternalScript, DeleteFile,
LogDatabank, Notification, StopAndStart, UpdateData, WaitFor.

## Metric definitions (ported to `src/sqx/metrics.py`)

Source: `internal/extend/Snippets/SQ/Columns/Databanks/*.java` and
`SQ/Functions/{DailyEquityComputer,StatFunctions}.java`. Dependency values are
read back **rounded**, as `StatsComputer` stores them.

| Metric | Definition (as implemented) | Rounding |
| --- | --- | --- |
| `NumberOfTrades` / `Profits` / `Losses` | filled, non-balance orders; wins `pl>0`, losses `pl<0` | int |
| `NetProfit`, `GrossProfit`, `GrossLoss` | sums; **GrossLoss is a positive magnitude** (`Math.abs` of losers) | `round2` |
| `AvgTrade`, `Expectancy` | net / trades (`AvgTrade` uses `SQUtils.round` → 4 dp) | `round4` / `round2` |
| `AvgWin`, `AvgLoss` | gross / count; both positive, since GrossLoss is | `round2` |
| `AvgDrawdown`, `AvgPctDrawdown` | mean per-trade drawdown (money / %), stored by `Drawdown` and `DrawdownPct` | `round2` |
| `WinningPct` | profits / (profits + losses) × 100 | `round2` |
| `StandardDev` | population σ of trade P/L around the **rounded** AvgTrade | `round2` |
| `ProfitFactor` | gross profit / |gross loss|; no losses → 5, and 0 when net is 0 | `round2` |
| `ReturnDDRatio` | net / |drawdown|; no drawdown → 10 (0 when net 0) | `round2` |
| `RecoveryFactor` | NetProfitInPct / DrawdownPct | `round2` |
| `CAGR` | ((capital+net)/capital)^(1/years) − 1, ×100 | `round2` |
| `CalmarRatio` | rounded CAGR / rounded DrawdownPct | `round2` |
| `AnnualPctReturn` | NetProfitInPct / years | `round2` |
| `RExpectancy` | net / (trades × |AvgLoss|); 99999 if AvgLoss 0 | `round4` |
| `SQN` | r-multiples (P/L ÷ |AvgLoss|); ≤100 trades: mean/σ·√n; >100: Expectancy/StandardDev ×10 | `round2` |
| `SQNScore` | mean SQN over 100-trade chunks (last chunk weighted) × (trades/month × 12) / 100 | `round2` |
| `Stability` | r² between the daily cumulative-P/L curve and the straight line first→last value; negated when net < 0 | `round2` |
| `Stagnation` | longest interval without a new profit high, in days; `%` vs total days | int / `round2` |
| `UlcerIndex` | √(Σ PctDD²) / numberOfTrades | `round2` |
| `Exposure` | held hours / hours in sample × 100 | `round2` |
| `AmbiguousTrades` | trades with `BarsInTrade == 0` | int |
| `Symmetry` / `TradesSymmetry` | min/max of the two sides' profit (or trade count) × 100; opposite signs → 0 | `round2` |
| `PayoutRatio`, `WinLossRatio` | AvgWin/|AvgLoss|, profits/losses | `round2` |

Three transcribed quirks worth knowing before "fixing" them:

1. `Symmetry` returns **1** (not 100) when both sides are exactly equal, while
   `TradesSymmetry` returns 100. Faithful port, not a local bug.
2. `Stability`'s trend line is drawn with `x2 = length` (not `length-1`), and
   `DailyEquityComputer` appends **two extra trailing days** (`3 + days`).
3. `UlcerIndex` divides by the trade **count**, not by the number of days.

A fourth, easy to get wrong: `GrossLoss` is positive, so `ProfitFactor` must
not be computed from a signed sum — a naive `sum(losers)` flips the ratio's
sign. `AvgLoss` follows it and is positive too (the sign users see in the grid
comes from the `Decimal2PL` display format, not from the value).

## Acceptance-criteria vocabulary

SQX ranks with "Strategy Selection Criteria" (one metric + goal) and filters
with "Custom Conditions" (metric/operator/value). This maps onto
`src/sqx/profiles.py` criteria lists; the metric ids in the table above are the
names a profile should use so a criterion can be copied from a databank header.
