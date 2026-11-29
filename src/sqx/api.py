from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .data import import_csv, list_csv_files, resample
from .indicators import INDICATORS, catalogue
from .instruments import infer, normalise
from .mt5 import prefs as mt5_prefs
from .mt5 import (check_terminal, compare_with_sqx, export_strategies,
                  launch_status, run_in_tester)
from .portfolio import compose as compose_portfolio
from .retest import RetestRequest
from .runner import manager
from .stress import StressConfig, default_stress_config
from .stress_runner import stress_manager
from .settings import WEB_DIST, bank_dir, m1_path, result_dir, tf_path
from .schemas import (
    ImportRequest,
    ResampleRequest,
    InstrumentUpdate,
    RunRequest,
    StressRequest,
    SettingsRequest,
    Mt5PathRequest,
    Mt5BuildRequest,
    Mt5PortfolioBuildRequest,
    PortfolioExportRequest,
    Mt5TesterRequest,
    Mt5CompareRequest,
    Mt5BacktestRequest,
    PortfolioRequest,
    Mt5PortfolioRequest,
    ValidateSpecRequest,
    ManualStrategyRequest,
    OptimizeBody,
    ProfileBody,
    GenerationTemplateRequest,
)
from .store import store
from .strategy import GenerateConfig, default_config, describe
from .templates import delete_template, list_templates, save_template

app = FastAPI(title="SQX Strategy Lab", version="0.1.0")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)


def _total_ram_mb() -> int:
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return int(pages * page_size / (1024 * 1024))
    except (ValueError, OSError, AttributeError):
        return 0


def _settings_payload() -> dict[str, Any]:
    from .runtime import load_runtime
    from .engine import indicator_cache_stats
    from . import rust_engine
    rt = load_runtime()
    return {
        "settings": rt.__dict__,
        "system": {
            "cpu_count": os.cpu_count() or 1,
            "total_ram_mb": _total_ram_mb(),
        },
        "effective": {
            "workers": rt.effective_workers(),
            "cache_budget_mb": round(rt.cache_budget_bytes() / (1024 * 1024)),
            "engine_slots": rust_engine.max_processes(),
        },
        "engine": {"rust_available": rust_engine.binary() is not None},
        "cache": indicator_cache_stats(),
        "terminal_path": rt.terminal_path,
    }


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "indicators": len(INDICATORS)}


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return _settings_payload()


@app.post("/api/settings")
def put_settings(req: SettingsRequest) -> dict[str, Any]:
    from .runtime import RuntimeSettings, save_runtime
    if req.performance not in ("low_memory", "balanced", "high_throughput"):
        raise HTTPException(400, "performance must be low_memory, balanced or high_throughput")
    save_runtime(RuntimeSettings(
        max_ram_mb=max(0, req.max_ram_mb),
        performance=req.performance,
        workers=max(0, req.workers),
        clear_cache_after_run=bool(req.clear_cache_after_run),
        rust_only=bool(req.rust_only),
    ))
    return _settings_payload()


@app.post("/api/settings/clear-cache")
def clear_cache() -> dict[str, Any]:
    from .engine import clear_indicator_cache
    freed = clear_indicator_cache()
    return {"freed_bytes": freed, **_settings_payload()}


@app.post("/api/settings/clear-banks")
def clear_databanks() -> dict[str, Any]:
    """Delete every databank, whatever group wrote it, and its stored files."""
    import shutil

    from .settings import RESULTS_DIR

    deleted = store.delete_banks()
    removed = 0
    root = RESULTS_DIR / "banks"
    if root.exists():
        # Only folders the database no longer owns are left at this point.
        for child in root.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
    return {"deleted": deleted, "removed_dirs": removed}


@app.get("/api/symbols")
def symbols() -> list[dict[str, Any]]:
    out = store.symbols()
    by_symbol: dict[str, list[dict[str, Any]]] = {}
    for cache in store.bar_caches():        # one query, not one per symbol
        by_symbol.setdefault(cache["symbol"], []).append(cache)
    for s in out:
        s["bar_caches"] = by_symbol.get(s["symbol"], [])
        s["instrument"] = store.instrument(s["symbol"]) or infer(s["symbol"])
    return out


@app.get("/api/instruments")
def instruments() -> list[dict[str, Any]]:
    """Contract economics for every imported symbol."""
    out = []
    for s in store.symbols():
        out.append(store.instrument(s["symbol"]) or infer(s["symbol"]))
    return out


@app.put("/api/instruments/{symbol}")
def put_instrument(symbol: str, req: InstrumentUpdate) -> dict[str, Any]:
    if store.symbol(symbol) is None:
        raise HTTPException(404, "Symbol not found")
    data = {k: v for k, v in req.model_dump().items() if v is not None}
    if data.get("conversion") not in (None, "quote", "inverse_price", "static"):
        raise HTTPException(400, "conversion must be quote, inverse_price or static")
    rec = normalise(symbol, data)
    if rec["contract_size"] <= 0 or rec["pip_size"] <= 0:
        raise HTTPException(400, "contract_size and pip_size must be positive")
    store.upsert_instrument(
        symbol, **{k: v for k, v in rec.items() if k != "symbol"})
    return store.instrument(symbol) or rec


@app.get("/api/data/quality")
def quality(symbol: str) -> dict[str, Any]:
    s = store.symbol(symbol)
    if not s:
        raise HTTPException(404, "Symbol not found")
    s["bar_caches"] = store.bar_caches(symbol)
    return s


@app.get("/api/data/files")
def data_files() -> dict[str, Any]:
    return list_csv_files()


@app.post("/api/data/import")
def data_import(req: ImportRequest) -> dict[str, Any]:
    try:
        return import_csv(req.path, req.symbol)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/data/resample")
def data_resample(req: ResampleRequest) -> list[dict[str, Any]]:
    try:
        return resample(req.symbol, req.timeframes)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/indicators")
def indicators() -> dict[str, Any]:
    return {"catalogue": catalogue(), "defaults": default_config().indicators}


