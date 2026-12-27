"""Position sizing: one definition shared by the engine, the EA and the replay.

Four modes:

``fixed_lot``
    the generation default: the same volume on every trade.

``risk_percent``
    needs a stop distance, because the loss at the stop is the denominator:
    ``lots = balance * pct / 100 / (sl_pips * pip_value_per_lot)``.

``lot_per_10k``
    for strategies without a stop loss, where a risk percentage has no
    denominator: ``lots = lot_per_10k * balance / 10_000``.

``fixed_risk``
    a constant money amount risked at the stop:
    ``lots = fixed_risk_money / (sl_pips * pip_value_per_lot)``.  It needs a
    stop loss, and unlike ``risk_percent`` it does not grow with the balance.

The EA implements the same arithmetic in MQL5 (``SQX_Lots``); the replay below
re-prices an extracted MT5 trade list with any of the modes, so the two can be
checked against each other on real trades.
"""

from __future__ import annotations

from typing import Any, Iterable

import numpy as np
import pandas as pd

SIZING_MODES = ("fixed_lot", "risk_percent", "lot_per_10k", "fixed_risk")

_ALIASES = {
    "fixed": "fixed_lot",
    "lot": "fixed_lot",
    "lots": "fixed_lot",
    "fixedlot": "fixed_lot",
    "risk": "risk_percent",
    "riskpercent": "risk_percent",
    "risk_pct": "risk_percent",
    "risk%": "risk_percent",
    "percent": "risk_percent",
    "lots_per_10k": "lot_per_10k",
    "lot_per_10k_usd": "lot_per_10k",
    "lotper10k": "lot_per_10k",
    "per_10k": "lot_per_10k",
    "lotper10k_usd": "lot_per_10k",
    "fixed_risk_money": "fixed_risk",
    "fixed_risk_usd": "fixed_risk",
    "risk_money": "fixed_risk",
    "fixed_money": "fixed_risk",
    "money_risk": "fixed_risk",
}

__all__ = [
    "SIZING_MODES",
    "normalise_mode",
    "round_lots",
    "pip_value_per_lot",
    "lots_for",
    "sizing_from_spec",
    "modes_for_spec",
    "mode_label",
    "replay",
]


def normalise_mode(mode: str | None) -> str:
    """Canonical mode name; anything unknown falls back to ``fixed_lot``."""
    text = str(mode or "fixed_lot").strip().lower().replace(" ", "_")
    text = _ALIASES.get(text, text)
    return text if text in SIZING_MODES else "fixed_lot"


def mode_label(mode: str | None) -> str:
    return {
        "fixed_lot": "Fixed lot",
        "risk_percent": "Risk %",
        "lot_per_10k": "Lots per 10k",
        "fixed_risk": "Fixed risk $",
    }.get(normalise_mode(mode), "Fixed lot")


def round_lots(lots: float, step: float = 0.01,
               min_lot: float = 0.01, max_lot: float = 100.0) -> float:
    """Round down to the broker's volume step, then clamp (as the EA does)."""
    step = float(step or 0.01)
    if step <= 0:
        step = 0.01
    value = float(lots or 0.0)
    if not np.isfinite(value) or value <= 0:
        return 0.0
    value = np.floor(value / step + 1e-9) * step
    if min_lot and value < float(min_lot):
        value = float(min_lot)
    if max_lot and value > float(max_lot):
        value = float(max_lot)
    return round(float(value), 8)


def pip_value_per_lot(pip_size: float, contract_size: float) -> float:
    """Money one pip moves for one lot, in the instrument's quote currency."""
    return float(pip_size or 0.0) * float(contract_size or 0.0)


