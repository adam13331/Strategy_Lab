# 02 — Plugin map

StrategyQuant X is a plugin host: every module, tab, task and cross-check is a
folder under `internal/plugins/`, and each folder is a tiny jar plus an
optional AngularJS `module.js`. This is the cheapest map of "what the program
can do" and which code owns each behaviour.

## Naming convention → feature

| Prefix | Count | Meaning |
| --- | ---: | --- |
| `App*` | 18 | top-level applications/modules (Builder, Results, Retester, Optimizer, PortfolioMaster, PortfolioComposer, DataManager, AlgoWizard, TaskManager, SQAI, DebugConsole, Marketplace, GridControl, NeuralNetwork…) |
| `Task*` | 23 | project task types (Build, Retest, Optimize, CreatePortfolio, FilterStrategies, ClearDatabanks, GoToTask, Save/LoadFromFiles, CallExternalScript, DeleteFile, LogDatabank, Notification, StopAndStart, UpdateData, WaitFor…) |
| `Settings*` | 32 | settings tabs (task-specific + project-level) |
| `Results*` | 23 | Databank/Results tabs |
| `Data*` | 20 | data sources, imports, symbol administration |
| `Servlet*` | 12 | HTTP endpoints the AngularJS UI calls |
| `CrossCheck*` | 9 | robustness cross-checks (WalkForward, WalkForwardMatrix, MonteCarloManipulation/Retest, RetestOnAdditionalMarkets, RetestWithHigherPrecision, SequentialOptimization, WhatIf, OptProfileSysParamPermutation) |
| `CryptoExchange*` | 6 | exchange connectors (Binance spot/COIN-M/USDT-M, Bitfinex, CoinbasePro, Poloniex) |
| `Project*` | 8 | project lifecycle helpers |
| `Saver*` | 4 | result persistence formats |
| `Fitness*` | 3 | portfolio/genetic fitness functions |
| `Connection*` | 3 | broker/platform connectivity tests (MT4, live) |
| `Databank*` | 2 | databank operations (e.g. filter by correlation) |
| `Code*` | 2 | CodeEditor import/export, indicator tester |
| `Portfolio*`, `Dashboard*`, `Skin*`, `Loader*`, `Home*` | 1–2 each | singletons |

Total: 180 folders. The names line up one-to-one with the documentation module
list in `docs/overview/`, which is why the docs can be trusted over guessing.

## The plugin contract (readable, no decryption)

`internal/plugins/AppBuilder/` contains exactly:

```
AppBuilder.jar     2.1 KB  -> com/strategyquant/plugin/App/impl/Builder/BuilderAppPlugin.class
module.js           390 B
lang/
```

`module.js` registers the UI entry point with AngularJS:

```js
angular.module('app.builder', ['sqplugin']).config(function(sqPluginProvider) {
    sqPluginProvider.plugin("NavigationPlugin", 20, {
        title: Ltsq('Builder'), appCode: 'BUILDER',
        url: '../BUILDER/index.html', iconClass: 'fa-plus-square',
        section: 0, iframeId: 'builder-frame', linkId: 'builder-link'
    });
});
```

So: **jar = Java side, `module.js` = navigation, `internal/web/<APPCODE>/` =
that module's AngularJS bundle.** A behaviour is located by following
`plugin folder → module.js appCode → internal/web/<appCode>`.

## Where each stage of the clone lives in SQX

| Our module | SQX owner |
| --- | --- |
| `runner.py` (generation loop) | `AppBuilder` + `Settings*` (WhatToBuild/RulesComplexity) |
| `engine.py` (fills, SL/TP, gates) | encrypted `SQAppLib`/`SQLib`; observable via `-tools action=orderstocsv` |
| `metrics.py` | `internal/extend/Snippets/SQ/Columns/Databanks` (plain) |
| `strategy.py` blocks | `Snippets/SQ/Blocks/**` (plain) + `StrategyTemplates/*.sq4|sqx` |
| `stress.py` stages | `Snippets/SQ/MonteCarlo/**`, `CrossCheck*` plugins |
| `portfolio.py` | `AppPortfolioMaster`/`AppPortfolioComposer` + `Fitness*` |
| `mt5.py`, `mql5_*` | `Saver*`, export templates (`internal/extend/**/*.tpl`, `.mq4/.mq5`) |
| `workflow.py` | `AppTaskManager` + `Task*` plugins |
| `data.py` | `AppDataManager`, `Data*`, `CryptoExchange*` |

## Caveat

Counts come from folder prefixes, not from a declared registry: a folder's jar
can contain several plugin classes, and the prefix is a convention, not a
schema. Exact per-folder inventories are an REA/Electron-analysis task (Stage 0
follow-up), not something to infer from names alone.
