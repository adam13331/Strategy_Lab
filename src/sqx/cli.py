from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

import typer
import uvicorn

from .data import import_csv, resample
from .settings import TIMEFRAMES
from .store import store
from .strategy import GenerateConfig, default_config

app = typer.Typer(add_completion=False, help="SQX Strategy Lab command line")
data_app = typer.Typer(help="Import and resample data")
app.add_typer(data_app, name="data")


@data_app.command("import")
def data_import(path: str, symbol: Optional[str] = None) -> None:
    res = import_csv(path, symbol)
    typer.echo(json.dumps({k: v for k, v in res.items()
                           if k not in ("years", "weekday_counts", "largest_gaps_seconds")},
                          indent=2))


@data_app.command("resample")
def data_resample(symbol: str, timeframes: str = "M5,M15,M30,H1,H4,D1") -> None:
    tfs = [t.strip().upper() for t in timeframes.split(",") if t.strip()]
    bad = [t for t in tfs if t not in TIMEFRAMES]
    if bad:
        raise typer.BadParameter(f"Unknown timeframes: {bad}")
    for r in resample(symbol, tfs):
        typer.echo(f"{r['timeframe']:>4}  {r['rows']:>9}  {r['start']} -> {r['end']}")


@app.command("run")
def run(config: str, name: Optional[str] = None) -> None:
    from .runner import manager
    cfg = GenerateConfig(**json.loads(Path(config).read_text()))
    info = manager.start(cfg, name)
    typer.echo(f"run {info['run_id']} started")
    run_id = info["run_id"]
    while True:
        st = manager.get(run_id)
        if not st:
            break
        snap = st.snapshot()
        typer.echo(
            f"{snap['status']:>9}  attempts={snap['attempts']:<7} "
            f"accepted={snap['accepted']}/{snap['target']:<4} "
            f"rate={snap['throughput']}/s"
        )
        if snap["status"] in ("completed", "stopped", "failed"):
            if snap.get("error"):
                typer.echo(snap["error"])
            break
        time.sleep(5)


@app.command("stress")
def stress(source_run_id: str, config: Optional[str] = None,
           parameter_rounds: int = 30, shuffle_rounds: int = 2000,
           mc_rounds: int = 500, name: Optional[str] = None) -> None:
    """Run the sequential robustness pipeline (base stages, plus any optional
    retest/manipulation stages enabled in the config)."""
    from .stress import StressConfig, default_stress_config
    from .stress_runner import stress_manager
    if config:
        cfg = StressConfig(**json.loads(Path(config).read_text()))
        cfg.source_run_id = source_run_id
    else:
        cfg = default_stress_config(source_run_id)
        cfg.parameter.rounds = parameter_rounds
        cfg.shuffle.rounds = shuffle_rounds
        cfg.monte_carlo.rounds = mc_rounds
    info = stress_manager.start(cfg, name)
    typer.echo(f"stress {info['stress_id']} started: {info['strategies']} strategies,"
               f" {info['tests_requested']} scenarios")
    stress_id = info["stress_id"]
    while True:
        st = stress_manager.get(stress_id)
        if not st:
            break
        snap = st.snapshot()
        cur = snap.get("current") or {}
        typer.echo(
            f"{snap['status']:>9}  strategies={snap['strategies_done']}/{snap['strategies_total']:<4} "
            f"survivors={snap['survivors']:<4} tests={snap['tests_run']}/{snap['tests_requested']:<8} "
            f"{cur.get('strategy_id') or ''} {cur.get('stage') or ''}"
        )
        if snap["status"] in ("completed", "stopped", "failed"):
            if snap.get("error"):
                typer.echo(snap["error"])
            if snap.get("bank_id"):
                typer.echo(f"bank {snap['bank_id']}")
            break
        time.sleep(3)


@data_app.command("list")
def data_list() -> None:
    for s in store.symbols():
        typer.echo(f"{s['symbol']:>10}  {s['rows']:>10}  {s['start_ts']} -> {s['end_ts']}")


@app.command("defaults")
def defaults(out: str = typer.Argument("configs/default.json")) -> None:
    syms = [s["symbol"] for s in store.symbols()]
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(default_config(syms).model_dump(), indent=2))
    typer.echo(f"wrote {out}")


@app.command("serve")
def serve(host: str = "127.0.0.1", port: int = 8000, reload: bool = False) -> None:
    uvicorn.run("sqx.api:app", host=host, port=port, reload=reload)