@app.get("/api/indicators/export")
def export_indicators() -> Response:
    """Download the MQL5 indicator sources exported EAs attach with iCustom.

    The archive mirrors the MQL5 data folder (``Indicators/`` plus the shared
    ``Include/`` header the volume-profile indicators need), so it extracts
    straight over ``File > Open Data Folder``.  ``SqCOT`` and
    ``CommercialsIndex`` are left out: they are not in the catalogue, so no
    strategy can reference them, and they need the COT CSV reader header.
    """
    import io
    import zipfile

    from .indicators import INDICATORS
    from .settings import DATA_DIR

    src = DATA_DIR / "sq_source"
    if not src.is_dir():
        raise HTTPException(404, "Indicator sources not found")
    files = sorted(p for p in src.glob("*.mq5") if p.stem in INDICATORS)
    if not files:
        raise HTTPException(404, "Indicator sources not found")
    display = src / "Include" / "SqVPDisplay.mqh"
    readme = (
        "SQX Strategy Lab - MQL5 indicator pack\r\n"
        "\r\n"
        "Extract this archive into the MetaTrader 5 data folder\r\n"
        "(MT5: File > Open Data Folder).  It contains Indicators/*.mq5 and the\r\n"
        "shared Include/SqVPDisplay.mqh header.\r\n"
        "\r\n"
        "iCustom() only loads compiled .ex5 files, so after extracting open\r\n"
        "MQL5/Indicators in MetaEditor, select every Sq*.mq5 and press F7.\r\n"
        "The EA must run in the same terminal whose data folder you used.\r\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            zf.write(path, f"Indicators/{path.name}")
        if display.exists():
            # Volume-profile sources include "../Include/SqVPDisplay.mqh",
            # which MetaEditor resolves under Indicators/Include on some
            # builds and under the MQL5 Include root on others.
            zf.write(display, "Include/SqVPDisplay.mqh")
            zf.write(display, "Indicators/Include/SqVPDisplay.mqh")
        zf.writestr("README.txt", readme)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition":
                 'attachment; filename="SQX_indicators.zip"'},
    )


@app.get("/api/config/default")
def config_default() -> dict[str, Any]:
    syms = [s["symbol"] for s in store.symbols()]
    return default_config(syms).model_dump()


# -------------------------------------------------------- generation templates
# Stored in the data directory, so a restarted server -- or another browser --
# sees the same saved generations instead of only this browser's localStorage.
@app.get("/api/generation-templates")
def generation_templates() -> list[dict[str, Any]]:
    return list_templates()


@app.post("/api/generation-templates")
def save_generation_template(req: GenerationTemplateRequest) -> dict[str, Any]:
    try:
        return save_template(req.name, req.config.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/generation-templates/{name}")
def delete_generation_template(name: str) -> dict[str, Any]:
    if not delete_template(name):
        raise HTTPException(404, "Template not found")
    return {"ok": True}


@app.post("/api/preflight")
def preflight(cfg: GenerateConfig) -> dict[str, Any]:
    warnings: list[str] = []
    errors: list[str] = []
    if not cfg.symbols:
        errors.append("Select at least one symbol")
    for sym in cfg.symbols:
        if not store.symbol(sym):
            errors.append(f"{sym} is not imported")
            continue
        p = m1_path(sym) if cfg.timeframe == "M1" else tf_path(sym, cfg.timeframe)
        if not p.exists():
            errors.append(f"{sym} {cfg.timeframe} bars are not built yet")
    enabled = [k for k, v in cfg.indicators.items() if v.enabled]
    if not enabled:
        errors.append("Enable at least one indicator")
    variants = 0
    for ind_id in enabled:
        ind = INDICATORS.get(ind_id)
        if not ind:
            continue
        st = cfg.indicators[ind_id]
        per_indicator = 1
        for p in ind.params:
            if p.choices:
                per_indicator *= max(1, len(p.choices))
                continue
            r = st.params.get(p.name)
            if r:
                per_indicator *= max(
                    1, int(round((r.max - r.min) / max(r.step, 0.0001))) + 1)
        variants += per_indicator
    if cfg.target_accepted <= 0:
        errors.append("Target must be positive")
    if cfg.oos_pct >= 70:
        warnings.append("Very large OOS share: IS may not have enough trades")
    if cfg.acceptance.oos_gates.min_trades > 50:
        warnings.append("High OOS min-trades gate will slow the search considerably")
    per_attempt = {"M5": 2.4, "M15": 1.0, "M30": 0.7, "H1": 0.7,
                   "H4": 0.3, "D1": 0.15}.get(cfg.timeframe, 1.5)
    est = int((cfg.target_accepted / 0.08) * per_attempt) if cfg.target_accepted else 0
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "enabled_indicators": len(enabled),
        "indicator_variants": variants,
        "rough_seconds": est,
        "oos_pct": cfg.oos_pct,
    }


@app.post("/api/runs")
def create_run(req: RunRequest) -> dict[str, Any]:
    try:
        return manager.start(req.config, req.name, clear_banks=req.clear_banks)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/runs")
def list_runs(limit: int = 50) -> list[dict[str, Any]]:
    return store.list_runs(limit)


@app.get("/api/runs/active")
def active_run() -> dict[str, Any] | None:
    """Live snapshot of the single generation that is running, if any."""
    st = manager.live_run()
    if not st:
        return None
    snap = st.snapshot()
    rec = store.get_run(st.run_id) or {}
    snap["name"] = rec.get("name")
    snap["config"] = rec.get("config")
    return snap


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    st = manager.get(run_id)
    if st:
        snap = st.snapshot()
        rec = store.get_run(run_id) or {}
        snap["name"] = rec.get("name")
        snap["config"] = rec.get("config")
        return snap
    rec = store.get_run(run_id)
    if not rec:
        raise HTTPException(404, "Run not found")
    rows = store.list_strategies(run_id, limit=8)
    rec["recent"] = [
        {
            "strategy_id": r["strategy_id"],
            "symbol": r["symbol"],
            "timeframe": r["timeframe"],
            "is_sharpe": r.get("metrics_is", {}).get("sharpe"),
            "oos_sharpe": r.get("metrics_oos", {}).get("sharpe"),
            "return_dd": r.get("metrics_oos", {}).get("return_dd"),
            "trades": r.get("metrics_oos", {}).get("trades"),
        }
        for r in rows
    ]
    stats = rec.get("stats") or {}
    for key in ("attempts", "accepted", "target", "elapsed", "throughput", "funnel"):
        rec.setdefault(key, stats.get(key))
    rec["funnel"] = rec.get("funnel") or {}
    rec["target"] = rec.get("target") or 0
    return rec


