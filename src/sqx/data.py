from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from .bars import BARS
from .instruments import infer
from .settings import RAW_DIR, m1_path
from .store import store

SYMBOL_RE = re.compile(r"^([A-Za-z0-9._]{3,20})-")


def detect_symbol(path: Path, override: str | None = None) -> str:
    if override:
        return override.upper().strip()
    m = SYMBOL_RE.match(path.name)
    if not m:
        raise ValueError(
            "Could not detect symbol from filename. Rename to SYMBOL-M1-...csv "
            "or pass a symbol explicitly."
        )
    return m.group(1).upper()


def list_csv_files() -> dict[str, Any]:
    """Scan the raw-data folder and report each CSV plus its detected symbol."""
    imported = {
        str(Path(s["source_file"]).expanduser().resolve()): s
        for s in store.symbols()
        if s.get("source_file")
    }
    imported_by_name: dict[str, dict[str, Any]] = {}
    for rec in imported.values():
        imported_by_name.setdefault(Path(rec["source_file"]).name, rec)
    files = []
    for path in sorted(RAW_DIR.glob("*.csv"), key=lambda p: p.name.lower()):
        try:
            symbol, error = detect_symbol(path), None
        except ValueError as exc:
            symbol, error = None, str(exc)
        rec = imported.get(str(path.resolve())) or imported_by_name.get(path.name)
        stat = path.stat()
        files.append({
            "name": path.name,
            "path": str(path),
            "symbol": symbol,
            "error": error,
            "size_bytes": stat.st_size,
            "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            "imported": rec is not None,
            "imported_rows": rec["rows"] if rec else None,
            "imported_at": rec["imported_at"] if rec else None,
        })
    return {"folder": str(RAW_DIR), "files": files}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _csv_format(path: Path) -> str:
    """Detect 'ohlc' or 'qdm_tick' format from the first line."""
    txt = path.read_text(errors="ignore")
    first = txt.splitlines()[0] if txt else ""
    parts = first.split(",")
    if len(parts) >= 5 and "Open" in first:
        return "ohlc"
    if len(parts) >= 3 and "bid" in first.lower():
        return "qdm_tick"
    return "ohlc"