@app.command("whatif")
def whatif(strategy_id: str, bank_id: Optional[str] = None,
           oos_pct: int = 40, max_per_day: int = 1) -> None:
    """Run the What-If variants on one stored strategy."""
    from .engine import (IndicatorCache, execution_timeframe, load_context,
                         run_backtest)
    from .strategy import Session
    from .store import store
    from .whatif import summarize, variants
    rec = store.get_bank_strategy(bank_id, strategy_id) if bank_id else None
    rec = rec or store.get_strategy(strategy_id)
    if not rec:
        raise typer.BadParameter(f"Unknown strategy: {strategy_id}")
    spec = rec.get("spec") or {}
    symbol = rec.get("symbol") or spec["symbol"]
    timeframe = rec.get("timeframe") or spec["timeframe"]
    ctx = load_context(symbol, timeframe, oos_pct, Session().model_dump(),
                       execution_timeframe=execution_timeframe(
                           timeframe, (spec.get("meta") or {}).get("precision")))
    res = run_backtest(spec, ctx, IndicatorCache())
    balance = float((spec.get("risk") or {}).get("balance", 10_000.0) or 10_000.0)
    report = variants(res, balance, max_trades_per_day=max(1, max_per_day))
    typer.echo(summarize(report))


@app.command("walkforward")
def walkforward(strategy_id: str, bank_id: Optional[str] = None,
                is_days: int = 252, oos_days: int = 63,
                candidates: int = 8, oos_pct: int = 40) -> None:
    """Rolling walk-forward over the in-sample region of a stored strategy."""
    from .engine import execution_timeframe, load_context
    from .store import store
    from .strategy import Session
    from .wfo import WalkForwardConfig, summarize, walk_forward
    rec = store.get_bank_strategy(bank_id, strategy_id) if bank_id else None
    rec = rec or store.get_strategy(strategy_id)
    if not rec:
        raise typer.BadParameter(f"Unknown strategy: {strategy_id}")
    spec = rec.get("spec") or {}
    symbol = rec.get("symbol") or spec["symbol"]
    timeframe = rec.get("timeframe") or spec["timeframe"]
    ctx = load_context(symbol, timeframe, oos_pct, Session().model_dump(),
                       execution_timeframe=execution_timeframe(
                           timeframe, (spec.get("meta") or {}).get("precision")))
    cfg = WalkForwardConfig(is_days=is_days, oos_days=oos_days,
                            candidates=max(1, candidates))
    report = walk_forward(spec, ctx, cfg)
    typer.echo(summarize(report))
    for w in report["windows"]:
        oos = w.get("oos") or {}
        typer.echo(f"  window {w['index']:>2}  {w['status']:>13}  "
                   f"is_trades={((w.get('is') or {}).get('trades')):<5} "
                   f"oos_trades={oos.get('trades', 0):<5} "
                   f"oos_net={oos.get('net_return')} eff={w.get('efficiency')}")


@app.command("registry-export")
def registry_export(path: Optional[str] = None,
                    run_id: Optional[str] = None) -> None:
    """Export accepted strategies for review."""
    from .registry import export_registry
    res = export_registry(path, run_id=run_id)
    typer.echo(f"exported {res['count']} strategies ({res['runs']} runs) to {res['path']}")


@app.command("registry-import")
def registry_import(path: str) -> None:
    """Import a registry export back into the store."""
    from .registry import import_registry
    res = import_registry(path)
    typer.echo(f"imported {res['count']}/{res['strategies']} strategies")


@app.command("replay")
def replay(strategy_id: str, bank_id: Optional[str] = None,
           oos_pct: int = 40) -> None:
    """Re-run one stored strategy and compare it with the stored metrics."""
    from .replay import replay_strategy
    res = replay_strategy(strategy_id, bank_id, oos_pct=oos_pct)
    status = "match" if res["matched"] else "mismatch"
    typer.echo(f"{strategy_id}: {status} ({len(res['checks'])} checks)")
    for check in res["failed"]:
        typer.echo(f"  {check['segment']}:{check['metric']} "
                   f"recorded={check['recorded']} replayed={check['replayed']} "
                   f"diff={check['difference']} tol={check['tolerance']}")


@app.command("revalidate")
def revalidate(bank_id: str, limit: Optional[int] = None,
               oos_pct: int = 40, no_quick_checks: bool = False) -> None:
    """Re-run every strategy of a bank on current data."""
    from .revalidate import revalidate_bank
    res = revalidate_bank(bank_id, limit=limit, oos_pct=oos_pct,
                          with_quick_checks=not no_quick_checks)
    typer.echo(f"bank {bank_id}: {res['passed']}/{res['total']} passed "
               f"({res['pass_rate'] * 100:.1f}%)")
    for r in res["results"]:
        typer.echo(f"  {r.get('strategy_id'):>22}  {r.get('status'):>7}  "
                   f"{r.get('gate_segment') or '':>4}  {r.get('reason') or ''}")


if __name__ == "__main__":
    app()