@app.post("/api/runs/{run_id}/stop")
def stop_run(run_id: str) -> dict[str, Any]:
    if not manager.stop(run_id):
        raise HTTPException(404, "Run is not active")
    return {"ok": True}


@app.post("/api/runs/{run_id}/resume")
def resume_run(run_id: str) -> dict[str, Any]:
    """Continue a stopped, failed or interrupted run from where it left off."""
    try:
        return manager.resume(run_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc



@app.get("/api/stress/defaults")
def stress_defaults(source_run_id: str = "", strategy_id: str = "") -> dict[str, Any]:
    # A single hand-picked strategy supplies its own run for the defaults, so the
    # pipeline can be started for one strategy without re-running generation.
    if not source_run_id and strategy_id:
        rec = store.get_strategy(strategy_id)
        if rec:
            source_run_id = rec.get("run_id") or ""
            cfg = default_stress_config(source_run_id)
            cfg.strategy_ids = [strategy_id]
            symbols = [s["symbol"] for s in store.symbols()]
            alternates = [s for s in symbols if s != (rec.get("symbol") or "")]
            cfg.cross_market.alternate_symbols = alternates or None
            return cfg.model_dump()
    cfg = default_stress_config(source_run_id)
    symbols = [s["symbol"] for s in store.symbols()]
    run = store.get_run(source_run_id) if source_run_id else None
    primary = set((run or {}).get("config", {}).get("symbols") or [])
    alternates = [s for s in symbols if s not in primary]
    cfg.cross_market.alternate_symbols = alternates or None
    return cfg.model_dump()


@app.post("/api/stress")
def create_stress(req: StressRequest) -> dict[str, Any]:
    try:
        return stress_manager.start(req.config, req.name, clear_banks=req.clear_banks)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/stress")
def list_stress(limit: int = 50) -> list[dict[str, Any]]:
    return store.list_stress(limit)


@app.get("/api/stress/{stress_id}")
def get_stress(stress_id: str) -> dict[str, Any]:
    st = stress_manager.get(stress_id)
    if st:
        snap = st.snapshot()
        rec = store.get_stress(stress_id) or {}
        snap["name"] = rec.get("name")
        snap["config"] = rec.get("config")
        snap["results"] = store.list_stress_results(stress_id)
        return snap
    rec = store.get_stress(stress_id)
    if not rec:
        raise HTTPException(404, "Stress run not found")
    stats = rec.get("stats") or {}
    for key in ("strategies_total", "strategies_done", "survivors",
                "tests_requested", "tests_run", "elapsed", "throughput",
                "stages_requested", "bank_id"):
        rec.setdefault(key, stats.get(key))
    rec["results"] = store.list_stress_results(stress_id)
    return rec


@app.post("/api/stress/{stress_id}/stop")
def stop_stress(stress_id: str) -> dict[str, Any]:
    if not stress_manager.stop(stress_id):
        raise HTTPException(404, "Stress run is not active")
    return {"ok": True}


@app.get("/api/stress/{stress_id}/events")
def stress_events(stress_id: str):
    if not stress_manager.get(stress_id):
        rec = store.get_stress(stress_id)
        if not rec:
            raise HTTPException(404, "Stress run not found")

        def once():
            yield f"data: {json.dumps({'stress_id': stress_id, 'status': rec['status'], 'done': True})}\n\n"
        return StreamingResponse(once(), media_type="text/event-stream")

    def stream():
        last = None
        while True:
            st = stress_manager.get(stress_id)
            if not st:
                yield f"data: {json.dumps({'stress_id': stress_id, 'status': 'unknown', 'done': True})}\n\n"
                return
            snap = st.snapshot()
            payload = dict(snap)
            payload["done"] = snap["status"] in ("completed", "stopped", "failed")
            blob = json.dumps(payload)
            if blob != last:
                yield f"data: {blob}\n\n"
                last = blob
            if payload["done"]:
                return
            time.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


# -------------------------------------------------------------------- banks
@app.get("/api/banks")
def banks(group: str | None = None) -> list[dict[str, Any]]:
    return store.list_banks(group=group)


@app.get("/api/banks/{bank_id}")
def bank(bank_id: str) -> dict[str, Any]:
    rec = store.get_bank(bank_id)
    if not rec:
        raise HTTPException(404, "Bank not found")
    rec["strategies"] = store.list_bank_strategies(bank_id, limit=1000)
    return rec


@app.get("/api/banks/{bank_id}/diversity")
def bank_diversity(bank_id: str, threshold: float = 0.8,
                   limit: int = 200) -> dict[str, Any]:
    """Correlation, cluster and family report for one bank."""
    from .diversity import bank_report
    if not store.get_bank(bank_id):
        raise HTTPException(404, "Bank not found")
    return bank_report(bank_id, threshold=min(1.0, max(0.0, threshold)),
                       limit=min(500, max(2, limit)))


@app.get("/api/banks/{bank_id}/strategies/{strategy_id}")
def bank_strategy(bank_id: str, strategy_id: str) -> dict[str, Any]:
    rec = store.get_bank_strategy(bank_id, strategy_id)
    if not rec:
        raise HTTPException(404, "Bank strategy not found")
    rec["rules"] = describe(rec["spec"])
    return rec


def _bank_file(bank_id: str, strategy_id: str, suffix: str) -> pd.DataFrame | None:
    p = bank_dir(bank_id) / f"{strategy_id}_{suffix}.parquet"
    if not p.exists():
        return None
    return pd.read_parquet(p)


@app.get("/api/banks/{bank_id}/strategies/{strategy_id}/equity")
def bank_equity(bank_id: str, strategy_id: str) -> list[dict[str, Any]]:
    df = _bank_file(bank_id, strategy_id, "equity")
    if df is None:
        raise HTTPException(404, "Equity file missing")
    segs = df["segment"].astype(str).tolist() if "segment" in df.columns else ["IS"] * len(df)
    return [{"ts": str(t), "equity": round(float(e), 2), "segment": g}
            for t, e, g in zip(df["ts"], df["equity"], segs)]


@app.get("/api/banks/{bank_id}/strategies/{strategy_id}/trades")
def bank_trades(bank_id: str, strategy_id: str, limit: int = 1000) -> list[dict[str, Any]]:
    df = _bank_file(bank_id, strategy_id, "trades")
    if df is None:
        return []
    return df.head(limit).to_dict("records")


@app.get("/api/banks/{bank_id}/strategies/{strategy_id}/export-ea")
@app.get("/api/strategies/{strategy_id}/export-ea")
def export_strategy_ea(bank_id: str | None = None, strategy_id: str = "") -> Response:
    rec = None
    if bank_id:
        rec = store.get_bank_strategy(bank_id, strategy_id)
    if rec is None:
        rec = store.get_strategy(strategy_id)
    if not rec:
        raise HTTPException(404, "Strategy not found")
    from .mql5_ea import build_ea

    code = build_ea(rec.get("spec", {}) or {}, strategy_id)
    return Response(
        content=code,
        media_type="text/plain",
        headers={"Content-Disposition": f'attachment; filename="{strategy_id}.mq5"'},
    )


@app.delete("/api/banks/{bank_id}")
def delete_bank(bank_id: str) -> dict[str, Any]:
    ok = store.delete_bank(bank_id)
    try:
        import shutil
        from .settings import bank_dir
        d = bank_dir(bank_id)
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": ok}


@app.post("/api/banks/clear")
def clear_banks(group: str | None = None, source_run_id: str | None = None) -> dict[str, Any]:
    n = store.delete_banks(group=group, source_run_id=source_run_id)
    return {"deleted": n}





@app.post("/api/banks/hall-of-fame/add")
def add_to_hall_of_fame(strategy_id: str, source: str = "run") -> dict[str, Any]:
    # source: "run" (from strategies) or "bank:<bank_id>"
    if source.startswith("bank:"):
        bank_id_src = source.split(":", 1)[1]
        rec = store.get_bank_strategy(bank_id_src, strategy_id)
        if not rec:
            raise HTTPException(404, "Strategy not found in bank")
        src_run = rec.get("source_run_id")
        spec = rec.get("spec")
    else:
        rec = store.get_strategy(strategy_id)
        if not rec:
            raise HTTPException(404, "Strategy not found")
        src_run = rec.get("run_id")
        spec = rec.get("spec")
    hof = store.ensure_hall_of_fame()
    # copy files if present
    import shutil
    from .settings import bank_dir, result_dir
    src_dir = (bank_dir(source.split(":",1)[1]) if source.startswith("bank:")
               else result_dir(src_run))
    tgt = bank_dir(hof)
    for suffix in ("equity", "trades"):
        sp = src_dir / f"{strategy_id}_{suffix}.parquet"
        if sp.exists():
            shutil.copy2(sp, tgt / f"{strategy_id}_{suffix}.parquet")
    (tgt / f"{strategy_id}_spec.json").write_text(
        __import__("json").dumps(spec, indent=2))
    store.add_bank_strategy(hof, {
        "strategy_id": strategy_id,
        "source_run_id": src_run,
        "spec": spec,
        "symbol": rec.get("symbol"),
        "timeframe": rec.get("timeframe"),
        "direction": rec.get("direction"),
        "metrics_is": rec.get("metrics_is", {}),
        "metrics_oos": rec.get("metrics_oos", {}),
        "metrics_all": rec.get("metrics_all", {}),
        "score": rec.get("score", 0.0),
        "group": "hall_of_fame",
    })
    return {"bank_id": hof, "strategy_id": strategy_id}


GRID_SORTS = {"score", "trades", "symbol", "strategy_id", "sharpe",
              "return_dd", "net_return", "profit_factor", "win_rate",
              "max_dd", "stagnation_days"}

# Metrics the grid can filter on with a min/max range.
GRID_METRICS = {"sharpe", "return_dd", "profit_factor", "net_return",
                "max_dd", "win_rate", "stagnation_days", "trades"}


def _parse_filters(raw: list[str] | None) -> list[tuple[str, str, float | None, float | None]]:
    """Parse ``segment:metric:min:max`` filter params from the grid headers.

    An empty bound means no limit on that side; a filter with both bounds empty
    is dropped. Malformed entries are ignored instead of failing the request.
    """
    parsed: list[tuple[str, str, float | None, float | None]] = []
    for item in raw or ():
        parts = str(item).split(":")
        if len(parts) < 3:
            continue
        seg = parts[0].strip()
        metric = parts[1].strip()
        if seg not in ("is", "oos", "all") or metric not in GRID_METRICS:
            continue
        bounds: list[float | None] = []
        for part in (parts[2], parts[3] if len(parts) > 3 else ""):
            part = part.strip()
            if not part:
                bounds.append(None)
                continue
            try:
                bounds.append(float(part))
            except ValueError:
                bounds.append(None)
        if bounds[0] is None and bounds[1] is None:
            continue
        parsed.append((seg, metric, bounds[0], bounds[1]))
    return parsed


def _grid_value(row: dict[str, Any], key: str, segment: str) -> Any:
    if key == "score":
        return row.get("score")
    if key == "trades":
        bucket = row.get(f"metrics_{segment}")
        if bucket and bucket.get("trades") is not None:
            return bucket.get("trades")
        return row.get("trades")
    if key in ("symbol", "strategy_id"):
        return row.get(key)
    bucket = row.get(f"metrics_{segment}")
    if bucket is None and segment == "all":
        bucket = row.get("metrics_oos") or row.get("metrics_is")
    return (bucket or {}).get(key)


def _grid_rows(rows: list[dict[str, Any]], sort: str, order: str,
               segment: str, min_trades: float, min_sharpe: float,
               min_return_dd: float, min_net_return: float,
               metric: str = "", min_value: float | None = None,
               max_value: float | None = None,
               filters: list[tuple[str, str, float | None, float | None]] | None = None
               ) -> list[dict[str, Any]]:
    """Filter and sort a fetched page in memory (metric JSON is not indexed).

    ``metric`` with ``min_value`` / ``max_value`` is the general range filter: a
    missing bound means no limit on that side, and a row without the metric is
    dropped only when a bound is actually set. ``filters`` holds the per-column
    header filters, each already parsed as ``(segment, metric, min, max)``.
    """
    metric = metric if metric in GRID_METRICS else ""
    bounded = min_value is not None or max_value is not None
    ranges = list(filters or ())

    def keep(r: dict[str, Any]) -> bool:
        # 0 means "no filter", not "must be positive": negative metrics are
        # legitimate rows that the grid must still show.
        if min_trades > 0 and float(_grid_value(r, "trades", "all") or 0) < min_trades:
            return False
        if min_sharpe > 0 and float(_grid_value(r, "sharpe", segment) or 0) < min_sharpe:
            return False
        if min_return_dd > 0 and float(_grid_value(r, "return_dd", segment) or 0) < min_return_dd:
            return False
        if min_net_return > 0 and float(_grid_value(r, "net_return", segment) or 0) < min_net_return:
            return False
        if metric and bounded:
            value = _grid_value(r, metric, segment)
            if value is None:
                return False
            value = float(value)
            if min_value is not None and value < min_value:
                return False
            if max_value is not None and value > max_value:
                return False
        for seg, name, low, high in ranges:
            value = _grid_value(r, name, seg)
            if value is None:
                return False
            try:
                value = float(value)
            except (TypeError, ValueError):
                return False
            if low is not None and value < low:
                return False
            if high is not None and value > high:
                return False
        return True

    filtered = [r for r in rows if keep(r)]
    # A header sort carries its segment in the key, e.g. ``is_sharpe``.
    sort_segment = segment
    key = sort if sort in GRID_SORTS else "score"
    if sort.startswith("is_") and sort[3:] in GRID_SORTS:
        sort_segment, key = "is", sort[3:]
    elif sort.startswith("oos_") and sort[4:] in GRID_SORTS:
        sort_segment, key = "oos", sort[4:]
    desc = order != "asc"

    def value(row: dict[str, Any]) -> Any:
        return _grid_value(row, key, sort_segment)

    present = [r for r in filtered if value(r) is not None]
    missing = [r for r in filtered if value(r) is None]
    present.sort(key=value, reverse=desc)
    return present + missing


@app.get("/api/strategies")
def strategies(run_id: str | None = None, limit: int = 100,
               offset: int = 0,
               sort: str = "", order: str = "desc",
               segment: str = "oos",
               min_trades: float = 0, min_sharpe: float = 0,
               min_return_dd: float = 0,
               min_net_return: float = 0,
               metric: str = "", min_value: float | None = None,
               max_value: float | None = None,
               filters: list[str] = Query(default=[], alias="filter")) -> dict[str, Any]:
    segment = segment if segment in ("is", "oos", "all") else "oos"
    metric = metric if metric in GRID_METRICS else ""
    ranges = _parse_filters(filters)
    if (sort or order == "asc" or min_trades or min_sharpe or min_return_dd
            or min_net_return or metric or ranges):
        rows = store.list_strategies(run_id, limit=5000, offset=0)
        rows = _grid_rows(rows, sort, order, segment, min_trades, min_sharpe,
                          min_return_dd, min_net_return, metric, min_value,
                          max_value, ranges)
        return {"items": rows[offset:offset + limit], "total": len(rows),
                "limit": limit, "offset": offset, "sort": sort or "score",
                "segment": segment}
    rows = store.list_strategies(run_id, limit=limit, offset=offset)
    return {"items": rows, "total": store.count_strategies(run_id),
            "limit": limit, "offset": offset, "sort": "score",
            "segment": segment}


@app.get("/api/banks/{bank_id}/strategies")
def bank_strategies_grid(bank_id: str, limit: int = 500, offset: int = 0,
                         sort: str = "", order: str = "desc",
                         segment: str = "oos", min_trades: float = 0,
                         min_sharpe: float = 0, min_return_dd: float = 0,
                         min_net_return: float = 0) -> dict[str, Any]:
    if not store.get_bank(bank_id):
        raise HTTPException(404, "Bank not found")
    segment = segment if segment in ("is", "oos", "all") else "oos"
    rows = store.list_bank_strategies(bank_id, limit=1000, offset=0)
    rows = _grid_rows(rows, sort, order, segment, min_trades, min_sharpe,
                      min_return_dd, min_net_return)
    return {"items": rows[offset:offset + limit], "total": len(rows),
            "limit": limit, "offset": offset, "sort": sort or "score",
            "segment": segment}


@app.get("/api/strategies/{strategy_id}")
def strategy(strategy_id: str) -> dict[str, Any]:
    rec = store.get_strategy(strategy_id)
    if not rec:
        raise HTTPException(404, "Strategy not found")
    rec["rules"] = describe(rec["spec"])
    return rec


@app.get("/api/strategies/{strategy_id}/export")
def export_strategy(strategy_id: str) -> dict[str, Any]:
    rec = store.get_strategy(strategy_id)
    if not rec:
        # try banks
        for b in store.list_banks():
            r = store.get_bank_strategy(b["bank_id"], strategy_id)
            if r:
                rec = r
                break
    if not rec:
        raise HTTPException(404, "Strategy not found")
    return {
        "strategy_id": rec.get("strategy_id", strategy_id),
        "spec": rec.get("spec"),
        "symbol": rec.get("symbol"),
        "timeframe": rec.get("timeframe"),
        "direction": rec.get("direction"),
        "metrics_is": rec.get("metrics_is", {}),
        "metrics_oos": rec.get("metrics_oos", {}),
        "metrics_all": rec.get("metrics_all", {}),
        "score": rec.get("score", 0.0),
    }


class ImportStrategyRequest(BaseModel):
    bank_id: str | None = None
    strategy: dict[str, Any]


@app.post("/api/strategies/import")
def import_strategy(req: ImportStrategyRequest) -> dict[str, Any]:
    s = req.strategy
    sid = s.get("strategy_id") or ("imported-" + __import__("uuid").uuid4().hex[:8])
    bank_id = req.bank_id
    if not bank_id:
        bank_id = store.ensure_hall_of_fame()
    store.add_bank_strategy(bank_id, {
        "strategy_id": sid,
        "source_run_id": s.get("source_run_id", "imported"),
        "spec": s.get("spec", {}),
        "symbol": s.get("symbol"),
        "timeframe": s.get("timeframe"),
        "direction": s.get("direction"),
        "metrics_is": s.get("metrics_is", {}),
        "metrics_oos": s.get("metrics_oos", {}),
        "metrics_all": s.get("metrics_all", {}),
        "score": s.get("score", 0.0),
        "group": "hall_of_fame" if bank_id.startswith("bank_hof") else None,
    })
    return {"bank_id": bank_id, "strategy_id": sid}


@app.post("/api/strategies/validate")
def validate_spec(req: ValidateSpecRequest) -> dict[str, Any]:
    """Backtest a hand-written spec without storing it."""
    from .validation import evaluate as validate_result
    from .engine import (IndicatorCache, execution_timeframe, load_context,
                         run_backtest)
    from .strategy import Acceptance, SplitPlan, describe

    spec = req.spec or {}
    for key in ("entry", "exit", "risk"):
        if key not in spec:
            raise HTTPException(400, f"spec.{key} is required")
    symbol = (req.symbol or spec.get("symbol") or "").upper()
    timeframe = (req.timeframe or spec.get("timeframe") or "").upper()
    if not symbol or not timeframe:
        raise HTTPException(400, "symbol and timeframe are required")
    spec["symbol"], spec["timeframe"] = symbol, timeframe
    try:
        ctx = load_context(symbol, timeframe, req.oos_pct,
                           spec.get("session") or {},
                           execution_timeframe=execution_timeframe(
                               timeframe, (spec.get("meta") or {}).get("precision")),
                           purge_days=2)
        result = run_backtest(spec, ctx, IndicatorCache())
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc
    verdict = validate_result(result, Acceptance(), SplitPlan())
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "rules": describe(spec),
        "accepted": verdict["accepted"],
        "reason": verdict["reason"],
        "metrics_is": result.get("metrics_is"),
        "metrics_oos": result.get("metrics_oos"),
        "metrics_all": result.get("metrics_all"),
    }


