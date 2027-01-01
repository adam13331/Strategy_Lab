from __future__ import annotations

import json
import os
import time
from contextlib import asynccontextmanager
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
from .retester import RetesterRunRequest, RetesterSaveRequest
from .runner import manager, reason_keys
from .stress import StressConfig, default_stress_config
from .stress_runner import stress_manager
from .settings import (RAW_DIR, WEB_DIST, bank_dir, m1_path, result_dir,
                       stress_dir, tf_path)
from .auth import is_enabled, verify, load_auth, check_token, make_token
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
    ArchiveRequest,
    IndicatorParityRequest,
    PermanentPortfolioRequest,
    PermanentPortfolioExportRequest,
    PortfolioBacktestRequest,
)
from .store import store
from .strategy import GenerateConfig, default_config, describe
from .templates import delete_template, list_templates, save_template

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    try:
        from .notifications import start_poller
        start_poller()
    except Exception:  # noqa: BLE001 - notifications are optional
        pass
    yield


app = FastAPI(title="SQX Strategy Lab", version="0.1.0", lifespan=_lifespan)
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
    settings = dict(rt.__dict__)
    token_set = bool(str(settings.get("notify_telegram_token") or "").strip())
    settings["notify_telegram_token"] = ""  # never send the bot token back
    return {
        "settings": settings,
        "notify_token_set": token_set,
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


@app.get("/api/auth/status")
def auth_status() -> dict[str, Any]:
    return {"protected": False, "authenticated": False, "username": None}


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return _settings_payload()


@app.post("/api/settings")
def put_settings(req: SettingsRequest) -> dict[str, Any]:
    from .runtime import RuntimeSettings, load_runtime, save_runtime
    current = load_runtime()
    provided = set(req.model_fields_set)

    def value(name: str) -> Any:
        return getattr(req, name) if name in provided else getattr(current, name)

    performance = (req.performance if "performance" in provided
                   else current.performance)
    if performance not in ("low_memory", "balanced", "high_throughput"):
        raise HTTPException(400, "performance must be low_memory, balanced or high_throughput")
    # A blank token keeps the stored one; an omitted field keeps everything.
    new_token = (str(req.notify_telegram_token or "").strip()
                 if "notify_telegram_token" in provided else "")
    token = new_token or current.notify_telegram_token
    chat_id = (str(req.notify_telegram_chat_id or "").strip()
               if "notify_telegram_chat_id" in provided
               else current.notify_telegram_chat_id)
    save_runtime(RuntimeSettings(
        max_ram_mb=max(0, int(value("max_ram_mb"))),
        performance=performance,
        workers=max(0, int(value("workers"))),
        clear_cache_after_run=bool(value("clear_cache_after_run")),
        rust_only=bool(value("rust_only")),
        terminal_path=current.terminal_path,
        notify_enabled=bool(value("notify_enabled")),
        notify_telegram_token=token,
        notify_telegram_chat_id=chat_id,
        notify_generation=bool(value("notify_generation")),
        notify_accept=bool(value("notify_accept")),
        notify_stress=bool(value("notify_stress")),
        notify_mt5=bool(value("notify_mt5")),
    ))
    try:
        from .notifications import start_poller
        start_poller()
    except Exception:  # noqa: BLE001
        pass
    return _settings_payload()


@app.post("/api/settings/notifications/test")
def test_notification() -> dict[str, Any]:
    from .notifications import test_notification as send_test
    return send_test()


@app.post("/api/settings/notifications/detect-chat")
def detect_notification_chat() -> dict[str, Any]:
    from .notifications import detect_chats
    return detect_chats()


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


@app.post("/api/settings/delete")
def delete_stored_parts(body: dict[str, Any]) -> dict[str, Any]:
    """Delete chosen stored parts, or reset the runtime settings to defaults."""
    from .runtime import RuntimeSettings, load_runtime, save_runtime
    from .templates import clear_templates

    parts = [str(p) for p in (body.get("parts") or [])]
    out: dict[str, Any] = {}
    if "runs" in parts:
        out["runs"] = store.delete_all_runs()
    if "banks" in parts:
        out["banks"] = clear_databanks()
    if "stress" in parts:
        out["stress"] = store.delete_all_stress()
    if "mt5" in parts:
        out["mt5"] = store.delete_all_mt5_runs()
    if "archives" in parts:
        out["archives"] = store.delete_all_archives()
    if "templates" in parts:
        out["templates"] = clear_templates()
    if "settings" in parts:
        current = load_runtime()
        save_runtime(RuntimeSettings(
            terminal_path=current.terminal_path,
            notify_telegram_token=current.notify_telegram_token,
            notify_telegram_chat_id=current.notify_telegram_chat_id,
        ))
        out["settings"] = "reset"
    return out


@app.get("/api/symbols")
def symbols() -> list[dict[str, Any]]:
    out = store.symbols()
    by_symbol: dict[str, list[dict[str, Any]]] = {}
    for cache in store.bar_caches():        # one query, not one per symbol
        by_symbol.setdefault(cache["symbol"], []).append(cache)
    for s in out:
        s["bar_caches"] = by_symbol.get(s["symbol"], [])
        s["instrument"] = store.instrument(s["symbol"]) or infer(s["symbol"])
        # Average spread/slippage from the M1 bars (CSV may carry Spread/Slippage columns).
        s["avg_spread"] = None
        s["avg_slippage"] = None
        s["has_data"] = False
        source_name = Path(str(s.get("source_file") or "")).name
        s["has_source_data"] = bool(
            source_name and (RAW_DIR / source_name).is_file())
        try:
            import pyarrow.parquet as pq
            p = m1_path(s["symbol"])
            if p.is_file():
                pf = pq.ParquetFile(p)
                s["has_data"] = pf.metadata.num_rows > 0
                names = set(pf.schema_arrow.names)
                cols = [c for c in ("spread", "slippage") if c in names]
                if cols and s["has_data"]:
                    df = pd.read_parquet(p, columns=cols)
                    if "spread" in df.columns and len(df):
                        vals = pd.to_numeric(df["spread"], errors="coerce").dropna()
                        if len(vals):
                            s["avg_spread"] = float(vals.mean())
                    if "slippage" in df.columns and len(df):
                        vals = pd.to_numeric(df["slippage"], errors="coerce").dropna()
                        if len(vals):
                            s["avg_slippage"] = float(vals.mean())
        except Exception:  # noqa: BLE001
            s["has_data"] = False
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

@app.post("/api/instruments/import-spec")
def import_instrument_spec(body: dict[str, Any]) -> dict[str, Any]:
    """Populate an instrument record from a MetaTrader 5 symbol specification."""
    symbol = str(body.get("symbol") or "").upper()
    if not symbol or store.symbol(symbol) is None:
        raise HTTPException(404, "Symbol not found")
    spec = body.get("spec") or {}
    if isinstance(spec, dict) and "ConfigSymbols" in spec:
        entries = spec.get("ConfigSymbols") or []
        if not entries:
            raise HTTPException(400, "No symbols in specification")
        spec = entries[0]
    if not isinstance(spec, dict):
        raise HTTPException(400, "Invalid specification")
    from .instruments import from_mt5_spec
    existing = store.instrument(symbol) or {}
    account = existing.get("account_currency") or "USD"
    rec = from_mt5_spec(symbol, spec, account, base=existing)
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
    """Download the self-contained SQX_Indicators folder for MQL5.

    The archive extracts to one ``SQX_Indicators`` folder with every catalogue
    source (SQX ports and MT5 built-ins).  Paste that folder into
    ``MQL5/Indicators`` and compile the files.  Indicators not in the catalogue
    are left out: no strategy can reference them.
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
    readme = (
        "SQX Strategy Lab - MQL5 indicator pack\r\n"
        "\r\n"
        f"This self-contained folder has all {len(files)} indicator sources used\r\n"
        "by exported EAs: the SQX ports plus MetaTrader 5 built-ins (MACD, RSI,\r\n"
        "Bollinger Bands, MFI, OBV, Awesome Oscillator, Ultimate Oscillator,\r\n"
        "DeMarker, TRIX, Alligator, Donchian Channel).\r\n"
        "\r\n"
        "Copy the SQX_Indicators folder into MQL5/Indicators (MT5: File > Open\r\n"
        "Data Folder).  Keep every .mq5 file together in that folder.  Exported\r\n"
        "EAs find the indicators in this folder or in the Indicators root.\r\n"
        "\r\n"
        "iCustom() only loads compiled .ex5 files, so open\r\n"
        "MQL5/Indicators/SQX_Indicators in MetaEditor, select every .mq5 file\r\n"
        "and press F7.  The EA must run in the same terminal data folder.\r\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            zf.write(path, f"SQX_Indicators/{path.name}")
        zf.writestr("SQX_Indicators/README.txt", readme)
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
    if cfg.acceptance.oos_gates.min_trades > 25:
        warnings.append("High OOS min-trades gate will slow the search considerably")
    per_attempt = {"M5": 2.4, "M15": 1.0, "M30": 0.7, "H1": 0.7,
                   "H4": 0.3, "D1": 0.15}.get(cfg.timeframe, 1.5)
    est = int((cfg.target_accepted / 0.15) * per_attempt) if cfg.target_accepted else 0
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


@app.get("/api/overview/coverage")
def overview_coverage(limit: int = 8) -> dict[str, Any]:
    """What indicators and rule shapes recent runs accepted."""
    from .coverage import coverage
    return coverage(limit=limit)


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


@app.get("/api/runs/{run_id}/events")
def run_events(run_id: str, limit: int = 200) -> list[dict[str, Any]]:
    return store.list_run_events(run_id, min(1000, max(1, limit)))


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
    reasons = rec.get("reasons") or stats.get("reasons")
    if not reasons:
        # Older runs stored only attempt rows; rebuild the same breakdown.
        reasons = {}
        for raw in store.attempt_reasons(run_id):
            for key in reason_keys(raw):
                reasons[key] = reasons.get(key, 0) + 1
    rec["reasons"] = reasons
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
        from .holdout import take_look as _holdout_look
        _holdout_look(
            "stress", run_id=req.config.source_run_id or "",
            detail={"strategies": list(req.config.strategy_ids or [])})
    except Exception:  # noqa: BLE001 - the ledger must not block a stress run
        pass
    try:
        return stress_manager.start(req.config, req.name, clear_banks=req.clear_banks)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/stress")
def list_stress(limit: int = 50) -> list[dict[str, Any]]:
    return store.list_stress(limit)


def _enrich_stress_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach generation metrics and score to stress verdict rows."""
    seen: dict[str, dict[str, Any] | None] = {}
    for row in results:
        sid = str(row.get("strategy_id") or "")
        if sid not in seen:
            seen[sid] = store.get_strategy(sid)
        rec = seen[sid]
        if not rec:
            continue
        row.setdefault("metrics_is", rec.get("metrics_is") or {})
        row.setdefault("metrics_oos", rec.get("metrics_oos") or {})
        row.setdefault("score", rec.get("score"))
        row.setdefault("symbol", rec.get("symbol"))
        row.setdefault("timeframe", rec.get("timeframe"))
        row.setdefault("direction", rec.get("direction"))
        row.setdefault("robustness", rec.get("robustness") or {})
    return results


@app.get("/api/stress/{stress_id}")
def get_stress(stress_id: str) -> dict[str, Any]:
    st = stress_manager.get(stress_id)
    if st:
        snap = st.snapshot()
        rec = store.get_stress(stress_id) or {}
        snap["name"] = rec.get("name")
        snap["config"] = rec.get("config")
        snap["results"] = _enrich_stress_results(
            store.list_stress_results(stress_id))
        return snap
    rec = store.get_stress(stress_id)
    if not rec:
        raise HTTPException(404, "Stress run not found")
    stats = rec.get("stats") or {}
    for key in ("strategies_total", "strategies_done", "survivors",
                "tests_requested", "tests_run", "elapsed", "throughput",
                "stages_requested", "bank_id"):
        rec.setdefault(key, stats.get(key))
    rec["results"] = _enrich_stress_results(
        store.list_stress_results(stress_id))
    return rec


def _equity_rows(path: Path) -> list[dict[str, Any]]:
    """Equity parquet as chart points; missing or unreadable gives [] ."""
    if not path.is_file():
        return []
    try:
        df = pd.read_parquet(path)
    except Exception:  # noqa: BLE001 - keep the detail panel usable
        return []
    if df.empty or "ts" not in df.columns or "equity" not in df.columns:
        return []
    segs = (df["segment"].astype(str).tolist() if "segment" in df.columns
            else ["IS"] * len(df))
    return [{"ts": str(t), "equity": round(float(e), 2), "segment": g}
            for t, e, g in zip(df["ts"], df["equity"], segs)]


@app.get("/api/stress/{stress_id}/strategies/{strategy_id}/equity")
def stress_strategy_equity(stress_id: str, strategy_id: str) -> dict[str, Any]:
    """Baseline equity, executed-stage stress curves and the stored verdict."""
    rec = store.get_strategy(strategy_id)
    baseline: list[dict[str, Any]] = []
    if rec and rec.get("run_id"):
        baseline = _equity_rows(
            result_dir(rec["run_id"]) / f"{strategy_id}_equity.parquet")
    if not baseline:
        for b in store.list_banks():
            baseline = _equity_rows(
                bank_dir(b["bank_id"]) / f"{strategy_id}_equity.parquet")
            if baseline:
                break
    curves: list[dict[str, Any]] = []
    path = stress_dir(stress_id) / f"{strategy_id}_equity.parquet"
    if path.is_file():
        try:
            df = pd.read_parquet(path)
        except Exception:  # noqa: BLE001
            df = None
        if df is not None and not df.empty:
            for (stage, label), part in df.groupby(["stage", "label"],
                                                   sort=False):
                curves.append({
                    "stage": str(stage), "label": str(label),
                    "points": [{
                        "ts": str(pd.Timestamp(int(t), unit="s")),
                        "equity": round(float(e), 2),
                    } for t, e in zip(part["ts"], part["equity"])],
                })
    result = None
    for row in store.list_stress_results(stress_id):
        if row.get("strategy_id") == strategy_id:
            result = row
            break
    if result is not None:
        result = _enrich_stress_results([result])[0]
    return {"strategy_id": strategy_id, "baseline": baseline,
            "curves": curves, "result": result}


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
    raw_ts = df["ts"]
    if pd.api.types.is_datetime64_any_dtype(raw_ts):
        ts_list = raw_ts.astype(str).tolist()
    else:
        numeric = pd.to_numeric(raw_ts, errors="coerce")
        if len(raw_ts) and numeric.notna().all():
            unit = "ms" if float(numeric.abs().max()) > 1e11 else "s"
            ts_list = pd.to_datetime(numeric, unit=unit).astype(str).tolist()
        else:
            ts_list = raw_ts.astype(str).tolist()
    return [{"ts": str(t), "equity": round(float(e), 2), "segment": g}
            for t, e, g in zip(ts_list, df["equity"], segs)]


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
    from .provenance import missing as missing_provenance
    lack = missing_provenance(rec.get("provenance"))
    if lack:
        raise HTTPException(409, "Provenance missing: " + ", ".join(lack))
    from .mql5_ea import build_ea

    indicator_dir = ""
    try:
        raw = mt5_prefs.terminal_path()
        if raw:
            indicator_dir = check_terminal(raw)["indicators"].get("folder") or ""
    except Exception:  # noqa: BLE001 - a bad folder must not block the download
        indicator_dir = ""
    code = build_ea(rec.get("spec", {}) or {}, strategy_id,
                    indicator_dir=indicator_dir)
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
    if store.get_bank_strategy(hof, strategy_id):
        raise HTTPException(409, f"Strategy {strategy_id} is already in the Hall of Fame")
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
        "robustness": rec.get("robustness") or {},
        "score": rec.get("score", 0.0),
        "group": "hall_of_fame",
    })
    return {"bank_id": hof, "strategy_id": strategy_id}


