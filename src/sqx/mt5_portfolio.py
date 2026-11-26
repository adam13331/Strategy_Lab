"""Portfolios built from uploaded MetaTrader 5 backtest reports.

Each HTML report becomes one strategy: the report summary supplies the headline
metrics and the Deals table supplies every deal, from which a daily equity curve
is rebuilt. Portfolios are then composed from those curves with the same
correlation limit, sizing schemes and profiles the bank-based composer uses.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .mt5.report import _html_rows, _numbers, _percent, _row_value, _to_float
from .portfolio import DEFAULT_BASE, MAX_STRATEGIES, _build_portfolios, _metrics, _monthly
from .profiles import DEFAULT_PROFILE
from .settings import mt5_dir
from .store import store

__all__ = [
    "parse_report",
    "ingest_report",
    "list_strategies",
    "delete_strategy",
    "compose_mt5",
]

_DT_FORMATS = (
    "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M",
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
)
_PERIODS = {"MN": "MN1", "M1": "M1", "M5": "M5", "M15": "M15", "M30": "M30",
            "H1": "H1", "H4": "H4", "D1": "D1", "W1": "W1", "MN1": "MN1"}


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("latin-1", errors="replace")


def _deal_time(value: str) -> datetime | None:
    text = (value or "").strip()
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _accepted_period(value: str | None) -> str:
    text = (value or "").strip()
    m = re.match(r"([A-Za-z]{1,3}\d{0,2})", text)
    if not m:
        return ""
    token = m.group(1).upper()
    return _PERIODS.get(token, token)


def _symbol(value: str | None) -> str:
    text = (value or "").strip()
    for sep in (",", " "):
        if sep in text:
            text = text.split(sep, 1)[0]
    return text.strip().strip(";")


def _deals_header(rows: list[list[str]]) -> tuple[int, list[str]] | None:
    """Find the Deals table header (the Orders table has no Deal column)."""
    for i, row in enumerate(rows):
        cells = [c.strip().lower() for c in row]
        if cells and cells[0] == "time" and "deal" in cells and "profit" in cells:
            return i, cells
    return None


def _parse_deals(rows: list[list[str]], start: int,
                 header: list[str]) -> list[dict[str, Any]]:
    def col(name: str) -> int | None:
        return header.index(name) if name in header else None

    i_sym, i_type = col("symbol"), col("type")
    i_dir, i_vol = col("direction"), col("volume")
    i_price, i_comm = col("price"), col("commission")
    i_swap, i_profit = col("swap"), col("profit")
    i_comment = col("comment")

    deals: list[dict[str, Any]] = []
    for row in rows[start + 1:]:
        if not row or _deal_time(row[0]) is None:
            break

        def cell(index: int | None) -> str:
            return row[index] if index is not None and index < len(row) else ""

        def num(index: int | None) -> float:
            raw = cell(index).strip()
            if not raw or raw in ("-", "—"):
                return 0.0
            try:
                return _to_float(raw)
            except ValueError:
                return 0.0

        deals.append({
            "ts": _deal_time(row[0]),
            "symbol": cell(i_sym),
            "type": cell(i_type).lower(),
            "direction": cell(i_dir).lower(),
            "volume": num(i_vol),
            "price": num(i_price),
            "commission": num(i_comm),
            "swap": num(i_swap),
            "profit": num(i_profit),
            "comment": cell(i_comment),
        })
    return deals


def parse_report(text: str) -> dict[str, Any]:
    """Extract summary metrics, deals and a daily equity curve from one report."""
    rows = _html_rows(text)

    trades_txt = _numbers(_row_value(rows, ["total trades", "total trade"]))
    deposit = (_numbers(_row_value(rows, ["initial deposit"])) or [None])[0]
    profit = (_numbers(_row_value(rows, ["total net profit", "net profit"])) or [None])[0]
    sharpe = (_numbers(_row_value(rows, ["sharpe ratio", "sharpe"])) or [None])[0]
    profit_factor = (_numbers(_row_value(rows, ["profit factor"])) or [None])[0]
    win_rate = _percent(_row_value(rows, ["profit trades"]))
    dd_pct = _percent(_row_value(rows, ["equity drawdown maximal"]))
    if dd_pct is None:
        dd_pct = _percent(_row_value(rows, ["balance drawdown maximal"]))

    found = _deals_header(rows)
    if found is None:
        raise ValueError("no Deals table found in the report")
    header_idx, header = found
    deals = _parse_deals(rows, header_idx, header)
    if not deals:
        raise ValueError("the Deals table contains no deals")

    closed = [d for d in deals if d["direction"] == "out" or d["profit"] != 0]
    pnl = pd.Series(
        [d["profit"] + d["commission"] + d["swap"] for d in deals],
        index=pd.to_datetime([d["ts"] for d in deals]), dtype=float,
    )
    # Fold any weekend deals into the next business day instead of dropping the
    # profit when the daily curve is laid on a business-day calendar.
    business_day = pnl.index.normalize().map(lambda ts: ts + pd.offsets.BDay(0))
    pnl = pnl.groupby(business_day).sum().sort_index()
    start, end = pnl.index.min(), pnl.index.max()
    calendar = pd.date_range(start, end, freq="B")
    daily_pnl = pnl.reindex(calendar, fill_value=0.0)

    base = float(deposit or DEFAULT_BASE)
    equity = float(base) + daily_pnl.cumsum()
    rets = equity.pct_change()
    if len(rets):
        rets.iloc[0] = equity.iloc[0] / base - 1.0
    rets = rets.replace([np.inf, -np.inf], np.nan).dropna()

    computed = _metrics(rets)
    months = _monthly(rets) if len(rets) > 1 else pd.Series(dtype=float)
    deals_count = sum(1 for d in deals if d["profit"] != 0) or len(deals)
    trades = int(trades_txt[0]) if trades_txt else (len(closed) or deals_count)
    if win_rate is None and closed:
        win_rate = sum(1 for d in closed if d["profit"] > 0) / len(closed) * 100.0
    net_return = (float(profit) / base * 100.0) if profit is not None and base else computed["net_return"]
    max_dd = float(dd_pct) if dd_pct is not None else computed["max_dd"]
    return_dd = (net_return / max_dd) if max_dd else computed["return_dd"]

    metrics = {
        "trades": trades,
        "sharpe": round(float(sharpe), 3) if sharpe is not None else computed["sharpe"],
        "net_return": round(float(net_return), 2),
        "max_dd": round(float(max_dd), 2),
        "return_dd": round(float(return_dd), 3) if return_dd is not None else None,
        "profit_factor": round(float(profit_factor), 3) if profit_factor is not None else None,
        "win_rate": round(float(win_rate), 1) if win_rate is not None else None,
        "initial_deposit": round(base, 2),
        "net_profit": round(float(profit), 2) if profit is not None else None,
        "months": int(len(months)),
        "start": str(start.date()),
        "end": str(end.date()),
    }
    trades_df = pd.DataFrame([{
        "entry_ts": d["ts"],
        "symbol": d["symbol"],
        "side": d["type"],
        "direction": d["direction"],
        "volume": d["volume"],
        "price": d["price"],
        "commission": d["commission"],
        "swap": d["swap"],
        "pnl": d["profit"],
        "comment": d["comment"],
    } for d in deals])
    return {
        "metrics": metrics,
        "equity": pd.DataFrame({"ts": equity.index, "equity": equity.to_numpy()}),
        "trades": trades_df,
        "symbol": _symbol(_row_value(rows, ["symbol"])),
        "timeframe": _accepted_period(_row_value(rows, ["period"])),
    }


def _slug(filename: str) -> str:
    stem = Path(filename).stem
    slug = re.sub(r"[^A-Za-z0-9]+", "_", stem).strip("_").lower()
    return (slug or "report")[:40]


def list_strategies() -> list[dict[str, Any]]:
    return store.list_mt5_strategies()


def delete_strategy(strategy_id: str) -> bool:
    store.delete_mt5_strategy(strategy_id)
    try:
        import shutil
        shutil.rmtree(mt5_dir(strategy_id), ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass
    return True


def ingest_report(raw: bytes, filename: str) -> dict[str, Any]:
    """Parse one uploaded HTML report and store it as an individual strategy."""
    text = _decode(raw)
    parsed = parse_report(text)
    strategy_id = f"mt5_{_slug(filename)}_{uuid.uuid4().hex[:6]}"
    name = Path(filename).stem or strategy_id

    metrics = dict(parsed["metrics"])
    metrics["symbol"] = parsed["symbol"]
    metrics["timeframe"] = parsed["timeframe"]
    metrics["name"] = name
    metrics["source_file"] = filename

    folder = mt5_dir(strategy_id)
    (folder / "metrics.json").write_text(json.dumps(metrics, indent=2))
    parsed["equity"].to_parquet(folder / "equity.parquet", index=False)
    parsed["trades"].to_parquet(folder / "trades.parquet", index=False)
    (folder / "report.html").write_bytes(raw)

    store.insert_mt5_strategy(strategy_id, name, metrics, filename)
    return store.get_mt5_strategy(strategy_id) or {
        "strategy_id": strategy_id, "name": name, "metrics": metrics,
    }


def _returns(strategy_id: str, base: float) -> pd.Series | None:
    path = mt5_dir(strategy_id) / "equity.parquet"
    if not path.exists():
        return None
    try:
        df = pd.read_parquet(path)
    except Exception:  # noqa: BLE001
        return None
    if df.empty or "equity" not in df.columns or "ts" not in df.columns:
        return None
    eq = df.assign(ts=pd.to_datetime(df["ts"])).set_index("ts")["equity"] \
           .astype(float).sort_index()
    eq = eq[~eq.index.duplicated(keep="last")]
    if len(eq) < 5:
        return None
    rets = eq.pct_change()
    rets.iloc[0] = eq.iloc[0] / base - 1.0 if base > 0 else 0.0
    return rets.replace([np.inf, -np.inf], np.nan).dropna()


def compose_mt5(strategy_ids: list[str] | None = None,
                max_corr: float = 0.5, vol_target: float = 0.12,
                min_months: int = 6,
                min_strategies: int = 1, max_strategies: int = 999,
                profile: str = DEFAULT_PROFILE,
                profile_overrides: dict[str, Any] | None = None,
                stages: dict[str, Any] | None = None) -> dict[str, Any]:
    records = {r["strategy_id"]: r for r in store.list_mt5_strategies()}
    wanted = [sid for sid in (strategy_ids or list(records)) if sid in records]
    wanted = wanted[:MAX_STRATEGIES]
    if not wanted:
        raise ValueError("Upload at least one MT5 backtest first")

    from .portfolio import _stage_config

    resolved_stages = _stage_config(stages)
    daily: dict[str, pd.Series] = {}
    monthly: dict[str, pd.Series] = {}
    info: dict[str, dict[str, Any]] = {}
    bases: list[float] = []
    for sid in wanted:
        rec = records[sid]
        m = rec.get("metrics") or {}
        base = float(m.get("initial_deposit") or DEFAULT_BASE)
        bases.append(base)
        rets = _returns(sid, base)
        item = {
            "strategy_id": sid,
            "name": rec.get("name"),
            "symbol": m.get("symbol") or rec.get("symbol"),
            "timeframe": m.get("timeframe") or rec.get("timeframe"),
            "trades": m.get("trades"),
            "sharpe": m.get("sharpe"),
            "return_dd": m.get("return_dd"),
            "has_data": rets is not None,
            "months": 0,
            "monthly_vol": 0.0,
            "monthly_win_rate": 0.0,
            "included": False,
            "reason": "",
        }
        if rets is not None:
            month = _monthly(rets)
            if len(month) >= min_months:
                daily[sid] = rets
                monthly[sid] = month
                item["months"] = int(len(month))
                item["monthly_vol"] = (round(float(month.std(ddof=1)) * 100, 2)
                                       if len(month) > 1 else 0.0)
                item["monthly_win_rate"] = round(float((month > 0).mean()) * 100, 1)
            else:
                item["reason"] = f"only {len(month)} months of history"
        else:
            item["reason"] = "no equity data in this report"
        info[sid] = item

    base = max(bases) if bases else DEFAULT_BASE
    out = _build_portfolios(
        daily, monthly, info, base,
        max_corr=max_corr, vol_target=vol_target, min_months=min_months,
        min_strategies=min_strategies, max_strategies=max_strategies,
        profile=profile, profile_overrides=profile_overrides,
        resolved_stages=resolved_stages,
    )
    out["bank_id"] = "mt5_backtests"
    out["bank_name"] = "MT5 backtests"
    out["source"] = "mt5"
    return out