def lots_for(mode: str | None, *, balance: float,
             fixed_lot: float = 0.1, risk_percent: float = 1.0,
             lot_per_10k: float = 0.1, fixed_risk_money: float = 100.0,
             sl_pips: float = 0.0,
             pip_value: float = 0.0, step: float = 0.01,
             min_lot: float = 0.01, max_lot: float = 100.0) -> float:
    """Volume for one entry.

    ``risk_percent`` without a usable stop or pip value degrades to
    ``lot_per_10k`` and then to ``fixed_lot`` — never to zero, because a
    silently skipped trade would look like a signal difference.
    """
    mode = normalise_mode(mode)
    balance = float(balance or 0.0)
    lots = 0.0
    if mode == "risk_percent":
        if balance > 0 and sl_pips > 0 and pip_value > 0:
            lots = (balance * float(risk_percent or 0.0) / 100.0
                    / (float(sl_pips) * float(pip_value)))
        elif balance > 0 and lot_per_10k > 0:
            lots = float(lot_per_10k) * balance / 10_000.0
        else:
            lots = float(fixed_lot or 0.0)
    elif mode == "lot_per_10k":
        lots = (float(lot_per_10k or 0.0) * balance / 10_000.0
                if balance > 0 else float(fixed_lot or 0.0))
    elif mode == "fixed_risk":
        if sl_pips > 0 and pip_value > 0 and fixed_risk_money > 0:
            lots = float(fixed_risk_money) / (float(sl_pips) * float(pip_value))
        elif balance > 0 and lot_per_10k > 0:
            lots = float(lot_per_10k) * balance / 10_000.0
        else:
            lots = float(fixed_lot or 0.0)
    else:
        lots = float(fixed_lot or 0.0)
    return round_lots(lots, step, min_lot, max_lot)


def sizing_from_spec(spec: dict[str, Any] | None) -> dict[str, Any]:
    """The sizing block of a strategy spec, with defaults filled in."""
    risk = (spec or {}).get("risk") or {}
    mode = normalise_mode(risk.get("sizing"))
    return {
        "mode": mode,
        "fixed_lot": float(risk.get("fixed_lot", 0.1) or 0.1),
        "risk_percent": float(risk.get("risk_percent", 1.0) or 1.0),
        "lot_per_10k": float(risk.get("lot_per_10k", 0.1) or 0.1),
        "fixed_risk_money": float(risk.get("fixed_risk_money", 100.0) or 100.0),
    }


def modes_for_spec(spec: dict[str, Any] | None) -> list[str]:
    """The modes that make sense for a strategy.

    ``risk_percent`` and ``fixed_risk`` only appear when the strategy has a stop
    loss; without one there is no distance to divide the risk by, so the UI
    hides them and the API falls back to ``lot_per_10k``.
    """
    ex = (spec or {}).get("exit") or {}
    sl = ex.get("stop_loss") or {}
    has_sl = (sl.get("mode") or "none") != "none"
    return ["fixed_lot", "lot_per_10k"] + (
        ["risk_percent", "fixed_risk"] if has_sl else [])


def _sl_pips(spec: dict[str, Any] | None, pip_value: float) -> float:
    """Stop distance in pips for a fixed-pip stop; 0 for ATR or no stop.

    An ATR stop's distance is only known bar by bar inside the simulation, so a
    trade-level replay uses the realised distance from the trade itself (see
    :func:`replay`); this helper only covers the static case.
    """
    sl = ((spec or {}).get("exit") or {}).get("stop_loss") or {}
    if (sl.get("mode") or "none") == "none":
        return 0.0
    if sl.get("type") == "fixed":
        return float(sl.get("pips", 0) or 0)
    return 0.0


def _instrument(mode_source: dict[str, Any] | None) -> dict[str, float]:
    inst = (mode_source or {})
    return {
        "pip_size": float(inst.get("pip_size", 0.0001) or 0.0001),
        "contract": float(inst.get("contract_size", 100_000) or 100_000),
        "min_lot": float(inst.get("min_lot", 0.01) or 0.01),
        "step": float(inst.get("lot_step", 0.01) or 0.01),
        "max_lot": float(inst.get("max_lot", 100.0) or 100.0),
    }


def _daily_equity(trades: pd.DataFrame, deposit: float) -> pd.DataFrame:
    """Balance after each trade, one row per day (the last one wins)."""
    if trades.empty:
        return pd.DataFrame({"ts": pd.Series(dtype="datetime64[ns]"),
                             "equity": pd.Series(dtype="float64")})
    frame = trades.copy()
    point = frame["exit_ts"] if "exit_ts" in frame else frame["entry_ts"]
    frame["ts"] = pd.to_datetime(point, unit="s", errors="coerce", utc=True)
    frame = frame.dropna(subset=["ts"]).sort_values("ts")
    frame["equity"] = float(deposit) + frame["profit"].fillna(0.0).cumsum()
    daily = frame.groupby(frame["ts"].dt.normalize())["equity"].last()
    return pd.DataFrame({"ts": daily.index.tz_localize(None),
                         "equity": daily.to_numpy(dtype=float)})