@app.get("/api/strategies/{strategy_id}/lifecycle")
def strategy_lifecycle(strategy_id: str, bank_id: str | None = None
                       ) -> dict[str, Any]:
    from .lifecycle import build_dossier
    try:
        return build_dossier(strategy_id, bank_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/strategies/{strategy_id}/archive")
def archive_strategy(strategy_id: str, req: ArchiveRequest
                     ) -> dict[str, Any]:
    from .lifecycle import archive_strategy as save_archive
    try:
        return save_archive(strategy_id, req.name, req.bank_id)
    except ValueError as exc:
        msg = str(exc)
        raise HTTPException(409 if "already in the Hall of Fame" in msg else 404,
                            msg) from exc


@app.get("/api/archives")
def list_archives(strategy_id: str | None = None, limit: int = 100
                  ) -> list[dict[str, Any]]:
    from .lifecycle import list_archives as list_saved
    return list_saved(strategy_id, min(500, max(1, limit)))


@app.get("/api/archives/{archive_id}")
def get_archive(archive_id: str) -> dict[str, Any]:
    from .lifecycle import get_archive as load_archive
    rec = load_archive(archive_id)
    if not rec:
        raise HTTPException(404, "Archive not found")
    return rec


GRID_SORTS = {"score", "trades", "symbol", "strategy_id", "sharpe",
              "return_dd", "net_return", "profit_factor", "win_rate",
              "max_dd", "stagnation_days", "avg_trade", "t_score",
              "t_entry", "t_exit", "correlation_max"}

# Metrics the grid can filter on with a min/max range.
GRID_METRICS = {"sharpe", "return_dd", "profit_factor", "net_return",
                "max_dd", "win_rate", "stagnation_days", "trades",
                "avg_trade", "t_score", "t_entry", "t_exit", "score",
                "correlation_max"}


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
    if key == "correlation_max":
        return row.get("correlation_max")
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
    from .provenance import missing as missing_provenance
    lack = missing_provenance(rec.get("provenance"))
    if lack:
        raise HTTPException(409, "Provenance missing: " + ", ".join(lack))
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
        "provenance": rec.get("provenance") or {},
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
    bank = store.get_bank(bank_id) or {}
    if (bank.get("group") == "hall_of_fame"
            and store.get_bank_strategy(bank_id, sid)):
        raise HTTPException(409, f"Strategy {sid} is already in the Hall of Fame")
    from .provenance import provenance_for
    prov = s.get("provenance") or provenance_for(
        s.get("spec") or {}, symbol=s.get("symbol"),
        timeframe=s.get("timeframe"))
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
        "provenance": prov,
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
    from .scoring import score_strategy
    from .strategy import Acceptance
    score = score_strategy(metrics_is, metrics_oos, spec,
                           float(Acceptance().complexity_penalty))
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


@app.get("/api/retester/search")
def retester_search(q: str = "", limit: int = 60) -> dict[str, Any]:
    from .retester import search
    return search(q, limit)


@app.get("/api/retester/strategy/{strategy_id}")
def retester_strategy(strategy_id: str, bank_id: str = "") -> dict[str, Any]:
    from .retester import inspect_strategy
    try:
        return inspect_strategy(strategy_id, bank_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/retester/run")
def retester_run(body: RetesterRunRequest) -> dict[str, Any]:
    from .retester import run_strategy
    try:
        return run_strategy(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/retester/save")
def retester_save(body: RetesterSaveRequest) -> dict[str, Any]:
    from .retester import save_strategy
    try:
        return save_strategy(body)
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


# --------------------------------------------------------- indicator parity
@app.post("/api/indicator-parity/run")
def indicator_parity_run(req: IndicatorParityRequest) -> dict[str, Any]:
    from .indicator_parity_runner import indicator_parity_manager
    try:
        return indicator_parity_manager.start(req.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/indicator-parity/runs")
def indicator_parity_runs(limit: int = 25) -> list[dict[str, Any]]:
    from .indicator_parity_runner import indicator_parity_manager
    return indicator_parity_manager.list(limit=min(100, max(1, limit)))


@app.get("/api/indicator-parity/runs/{job_id}")
def indicator_parity_get(job_id: str) -> dict[str, Any]:
    from .indicator_parity_runner import indicator_parity_manager
    job = indicator_parity_manager.get(job_id)
    if not job:
        raise HTTPException(404, "Indicator parity run not found")
    return job


@app.get("/api/indicator-parity/runs/{job_id}/csv")
def indicator_parity_csv(job_id: str) -> FileResponse:
    from .indicator_parity_runner import indicator_parity_manager
    job = indicator_parity_manager.get(job_id)
    if not job:
        raise HTTPException(404, "Indicator parity run not found")
    raw = ((job.get("result") or {}).get("comparison_csv")
           or job.get("comparison_csv"))
    if not raw:
        raise HTTPException(404, "This run has no comparison CSV")
    path = Path(str(raw))
    if not path.is_file():
        raise HTTPException(404, "Comparison CSV file not found")
    return FileResponse(path, filename=path.name, media_type="text/csv")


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


@app.get("/api/portfolio/permanent/strategies")
def portfolio_permanent_strategies() -> list[dict[str, Any]]:
    from .permanent_portfolio import list_strategies
    return list_strategies()


@app.post("/api/portfolio/compose-permanent")
def portfolio_compose_permanent(req: PermanentPortfolioRequest) -> dict[str, Any]:
    from .permanent_portfolio import compose_permanent
    try:
        return compose_permanent(
            req.strategy_ids,
            max_corr=min(0.99, max(-0.99, req.max_corr)),
            vol_target=min(1.0, max(0.01, req.vol_target)),
            min_months=max(2, req.min_months),
            min_strategies=max(1, req.min_strategies),
            max_strategies=max(1, req.max_strategies),
            profile_rules=req.profile_rules,
            weights=req.weights,
            exposure=min(2.0, max(0.01, req.exposure)),
            prop_rules=req.prop_rules,
            shuffle_rounds=req.shuffle_rounds,
            seed=req.seed,
            weight_bounds=req.weight_bounds,
            weight_shuffles=req.weight_shuffles,
            use_vol_target=req.use_vol_target,
            max_p95_dd=max(0.0, min(100.0, req.max_p95_dd)),
            max_symbol_weight=max(0.0, min(1.0, req.max_symbol_weight)),
            cost_bps=max(0.0, min(1000.0, req.cost_bps)),
            benchmark_symbol=req.benchmark_symbol,
            participation_rate=max(0.0001, min(0.5, req.participation_rate)),
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/portfolio/backtest")
def portfolio_backtest(req: PortfolioBacktestRequest) -> dict[str, Any]:
    """Run the selected portfolio EA in the MT5 Backtester."""
    from .mt5_backtest import manager as mt5_manager
    if not req.strategy_ids:
        raise HTTPException(400, "Select at least one archived strategy")
    if not req.weights:
        raise HTTPException(400, "Portfolio weights are missing")
    from .mt5.compile import portfolio_stem
    name = portfolio_stem(req.strategy_ids)
    settings = req.model_dump()
    settings["strategy_ids"] = ["portfolio"]
    settings["portfolio"] = {
        "strategy_ids": req.strategy_ids,
        "weights": req.weights,
        "exposure": req.exposure,
        "label": name,
    }
    try:
        return mt5_manager.start(settings, name)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/portfolio/export-permanent-ea")
def portfolio_export_permanent_ea(req: PermanentPortfolioExportRequest) -> Response:
    if not req.strategy_ids:
        raise HTTPException(400, "Select at least one strategy")
    from .permanent_portfolio import export_permanent_ea
    indicator_dir = ""
    try:
        raw = (req.path or "").strip() or mt5_prefs.terminal_path()
        if raw:
            indicator_dir = check_terminal(raw)["indicators"].get("folder") or ""
    except Exception:  # noqa: BLE001 - a bad folder must not block the download
        indicator_dir = ""
    try:
        result = export_permanent_ea(
            req.strategy_ids, req.weights, req.exposure,
            indicator_dir=indicator_dir,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc
    from .mt5.compile import portfolio_stem
    _stem = portfolio_stem(req.strategy_ids)
    return Response(
        content=result["code"], media_type="text/plain",
        headers={"Content-Disposition":
                 f'attachment; filename="{_stem}.mq5"'},
    )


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
            profile_rules=req.profile_rules,
            use_vol_target=req.use_vol_target,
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
            use_vol_target=req.use_vol_target,
            min_months=max(2, req.min_months),
            min_strategies=max(1, req.min_strategies),
            max_strategies=max(1, req.max_strategies),
            profile_rules=req.profile_rules,
            weight_bounds=req.weight_bounds,
            weight_shuffles=req.weight_shuffles,
            exposure=min(2.0, max(0.01, req.exposure)),
            max_p95_dd=max(0.0, min(100.0, req.max_p95_dd)),
            max_symbol_weight=max(0.0, min(1.0, req.max_symbol_weight)),
            cost_bps=max(0.0, min(1000.0, req.cost_bps)),
            benchmark_symbol=req.benchmark_symbol,
            participation_rate=max(0.0001, min(0.5, req.participation_rate)),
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
    try:
        raw = (req.path or "").strip() or mt5_prefs.terminal_path()
        if raw:
            indicator_dir = check_terminal(raw)["indicators"].get("folder") or ""
    except Exception:  # noqa: BLE001 - a bad folder must not block the download
        indicator_dir = ""
    code = build_portfolio_ea(
        [r.get("spec") or {} for r, _ in recs],
        [sid for _, sid in recs],
        indicator_dir=indicator_dir,
    )
    from .mt5.compile import portfolio_stem
    _stem = portfolio_stem(req.strategy_ids)
    return Response(
        content=code,
        media_type="text/plain",
        headers={"Content-Disposition":
                 f'attachment; filename="{_stem}.mq5"'},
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


@app.post("/api/mt5/backtest/{mt5_run_id}/end")
def mt5_backtest_end(mt5_run_id: str) -> dict[str, Any]:
    from .mt5_backtest import manager as mt5_manager
    if not mt5_manager.end(mt5_run_id):
        raise HTTPException(404, "That MT5 backtest is not running")
    return {"ok": True}


@app.post("/api/mt5/backtest/{mt5_run_id}/resume")
def mt5_backtest_resume(mt5_run_id: str) -> dict[str, Any]:
    from .mt5_backtest import manager as mt5_manager
    try:
        return mt5_manager.resume(mt5_run_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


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
    # Attach the same rule text the bank/run detail pages show.  Both sides of
    # the parity check (the SQX engine and the exported MT5 EA) are built from
    # this one stored spec, so the rules are shared rather than duplicated.
    strategy_rec = None
    run = store.get_mt5_run(mt5_run_id) or {}
    bank_id = (run.get("bank_id") or "").strip()
    if bank_id:
        strategy_rec = store.get_bank_strategy(bank_id, strategy_id)
    if strategy_rec is None:
        strategy_rec = store.get_strategy(strategy_id)
    spec = (strategy_rec or {}).get("spec")
    if spec:
        rec["rules"] = describe(spec)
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
    from .holdout import HoldoutLimitError, take_look
    try:
        take_look("walk_forward", strategy_id=sid,
                  bank_id=payload.get("bank_id") or "",
                  detail={"seed": seed})
    except HoldoutLimitError as exc:
        raise HTTPException(409, str(exc)) from exc
    try:
        report = (matrix(spec, ctx, cfg=cfg, seed=seed)
                  if payload.get("matrix")
                  else walk_forward(spec, ctx, cfg, seed=seed))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    report["strategy_id"] = sid
    return report


@app.post("/api/validation/cpcv")
def validation_cpcv(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Score one strategy across purged CPCV splits (in-sample only by default)."""
    from .cpcv import cpcv_report
    payload = payload or {}
    sid = payload.get("strategy_id")
    if not sid:
        raise HTTPException(400, "strategy_id is required")
    spec, symbol, timeframe = _validation_target(sid, payload.get("bank_id"))
    ctx = _validation_context(
        symbol, timeframe, int(payload.get("oos_pct", 40)),
        precision=(spec.get("meta") or {}).get("precision"))
    try:
        report = cpcv_report(
            spec, ctx,
            groups=int(payload.get("groups", 6)),
            test_groups=int(payload.get("test_groups", 2)),
            purge_days=int(payload.get("purge_days", 2)),
            seed=int(payload.get("seed", 2026)),
            use_holdout=bool(payload.get("use_holdout", False)))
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
    except Exception as exc:  # noqa: BLE001 - holdout budget refusal
        from .holdout import HoldoutLimitError
        if isinstance(exc, HoldoutLimitError):
            raise HTTPException(409, str(exc)) from exc
        raise


@app.get("/api/holdout/looks")
def holdout_looks(strategy_id: str | None = None, purpose: str | None = None,
                  limit: int = 200) -> list[dict[str, Any]]:
    return store.list_holdout_looks(
        purpose=purpose, strategy_id=strategy_id,
        limit=min(1000, max(1, limit)))


@app.get("/api/holdout/summary")
def holdout_summary() -> dict[str, Any]:
    from .holdout import summary
    return summary()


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