def import_csv(path: str | Path, symbol: str | None = None) -> dict[str, Any]:
    """Import a Date,Time,OHLCV CSV into a normalized M1 Parquet file."""
    path = Path(path).expanduser()
    fmt = _csv_format(path)
    if fmt == "qdm_tick":
        raise NotImplementedError("QDM tick import needs engine spread-series support; see engine.py")
    path = Path(path).expanduser()
    if not path.is_absolute():
        candidate = RAW_DIR / path
        path = candidate if candidate.exists() else path
    if not path.exists():
        raise FileNotFoundError(f"CSV not found: {path}")
    sym = detect_symbol(path, symbol)
    out = m1_path(sym)
    out.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    src = str(path).replace("'", "''")
    tmp = str(out.with_suffix(".tmp.parquet")).replace("'", "''")

    with path.open("r", encoding="utf-8-sig", errors="ignore") as fh:
        header = [h.strip().strip('"') for h in fh.readline().strip().split(",")]
    double_cols = {"Open", "High", "Low", "Close", "Volume",
                   "Spread", "Slippage", "SpreadPoints", "SlippagePoints"}
    col_defs = []
    for name in header:
        kind = "DOUBLE" if name in double_cols else "VARCHAR"
        col_defs.append(f"'{name.replace(chr(39), chr(39) * 2)}':'{kind}'")
    extra_select = []
    if "Spread" in header:
        extra_select.append("coalesce(spread, 0) AS spread")
    if "Slippage" in header:
        extra_select.append("coalesce(slippage, 0) AS slippage")
    extra_raw = ""
    if "Spread" in header:
        extra_raw += ", CAST(Spread AS DOUBLE) AS spread"
    if "Slippage" in header:
        extra_raw += ", CAST(Slippage AS DOUBLE) AS slippage"
    base_select = "ts, open, high, low, close, coalesce(volume, 0) AS volume"
    if extra_select:
        base_select += ", " + ", ".join(extra_select)

    con.execute(
        f"""
        CREATE TEMP TABLE raw AS
        SELECT strptime(Date || ' ' || Time, '%Y%m%d %H:%M:%S') AS ts,
               CAST(Open AS DOUBLE)  AS open,
               CAST(High AS DOUBLE)  AS high,
               CAST(Low AS DOUBLE)   AS low,
               CAST(Close AS DOUBLE) AS close,
               CAST(Volume AS DOUBLE) AS volume{extra_raw}
        FROM read_csv('{src}', header=true,
            columns={{{', '.join(col_defs)}}})
        WHERE Date IS NOT NULL AND Time IS NOT NULL
        """
    )
    rows = con.execute("SELECT count(*) FROM raw").fetchone()[0]
    bad = con.execute(
        """SELECT count(*) FROM raw WHERE ts IS NULL OR open IS NULL
           OR high IS NULL OR low IS NULL OR close IS NULL
           OR high < low OR high < greatest(open, close)
           OR low > least(open, close)"""
    ).fetchone()[0]
    con.execute(
        f"""CREATE TEMP TABLE clean AS
           SELECT {base_select}
           FROM (SELECT *, row_number() OVER (PARTITION BY ts ORDER BY ts) AS rn
                 FROM raw
                 WHERE ts IS NOT NULL AND open IS NOT NULL AND high IS NOT NULL
                   AND low IS NOT NULL AND close IS NOT NULL
                   AND high >= low AND high >= greatest(open, close)
                   AND low <= least(open, close))
           WHERE rn = 1
           ORDER BY ts"""
    )
    clean_rows = con.execute("SELECT count(*) FROM clean").fetchone()[0]
    dupes = rows - clean_rows - bad
    con.execute(f"COPY clean TO '{tmp}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    con.close()

    # The bar backend takes ownership of the validated file: parquet moves it
    # into place, arctic loads it and drops the temporary copy.
    out.parent.mkdir(parents=True, exist_ok=True)
    quality = quality_report(Path(tmp))
    location = BARS.ingest(sym, "M1", Path(tmp))
    quality["source_rows"] = int(rows)
    quality["invalid_rows"] = int(bad)
    quality["duplicate_rows"] = int(dupes)

    store.upsert_symbol(
        symbol=sym,
        source_file=str(path),
        rows=quality["rows"],
        start_ts=quality["start"],
        end_ts=quality["end"],
        tz_assumed="UTC",
        sha256=sha256_file(path),
        quality=quality,
    )
    # Contract economics are inferred once; the Data page can override them.
    store.ensure_instrument(
        sym, **{k: v for k, v in infer(sym).items() if k != "symbol"})
    # old resamples are now stale
    for tf in ("M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"):
        BARS.remove(sym, tf)
    try:
        store.mark_revalidation_needed(sym, "New M1 data imported")
    except Exception:  # noqa: BLE001 - marking is advisory, import still succeeds
        pass
    return {"symbol": sym, "path": location, **quality}


def quality_report(path: Path) -> dict[str, Any]:
    con = duckdb.connect()
    src = str(path).replace("'", "''")
    row = con.execute(
        f"""SELECT count(*) AS rows, min(ts) AS start_ts, max(ts) AS end_ts,
                   count(*) - count(DISTINCT ts) AS duplicate_rows
            FROM read_parquet('{src}')"""
    ).fetchone()
    rows, start, end, dupes = row
    invalid = con.execute(
        f"""SELECT count(*) FROM read_parquet('{src}')
            WHERE high < low OR open > high OR open < low
               OR close > high OR close < low OR volume < 0"""
    ).fetchone()[0]
    years = con.execute(
        f"""SELECT year(ts) AS y, count(*) AS n FROM read_parquet('{src}')
            GROUP BY 1 ORDER BY 1"""
    ).fetchall()
    weekday = con.execute(
        f"""SELECT dayofweek(ts) AS dow, count(*) AS n FROM read_parquet('{src}')
            GROUP BY 1 ORDER BY 1"""
    ).fetchall()
    ts = con.execute(
        f"SELECT epoch(ts)::BIGINT FROM read_parquet('{src}') ORDER BY ts"
    ).fetchnumpy()["CAST(epoch(ts) AS BIGINT)"]
    con.close()

    diffs = np.diff(ts)
    gaps = diffs[diffs > 60]
    top_gaps = sorted((int(g) for g in gaps), reverse=True)[:10]
    quality = {
        "rows": int(rows),
        "start": str(start),
        "end": str(end),
        "duplicate_rows": int(dupes),
        "invalid_rows": int(invalid),
        "years": {str(y): int(n) for y, n in years},
        "weekday_counts": {str(d): int(n) for d, n in weekday},
        "gaps_over_1min": int((diffs > 60).sum()),
        "gaps_over_1day": int((diffs > 86400).sum()),
        "largest_gaps_seconds": top_gaps,
        "inferred_tz": "UTC (week opens Sunday 22:00, closes Friday 22:00)",
    }
    return quality


def resample(symbol: str, timeframes: list[str], anchor: str = "UTC") -> list[dict[str, Any]]:
    import pandas as pd

    from .settings import TF_PANDAS

    if not BARS.exists(symbol, "M1"):
        raise FileNotFoundError(f"No M1 data for {symbol}. Import a CSV first.")
    df = BARS.read(symbol, "M1")
    df["ts"] = pd.to_datetime(df["ts"])
    df = df.set_index("ts").sort_index()
    out = []
    for tf in timeframes:
        tf = tf.upper()
        if tf == "M1":
            path = BARS.location(symbol, "M1")
            rows = len(df)
            start, end = df.index[0], df.index[-1]
        else:
            rule = TF_PANDAS[tf]
            agg = df.resample(rule, label="left", closed="left", origin="start_day").agg(
                open=("open", "first"),
                high=("high", "max"),
                low=("low", "min"),
                close=("close", "last"),
                volume=("volume", "sum"),
            ).dropna()
            if len(agg):
                # drop a trailing bucket that is not complete yet
                dur = (agg.index[-1] + pd.tseries.frequencies.to_offset(rule)) - agg.index[-1]
                if agg.index[-1] + dur > df.index[-1] + pd.Timedelta(minutes=1):
                    agg = agg.iloc[:-1]
            agg = agg.reset_index()
            path = BARS.write(symbol, tf, agg)
            rows = len(agg)
            start, end = (agg["ts"].iloc[0], agg["ts"].iloc[-1]) if rows else (None, None)
        store.set_bar_cache(symbol, tf, anchor, int(rows), start, end, str(path))
        out.append({"symbol": symbol, "timeframe": tf, "rows": int(rows),
                    "start": str(start), "end": str(end), "path": str(path)})
    return out