def trade_metrics(trades: pd.DataFrame, deposit: float) -> dict[str, Any]:
    """Metrics of a re-priced trade list, on daily equity like the engine."""
    from ..parity import equity_metrics

    if trades.empty:
        return {"trades": 0, "net_return": 0.0, "max_dd": 0.0,
                "return_dd": 0.0, "sharpe": 0.0, "profit_factor": 0.0,
                "win_rate": 0.0, "avg_trade": 0.0,
                "final_balance": round(float(deposit), 2)}
    pnl = pd.to_numeric(trades["profit"], errors="coerce").fillna(0.0)
    daily = _daily_equity(trades, deposit)
    out = equity_metrics(daily)
    wins = float(pnl[pnl > 0].sum())
    losses = float(abs(pnl[pnl < 0].sum()))
    out.update({
        "trades": int(len(pnl)),
        "profit_factor": round(wins / losses, 4) if losses > 0 else (
            999.0 if wins > 0 else 0.0),
        "win_rate": round(float((pnl > 0).mean() * 100), 2) if len(pnl) else 0.0,
        "avg_trade": round(float(pnl.mean()), 2) if len(pnl) else 0.0,
        "final_balance": round(float(deposit) + float(pnl.sum()), 2),
    })
    return out


def replay(trades: pd.DataFrame, *, deposit: float = 10_000.0,
           mode: str = "fixed_lot",            fixed_lot: float = 0.1, risk_percent: float = 1.0, lot_per_10k: float = 0.1,
           fixed_risk_money: float = 100.0,
           instrument: dict[str, Any] | None = None,
           sl_pips: float = 0.0) -> dict[str, Any]:
    """Re-price an extracted MT5 trade list under another sizing method.

    Prices, times and sides are taken as they happened; only the volume changes.
    Because P&L is linear in volume, the per-trade result at the traded volume
    is scaled to the new one, and the balance compounds trade by trade — the
    same thing the EA's ``SQX_Lots`` does on a live balance.

    ``sl_pips`` allows a fixed stop distance to be supplied for
    ``risk_percent``. Without it, the realised adverse excursion is not known, so
    the mode falls back to ``lot_per_10k`` exactly as the engine does.
    """
    inst = _instrument(instrument)
    pip_value = pip_value_per_lot(inst["pip_size"], inst["contract"])
    empty = pd.DataFrame(columns=["entry_ts", "exit_ts", "side", "entry", "exit",
                                  "lots", "profit"])
    if trades is None or len(trades) == 0:
        return {"mode": normalise_mode(mode), "trades": [],
                "equity": [], "metrics": trade_metrics(empty, deposit),
                "lots": [], "skipped": 0}

    frame = trades.copy().sort_values("entry_ts").reset_index(drop=True)
    if "profit" not in frame:
        sign = frame["side"].map({"long": 1.0, "short": -1.0}).fillna(0.0)
        frame["profit"] = (frame["exit"] - frame["entry"]) * sign
    balance = float(deposit)
    rows: list[dict[str, Any]] = []
    lots_used: list[float] = []
    skipped = 0
    for rec in frame.to_dict("records"):
        traded = float(rec.get("lots") or 0.0)
        net = float(rec.get("profit") or 0.0)
        if traded <= 0:
            skipped += 1
            continue
        unit = net / traded
        lots = lots_for(mode, balance=balance, fixed_lot=fixed_lot,
                        risk_percent=risk_percent, lot_per_10k=lot_per_10k,
                        fixed_risk_money=fixed_risk_money,
                        sl_pips=sl_pips, pip_value=pip_value,
                        step=inst["step"], min_lot=inst["min_lot"],
                        max_lot=inst["max_lot"])
        if lots <= 0:
            skipped += 1
            continue
        pnl = unit * lots
        balance += pnl
        lots_used.append(lots)
        rows.append({**rec, "lots": lots, "profit": round(pnl, 2),
                     "balance": round(balance, 2)})
    out = pd.DataFrame(rows, columns=list(frame.columns) +
                       (["balance"] if rows else []))
    points = _daily_equity(out, deposit) if len(out) else _daily_equity(empty, deposit)
    return {
        "mode": normalise_mode(mode),
        "trades": rows,
        "equity": [{"ts": str(t)[:10], "equity": round(float(v), 2)}
                   for t, v in zip(points["ts"], points["equity"])],
        "metrics": trade_metrics(out, deposit),
        "lots": [round(v, 4) for v in lots_used],
        "skipped": skipped,
        "deposit": float(deposit),
    }
