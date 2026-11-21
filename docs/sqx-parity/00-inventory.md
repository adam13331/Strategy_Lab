# 00 — Install inventory (SQX 145.3228, Linux build 20261102)

Evidence base for the parity programme. Everything below was read from the
installation at
`/home/andris/Downloads/Original SQX/SQX_145_3228_linux_20261102` with static
inspection (`file`, `strings`, `unzip -l`, `ls`, `du`, SQLite read-only).

> **REA status.** The REA MCP server is not registered in this environment, so
> the Stage 0 REA workflows (desktop-installation inventory, Electron/JS
> analysis, process capture) have not been executed. This file records what
> static inspection already establishes, and marks what REA should corroborate.
> Nothing here depends on decrypting the engine jars.

## Root layout

| Entry | Kind | Notes |
| --- | --- | --- |
| `StrategyQuantX` | ELF x86-64, stripped, Go | launcher: starts `j64` and unpacks the engine |
| `sqcli` | ELF x86-64, stripped, Go | same launcher, console mode (the oracle) |
| `j64/` | JRE | `libjvm.so`, `jmods/`, `conf/security` |
| `internal/` | app payload | see sizes below — never edit |
| `user/` | user data | projects, settings, market data |
| `docs/` | documentation | `overview/`, `mcp/`, `cli/`, `custom-projects/`, `trading/`, `algocloud/` |
| `CodeEditor*` | second app | snippet/indicator editor |

## Payload sizes

| Path | Size | Contents |
| --- | ---: | --- |
| `internal/electron` | 283 MB | Chromium/Electron runtime + `resources/app.asar` (443 KB) |
| `internal/python` | 251 MB | bundled Python 3.13 runtime (numpy, pandas, matplotlib) |
| `internal/libs` | 107 MB | 130 jars: third-party + 8 encrypted engine jars |
| `internal/web` | 97 MB | per-module AngularJS bundles: `BUILDER`, `RESULTS`, `AlgoWizard`, `SQAI`, `GRIDCONTROL`, `MARKETPLACE`, … |
| `internal/extend` | 25 MB | 1,050 plain `.java` snippets, 4,354 `.tpl` export templates, `.mq4/.mq5/.mqh/.inc` |
| `internal/plugins` | 13 MB | 180 plugin folders (`<Name>.jar` + optional `module.js` + `lang/`) |
| `internal/langs` | 5.8 MB | translations |
| `internal/autocomplete` | 4.5 MB | editor vocabularies |

## Encrypted engine jars (the boundary)

`internal/libs/*.jar.enc`, all 32 bytes of high-entropy header (no ZIP magic):

`SQAppLib`, `SQLib`, `StrategyQuant`, `SQPluginLib`, `SQJobsLib`, `SQGridLib2`,
`SQDataLib`, `CodeEditor`.

The launcher is a Go binary whose strings show `crypto/aes`, `*aes.CTR`,
`cipher`, `Decrypt`, `internal/libs/SQLib.jar.enc`,
`com.strategyquant.launcher.EmbeddedResource`, `j64/lib/server/libjvm.so`, and
the JVM option `-XX:+DisableAttachMechanism` (attach-based class dumping is
deliberately blocked). Per the approved plan these stay encrypted: outcome
parity is measured through exports, not decompilation.

Useful **plain** third-party jars for context: `ta-lib-0.4.0.jar` (TA-Lib
indicator semantics), `sqlite-jdbc-3.51.2.0.jar` + `h2-1.3.149.jar` (market
data), `jetty-all-uber.jar`, `netty-all-4.1.5.Final.jar`, `jgroups-3.6.9.Final.jar`
(grid/parallel), `freemarker-2.3.28.jar` (export templates), `jxbrowser` (UI
host), `tree-sitter` (snippet editor).

## Plain evidence we can port from

| Area | Location | State |
| --- | --- | --- |
| Databank metrics | `internal/extend/Snippets/SQ/Columns/Databanks/*.java` (~90 files) | readable source, licence permits derivative work |
| Money management, risk, exits, trading options | `internal/extend/Snippets/SQ/{MoneyManagement,RiskManagement,ExitMethods,TradingOptions}` | readable |
| Monte Carlo, What-If, cross-check logic | `internal/extend/Snippets/SQ/{MonteCarlo,WhatIf}` | readable |
| Building blocks | `internal/extend/Snippets/SQ/Blocks/**` | readable |
| Portfolio fitness | `internal/extend/Snippets/SQ/PortfolioMasterFitness` | readable |
| Project/task settings | `user/projects/*/project.cfx` (ZIP + XML) | readable, real user projects present |
| UI logic | `internal/web/**` AngularJS | readable, no source maps needed |
| Plugin wiring | `internal/plugins/*/module.js` + `*.jar` class names | readable |
| Market data | `user/data/data.db` (SQLite 3.31) + `data_stock.h2.db`, `data_futures.h2.db` | readable |

## What REA still adds

1. **Electron/JS analysis of `app.asar` + `internal/web`** — which AngularJS
   controller/servlet owns each setting and what values it accepts, without
   reading every bundle by hand.
2. **Process capture during one launch** — plugin load order and the
   `internal/plugins/*/module.js` registrations actually executed.
3. **SQLite reader on `user/data/data.db`** — confirm the instrument columns
   (`POINTVALUE`, `TICKSIZE`, `TICKSTEP`, `DEFAULTSPREAD`) our money math needs
   to stop guessing.
4. **Native pass on the Go launcher** — only to confirm the load/decrypt flow;
   explicitly *not* to extract keys.

## Caveats

- `user/settings/Configs/*.cfx` are **flavour B** task templates (single
  `config.xml` with a `<Task>` root), not projects; `project.cfx` archives are
  flavour A. Confusing them produces a project that loads but has no tasks.
- Project entries carry stale `version` stamps (e.g. `141.2205` in a project
  saved by 145) — imports must accept and rewrite them.
- DataManager symbols include licensed `@` instruments; exports of those must
  never leave the application.