@app.post("/api/strategies/manual")
def manual_strategy(req: ManualStrategyRequest) -> dict[str, Any]:
    """Store a hand-written spec: strategy row plus a bank copy."""
    import uuid

    from .engine import (IndicatorCache, execution_timeframe, load_context,
                         run_backtest)
    from .retest import _write_files, _slim
    from .strategy import describe, spec_hash

    spec = req.spec or {}
    for key in ("entry", "exit", "risk"):
        if key not in spec:
            raise HTTPException(400, f"spec.{key} is required")
    symbol = (req.symbol or spec.get("symbol") or "").upper()
    timeframe = (req.timeframe or spec.get("timeframe") or "").upper()
    if not symbol or not timeframe:
        raise HTTPException(400, "symbol and timeframe are required")
    spec["symbol"], spec["timeframe"] = symbol, timeframe
    try:
        ctx = load_context(symbol, timeframe, 40, spec.get("session") or {},
                           execution_timeframe=execution_timeframe(
                               timeframe, (spec.get("meta") or {}).get("precision")),
                           purge_days=2)
        result = run_backtest(spec, ctx, IndicatorCache())
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc

    sid = "manual_" + uuid.uuid4().hex[:8]
    direction = spec.get("direction") or "both"
    metrics_is = _slim(result.get("metrics_is") or {})
    metrics_oos = _slim(result.get("metrics_oos") or {})
    metrics_all = _slim(result.get("metrics_all") or {})
    score = float(metrics_oos.get("return_dd") or metrics_all.get("return_dd") or 0.0)
    store.insert_strategy({
        "strategy_id": sid, "run_id": "manual", "spec": spec,
        "spec_hash": spec_hash(spec), "symbol": symbol,
        "timeframe": timeframe, "direction": direction,
        "metrics_is": metrics_is, "metrics_oos": metrics_oos,
        "score": score, "correlation_max": None, "nearest_id": None,
        "trades": int(metrics_all.get("trades") or 0),
    })
    bank_id = req.bank_id or store.ensure_hall_of_fame()
    store.add_bank_strategy(bank_id, {
        "strategy_id": sid, "source_run_id": "manual", "spec": spec,
        "symbol": symbol, "timeframe": timeframe, "direction": direction,
        "metrics_is": metrics_is, "metrics_oos": metrics_oos,
        "metrics_all": metrics_all, "score": score,
        "group": "hall_of_fame" if bank_id.startswith("bank_hof") else None,
    })
    _write_files(bank_id, sid, result, ctx)
    return {"strategy_id": sid, "bank_id": bank_id,
            "rules": describe(spec),
            "metrics_is": metrics_is, "metrics_oos": metrics_oos}


