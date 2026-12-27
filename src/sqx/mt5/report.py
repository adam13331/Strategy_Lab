"""Reading an MT5 tester report and comparing it with the SQX baseline."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from ..store import store
from .compile import _file_stem
from .paths import _read_text
from .terminal import check_terminal

__all__ = [
    "_RowParser",
    "_html_rows",
    "_row_value",
    "_to_float",
    "_numbers",
    "_percent",
    "parse_tester_report",
    "report_path",
    "_find_report",
    "_similarity",
    "_epoch_utc",
    "compare_with_sqx",
]

# ---------------------------------------------------------- tester report
class _RowParser(HTMLParser):
    """Collect the text of every table row cell from an MT5 HTML report."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list) -> None:  # noqa: ANN001
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _html_rows(text: str) -> list[list[str]]:
    parser = _RowParser()
    try:
        parser.feed(text)
    except Exception:  # noqa: BLE001
        pass
    return parser.rows


def _row_value(rows: list[list[str]], labels: list[str]) -> str | None:
    for row in rows:
        for i, cell in enumerate(row):
            norm = cell.strip().lower().rstrip(":").strip()
            if any(norm == lab or norm.startswith(lab) for lab in labels):
                return " ".join(row[i + 1:]) if i + 1 < len(row) else ""
    return None


REPORT_LABELS: dict[str, list[str]] = {
    "trades": ["total trades", "total trade"],
    "sharpe": ["sharpe ratio", "sharpe"],
    "net_profit": ["total net profit", "net profit"],
    "deposit": ["initial deposit", "deposit"],
    "equity_dd": ["equity drawdown maximal", "max equity drawdown"],
    "balance_dd": ["balance drawdown maximal", "max balance drawdown"],
    "profit_factor": ["profit factor"],
    "bars": ["bars"],
}


def report_bars(path: Path) -> int | None:
    """Bar count of a tester report, independent of the terminal language."""
    rows = _html_rows(_read_text(path))
    txt = _row_value(rows, REPORT_LABELS["bars"])
    nums = _numbers(txt)
    return int(nums[0]) if nums else None


def _to_float(raw: str) -> float:
    """Parse a report number, accepting space/comma thousands and comma decimals."""
    raw = raw.replace(" ", "").replace("\u00a0", "")
    if "," in raw and "." in raw:
        raw = raw.replace(",", "")
    elif "," in raw:
        raw = raw.replace(",", ".")
    return float(raw)


def _numbers(text: str | None) -> list[float]:
    if not text:
        return []
    out: list[float] = []
    for m in re.finditer(r"[-+]?\d[\d\s]*(?:[.,]\d+)?", text):
        try:
            out.append(_to_float(m.group(0)))
        except ValueError:
            continue
    return out


def _percent(text: str | None) -> float | None:
    if not text or "%" not in text:
        return None
    hits = re.findall(r"([-+]?\d[\d\s]*(?:[.,]\d+)?)\s*%", text)
    if not hits:
        return None
    try:
        return _to_float(hits[-1])
    except ValueError:
        return None


def parse_tester_report(path: Path) -> dict[str, Any]:
    """Extract the metrics SQX compares against from an MT5 tester report."""
    rows = _html_rows(_read_text(path))
    trades_txt = _row_value(rows, ["total trades", "total trade"])
    sharpe_txt = _row_value(rows, ["sharpe ratio", "sharpe"])
    profit_txt = _row_value(rows, ["total net profit", "net profit"])
    deposit_txt = _row_value(rows, ["initial deposit", "deposit"])
    equity_dd = _row_value(rows, ["equity drawdown maximal"])
    balance_dd = _row_value(rows, ["balance drawdown maximal"])
    pf_txt = _row_value(rows, ["profit factor"])

    trades = _numbers(trades_txt)
    deposit = (_numbers(deposit_txt) or [None])[0]
    profit = (_numbers(profit_txt) or [None])[0]
    dd_pct = _percent(equity_dd) if _percent(equity_dd) is not None else _percent(balance_dd)
    net_return = None
    if profit is not None and deposit:
        net_return = profit / deposit * 100
    return_dd = None
    if net_return is not None and dd_pct:
        return_dd = net_return / dd_pct
    return {
        "report": str(path),
        "trades": int(trades[0]) if trades else None,
        "sharpe": (_numbers(sharpe_txt) or [None])[0],
        "net_profit": profit,
        "initial_deposit": deposit,
        "net_return": round(net_return, 4) if net_return is not None else None,
        "max_dd": dd_pct,
        "return_dd": round(return_dd, 4) if return_dd is not None else None,
        "profit_factor": (_numbers(pf_txt) or [None])[0],
    }