@app.post("/api/strategies/{strategy_id}/optimize")
def optimize_strategy(strategy_id: str, body: OptimizeBody) -> dict[str, Any]:
    from .optimize import OptimizeRequest, optimize
    try:
        return optimize(OptimizeRequest(strategy_id=strategy_id, **body.model_dump()))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/strategies/{strategy_id}/optimization-profile")
def optimization_profile(strategy_id: str, body: ProfileBody) -> dict[str, Any]:
    from .optimize import ProfileRequest, optimization_profile as profile
    try:
        return profile(ProfileRequest(strategy_id=strategy_id, **body.model_dump()))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/retest")
def retest_bank(body: RetestRequest) -> dict[str, Any]:
    from .retest import retest
    try:
        return retest(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/strategies/{strategy_id}/equity")
def strategy_equity(strategy_id: str) -> list[dict[str, Any]]:
    rec = store.get_strategy(strategy_id)
    if not rec:
        raise HTTPException(404, "Strategy not found")
    p = result_dir(rec["run_id"]) / f"{strategy_id}_equity.parquet"
    if not p.exists():
        raise HTTPException(404, "Equity file missing")
    df = pd.read_parquet(p)
    if "segment" in df.columns:
        segs = df["segment"].astype(str).tolist()
    else:
        # Older files predate the segment column; derive it from the run config.
        segs = ["IS"] * len(df)
        rec_run = store.get_run(rec["run_id"]) or {}
        oos = float(rec_run.get("config", {}).get("oos_pct", 0))
        if oos > 0 and len(df):
            cut = int(round(len(df) * (1 - oos / 100.0)))
            segs = ["IS"] * cut + ["OOS"] * (len(df) - cut)
    return [{"ts": str(t), "equity": round(float(e), 2), "segment": g}
            for t, e, g in zip(df["ts"], df["equity"], segs)]


@app.get("/api/strategies/{strategy_id}/trades")
def strategy_trades(strategy_id: str, limit: int = 1000) -> list[dict[str, Any]]:
    rec = store.get_strategy(strategy_id)
    if not rec:
        raise HTTPException(404, "Strategy not found")
    p = result_dir(rec["run_id"]) / f"{strategy_id}_trades.parquet"
    if not p.exists():
        return []
    df = pd.read_parquet(p).head(limit)
    return df.to_dict("records")


# ----------------------------------------------------------------------- mt5
@app.get("/api/mt5/config")
def mt5_config() -> dict[str, Any]:
    """Settings the parity page should start with (folder and spread)."""
    prefs = mt5_prefs.load_prefs()
    return {"path": mt5_prefs.terminal_path(),
            "spread_pips": float(prefs.get("spread_pips") or 0)}


@app.post("/api/mt5/check")
def mt5_check(req: Mt5PathRequest) -> dict[str, Any]:
    try:
        result = check_terminal(req.path)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc
    # Remember a folder that actually holds a usable terminal, so the next run
    # (and a restarted server) does not ask for it again.
    if result.get("ok") and (result.get("terminal") or {}).get("ok"):
        mt5_prefs.remember_terminal_path(req.path)
    return result


@app.post("/api/mt5/build")
def mt5_build(req: Mt5BuildRequest) -> dict[str, Any]:
    try:
        return export_strategies(req.path, req.bank_id, req.strategy_ids)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/mt5/build-portfolio")
def mt5_build_portfolio(req: Mt5PortfolioBuildRequest) -> dict[str, Any]:
    try:
        return export_portfolio(req.path, req.bank_id, req.strategy_ids)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


# --------------------------------------------------------------- portfolio
@app.get("/api/portfolio/profiles")
def portfolio_profiles() -> list[dict[str, Any]]:
    from .profiles import list_profiles
    return list_profiles()


@app.get("/api/portfolio/mt5/strategies")
def portfolio_mt5_strategies() -> list[dict[str, Any]]:
    from .mt5_portfolio import list_strategies
    return list_strategies()


@app.post("/api/portfolio/mt5/upload")
async def portfolio_mt5_upload(
        files: list[UploadFile] = File(...)) -> dict[str, Any]:
    from .mt5_portfolio import ingest_report
    uploaded: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for upload in files:
        name = upload.filename or "report.html"
        try:
            raw = await upload.read()
            if not raw:
                raise ValueError("empty file")
            uploaded.append(ingest_report(raw, name))
        except Exception as exc:  # noqa: BLE001
            errors.append({"file": name, "error": str(exc)})
    return {"uploaded": uploaded, "errors": errors}


@app.delete("/api/portfolio/mt5/strategies/{strategy_id}")
def portfolio_mt5_delete(strategy_id: str) -> dict[str, Any]:
    from .mt5_portfolio import delete_strategy
    return {"ok": delete_strategy(strategy_id)}


@app.post("/api/portfolio/compose-mt5")
def portfolio_compose_mt5(req: Mt5PortfolioRequest) -> dict[str, Any]:
    from .mt5_portfolio import compose_mt5
    try:
        return compose_mt5(
            req.strategy_ids,
            max_corr=min(0.99, max(-0.99, req.max_corr)),
            vol_target=min(1.0, max(0.01, req.vol_target)),
            min_months=max(2, req.min_months),
            min_strategies=max(1, req.min_strategies),
            max_strategies=max(1, req.max_strategies),
            profile=req.profile,
            profile_overrides=req.profile_overrides,
            stages=req.stages,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/portfolio/compose")
def portfolio_compose(req: PortfolioRequest) -> dict[str, Any]:
    try:
        return compose_portfolio(
            req.bank_id, req.strategy_ids,
            max_corr=min(0.99, max(-0.99, req.max_corr)),
            vol_target=min(1.0, max(0.01, req.vol_target)),
            min_months=max(2, req.min_months),
            min_strategies=max(1, req.min_strategies),
            max_strategies=max(1, req.max_strategies),
            profile=req.profile,
            profile_overrides=req.profile_overrides,
            stages=req.stages,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/portfolio/export-ea")
def portfolio_export_ea(req: PortfolioExportRequest) -> Response:
    if not req.strategy_ids:
        raise HTTPException(400, "Select at least one strategy")
    recs = []
    for sid in req.strategy_ids:
        rec = store.get_bank_strategy(req.bank_id, sid) if req.bank_id else None
        if rec is None:
            rec = store.get_strategy(sid)
        if not rec:
            raise HTTPException(404, f"Strategy {sid} not found")
        recs.append((rec, sid))
    from .mql5_ea import build_portfolio_ea
    indicator_dir = ""
    if req.path:
        try:
            indicator_dir = check_terminal(req.path)["indicators"].get("folder") or ""
        except Exception:  # noqa: BLE001 - a bad folder must not block the download
            indicator_dir = ""
    code = build_portfolio_ea(
        [r.get("spec") or {} for r, _ in recs],
        [sid for _, sid in recs],
        indicator_dir=indicator_dir,
    )
    return Response(
        content=code,
        media_type="text/plain",
        headers={"Content-Disposition":
                 'attachment; filename="SQX_portfolio.mq5"'},
    )


@app.post("/api/mt5/compare")
def mt5_compare(req: Mt5CompareRequest) -> dict[str, Any]:
    try:
        return compare_with_sqx(req.path, req.bank_id, req.strategy_id,
                               req.threshold, req.from_date, req.to_date)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/mt5/tester")
def mt5_tester(req: Mt5TesterRequest) -> dict[str, Any]:
    try:
        return run_in_tester(
            req.path, req.bank_id, req.strategy_id, req.symbol,
            req.from_date, req.to_date, req.deposit, req.leverage, req.model,
            req.launch, req.login, req.password, req.server,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/mt5/tester/{launch_id}")
def mt5_tester_status(launch_id: str) -> dict[str, Any]:
    try:
        return launch_status(launch_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


# -------------------------------------------------- mt5 parity backtester
@app.post("/api/mt5/backtest")
def mt5_backtest_start(req: Mt5BacktestRequest) -> dict[str, Any]:
    from .mt5_backtest import manager as mt5_manager
    try:
        return mt5_manager.start(req.model_dump(), req.name)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/mt5/backtest")
def mt5_backtest_list(limit: int = 50) -> list[dict[str, Any]]:
    from .mt5_backtest import manager as mt5_manager
    return mt5_manager.list(min(200, max(1, limit)))


@app.get("/api/mt5/backtest/{mt5_run_id}")
def mt5_backtest_get(mt5_run_id: str) -> dict[str, Any]:
    from .mt5_backtest import manager as mt5_manager
    job = mt5_manager.get(mt5_run_id)
    if job is not None:
        snap = job.snapshot()
        snap["results"] = store.list_mt5_results(mt5_run_id)
        return snap
    rec = store.get_mt5_run(mt5_run_id)
    if not rec:
        raise HTTPException(404, "MT5 backtest not found")
    rec["results"] = store.list_mt5_results(mt5_run_id)
    return rec


@app.post("/api/mt5/backtest/{mt5_run_id}/stop")
def mt5_backtest_stop(mt5_run_id: str) -> dict[str, Any]:
    from .mt5_backtest import manager as mt5_manager
    if not mt5_manager.stop(mt5_run_id):
        raise HTTPException(404, "That MT5 backtest is not running")
    return {"ok": True}


@app.get("/api/mt5/backtest/{mt5_run_id}/events")
def mt5_backtest_events(mt5_run_id: str):
    from .mt5_backtest import manager as mt5_manager
    if mt5_manager.get(mt5_run_id) is None:
        rec = store.get_mt5_run(mt5_run_id)
        if not rec:
            raise HTTPException(404, "MT5 backtest not found")

        def once():
            payload = {"mt5_run_id": mt5_run_id, "status": rec["status"],
                       "done": True}
            yield f"data: {json.dumps(payload)}\n\n"
        return StreamingResponse(once(), media_type="text/event-stream")

    def stream():
        last = None
        while True:
            job = mt5_manager.get(mt5_run_id)
            if job is None:
                yield ("data: " + json.dumps(
                    {"mt5_run_id": mt5_run_id, "status": "unknown",
                     "done": True}) + "\n\n")
                return
            snap = job.snapshot()
            payload = dict(snap)
            payload["done"] = snap["status"] in ("completed", "stopped", "failed")
            blob = json.dumps(payload)
            if blob != last:
                last = blob
                yield f"data: {blob}\n\n"
            if payload["done"]:
                return
            time.sleep(1.0)

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/api/mt5/backtest/{mt5_run_id}/strategy/{strategy_id}")
def mt5_backtest_strategy(mt5_run_id: str, strategy_id: str) -> dict[str, Any]:
    rec = store.get_mt5_result(mt5_run_id, strategy_id)
    if not rec:
        raise HTTPException(404, "No result for that strategy yet")
    return rec


# ---------------------------------------------------------------- validation
def _validation_target(strategy_id: str, bank_id: str | None):
    rec = store.get_bank_strategy(bank_id, strategy_id) if bank_id else None
    if rec is None:
        rec = store.get_strategy(strategy_id)
    if not rec:
        raise HTTPException(404, "Strategy not found")
    spec = rec.get("spec") or {}
    symbol = rec.get("symbol") or spec.get("symbol")
    timeframe = rec.get("timeframe") or spec.get("timeframe")
    if not spec or not symbol or not timeframe:
        raise HTTPException(400, "Stored strategy has no runnable spec")
    return spec, symbol, timeframe


def _validation_context(symbol: str, timeframe: str, oos_pct: int,
                        purge_days: int = 2, precision: str | None = None):
    from .engine import execution_timeframe, load_context
    from .strategy import Session
    return load_context(symbol, timeframe, oos_pct, Session().model_dump(),
                        execution_timeframe=execution_timeframe(timeframe, precision),
                        purge_days=purge_days)


@app.post("/api/strategies/{strategy_id}/whatif")
def strategy_whatif(strategy_id: str, bank_id: str | None = None,
                    oos_pct: int = 40, max_per_day: int = 1) -> dict[str, Any]:
    from .engine import IndicatorCache, run_backtest
    from .whatif import variants
    spec, symbol, timeframe = _validation_target(strategy_id, bank_id)
    ctx = _validation_context(symbol, timeframe, oos_pct,
                              precision=(spec.get("meta") or {}).get("precision"))
    res = run_backtest(spec, ctx, IndicatorCache())
    balance = float((spec.get("risk") or {}).get("balance", 10_000.0) or 10_000.0)
    out = variants(res, balance, max_trades_per_day=max(1, max_per_day))
    out["strategy_id"] = strategy_id
    out["metrics"] = res["metrics_all"]
    return out


@app.post("/api/validation/walk-forward")
def validation_walk_forward(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    from .wfo import WalkForwardConfig, matrix, walk_forward
    payload = payload or {}
    sid = payload.get("strategy_id")
    if not sid:
        raise HTTPException(400, "strategy_id is required")
    spec, symbol, timeframe = _validation_target(sid, payload.get("bank_id"))
    ctx = _validation_context(symbol, timeframe, int(payload.get("oos_pct", 40)),
                              precision=(spec.get("meta") or {}).get("precision"))
    cfg = WalkForwardConfig(**(payload.get("config") or {}))
    seed = int(payload.get("seed", 2026))
    try:
        report = (matrix(spec, ctx, cfg=cfg, seed=seed)
                  if payload.get("matrix")
                  else walk_forward(spec, ctx, cfg, seed=seed))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    report["strategy_id"] = sid
    return report


@app.post("/api/validation/revalidate")
def validation_revalidate(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    from .revalidate import revalidate_bank, revalidate_strategy
    payload = payload or {}
    try:
        if payload.get("bank_id") and not payload.get("strategy_id"):
            return revalidate_bank(
                payload["bank_id"], limit=payload.get("limit"),
                oos_pct=int(payload.get("oos_pct", 40)),
                with_quick_checks=bool(payload.get("quick_checks", True)))
        sid = payload.get("strategy_id")
        if not sid:
            raise HTTPException(400, "bank_id or strategy_id is required")
        res = revalidate_strategy(
            sid, payload.get("bank_id"),
            oos_pct=int(payload.get("oos_pct", 40)),
            with_quick_checks=bool(payload.get("quick_checks", True)))
        store.insert_revalidation(res)
        return res
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/api/validation/revalidations")
def validation_revalidations(bank_id: str | None = None,
                             limit: int = 100) -> list[dict[str, Any]]:
    return store.list_revalidations(bank_id, limit=min(500, max(1, limit)))


# ------------------------------------------------------------------- frontend
if WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/")
    def index():
        return FileResponse(WEB_DIST / "index.html")

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(404, "Not found")
        f = WEB_DIST / full_path
        if f.exists() and f.is_file():
            return FileResponse(f)
        return FileResponse(WEB_DIST / "index.html")