def report_path(mql5: Path, strategy_id: str) -> Path:
    return mql5.parent / "SQX_reports" / f"{_file_stem(strategy_id)}.htm"


def _find_report(mql5: Path, strategy_id: str) -> Path | None:
    stem = _file_stem(strategy_id)
    for ext in (".htm", ".html"):
        p = mql5.parent / "SQX_reports" / f"{stem}{ext}"
        if p.is_file():
            return p
    return None


def _similarity(sqx: float | None, mt5: float | None) -> tuple[float | None, float | None]:
    """(mt5/sqx ratio, closeness in 0..1) for one metric."""
    if sqx in (None, 0) or mt5 is None:
        return None, None
    ratio = mt5 / sqx
    if ratio <= 0:
        return round(ratio, 4), 0.0
    return round(ratio, 4), round(min(ratio, 1.0 / ratio), 4)


def _epoch_utc(value: str, default: date | None = None,
               end_of_day: bool = False) -> int | None:
    text = (value or "").strip()
    if not text:
        if default is None:
            return None
        d = default
    else:
        try:
            d = datetime.strptime(text.replace(".", "-"), "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError(f"Invalid date: {value}") from exc
    dt = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    if end_of_day:
        dt = dt.replace(hour=23, minute=59, second=59)
    return int(dt.timestamp())


def compare_with_sqx(raw_path: str, bank_id: str, strategy_id: str,
                     threshold: float = 0.7, from_date: str = "",
                     to_date: str = "") -> dict[str, Any]:
    """Compare the last MT5 tester report with the strategy's SQX metrics.

    The SQX baseline is recomputed from the bank's daily equity over the same
    window as the tester run.  Comparing a full-history MT5 run against stored
    OOS-only metrics (the old behaviour) made correct EAs look wrong.
    """
    from ..parity import equity_metrics, window_trade_count
    from ..settings import bank_dir

    chk = check_terminal(raw_path)
    if not chk["mql5"]["ok"]:
        raise ValueError("The MQL5 data folder was not found; check the folder first")
    rec = store.get_bank_strategy(bank_id, strategy_id)
    if not rec:
        raise ValueError("Strategy not found in this bank")
    mql5 = Path(chk["mql5"]["path"])

    found = _find_report(mql5, strategy_id)
    mt5 = parse_tester_report(found) if found else None
    report = found or report_path(mql5, strategy_id)
    if mt5 is None:
        return {
            "ready": False,
            "report": str(report),
            "message": "No MT5 tester report yet. Run the strategy in the tester "
                       "and it will appear here when the test finishes.",
            "baseline": "oos",
            "rows": [],
            "similar_count": 0,
            "compared": 0,
            "threshold": threshold,
            "mt5": {},
        }

    eq_path = bank_dir(bank_id) / f"{strategy_id}_equity.parquet"
    tr_path = bank_dir(bank_id) / f"{strategy_id}_trades.parquet"
    if eq_path.is_file():
        start = _epoch_utc(from_date)
        end = _epoch_utc(to_date, end_of_day=True)
        n = (window_trade_count(tr_path, start, end)
             if tr_path.is_file() else None)
        sqx = equity_metrics(eq_path, start, end, trades=n)
        baseline = "window"
    else:
        oos = rec.get("metrics_oos") or {}
        baseline = "oos" if (oos.get("trades") or 0) > 0 else "is"
        sqx = oos if baseline == "oos" else (rec.get("metrics_is") or {})

    rows: list[dict[str, Any]] = []
    for key, label in (
        ("trades", "Trades"),
        ("sharpe", "Sharpe ratio"),
        ("net_return", "Net return %"),
        ("max_dd", "Max drawdown %"),
        ("return_dd", "Return / drawdown"),
    ):
        a = sqx.get(key)
        b = mt5.get(key)
        ratio, similarity = _similarity(
            float(a) if a is not None else None,
            float(b) if b is not None else None)
        rows.append({
            "key": key,
            "label": label,
            "sqx": a,
            "mt5": b,
            "ratio": ratio,
            "similarity": similarity,
            "within": bool(similarity is not None and similarity >= threshold),
        })
    compared = [r for r in rows if r["similarity"] is not None]
    return {
        "ready": True,
        "report": str(report),
        "message": None,
        "baseline": baseline,
        "rows": rows,
        "similar_count": sum(1 for r in compared if r["within"]),
        "compared": len(compared),
        "threshold": threshold,
        "mt5": mt5,
    }
