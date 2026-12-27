"""Bar storage backend: parquet by default, ArcticDB (LMDB) when requested.

``SQX_STORE=parquet`` (default) keeps the historical layout
``data/parquet/<SYMBOL>/<tf>.parquet``.  ``SQX_STORE=arctic`` stores the same
frames in an ArcticDB LMDB library under ``data/arctic`` instead; nothing else
in the app knows the difference because every reader and writer goes through
``BARS``.

ArcticDB pins ``pandas<3``, so enabling it means the environment must be
installed with the ``arctic`` extra (``uv pip install -e ".[arctic]"``).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pandas as pd

from .settings import (ARCTIC_DIR, ARCTIC_MAP_SIZE, STORE_BACKEND, m1_path,
                       tf_path)

COLUMNS = ["ts", "open", "high", "low", "close", "volume", "spread", "slippage"]


def _flat(frame: pd.DataFrame) -> pd.DataFrame:
    """Normalise any bar frame to ``ts,open,high,low,close,volume`` ascending.

    The timestamp unit is pinned to microseconds so a frame read from arctic is
    identical to the same frame read from parquet (ArcticDB round-trips at
    nanosecond resolution, parquet does not).
    """
    df = frame.reset_index()
    if "ts" not in df.columns and "index" in df.columns:
        df = df.rename(columns={"index": "ts"})
    keep = [c for c in COLUMNS if c in df.columns]
    df = df.loc[:, keep]
    ts = pd.to_datetime(df["ts"])
    if hasattr(ts, "dt"):
        ts = ts.dt.as_unit("us")
    df["ts"] = ts
    return df.sort_values("ts").reset_index(drop=True)


def _dedupe(frame: pd.DataFrame) -> pd.DataFrame:
    df = _flat(frame)
    return df.drop_duplicates("ts", keep="last").reset_index(drop=True)


class ParquetBars:
    """The default store: one ZSTD parquet file per symbol/timeframe."""

    name = "parquet"

    def __init__(self, root: Path | None = None) -> None:
        # ``root`` lets tests point the store at a temporary directory without
        # touching the app's data folder.
        self._root = root

    def _path(self, symbol: str, timeframe: str) -> Path:
        tf = timeframe.upper()
        if self._root is not None:
            name = "m1.parquet" if tf == "M1" else f"{tf.lower()}.parquet"
            return self._root / symbol / name
        return m1_path(symbol) if tf == "M1" else tf_path(symbol, tf)

    def location(self, symbol: str, timeframe: str) -> str:
        return str(self._path(symbol, timeframe))

    def exists(self, symbol: str, timeframe: str) -> bool:
        return self._path(symbol, timeframe).is_file()

    def read(self, symbol: str, timeframe: str) -> pd.DataFrame:
        path = self._path(symbol, timeframe)
        if not path.is_file():
            raise FileNotFoundError(
                f"Missing {symbol} {timeframe.upper()} bars. Resample the data first.")
        return _flat(pd.read_parquet(path))

    def write(self, symbol: str, timeframe: str, frame: pd.DataFrame) -> str:
        path = self._path(symbol, timeframe)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp.parquet")
        _flat(frame).to_parquet(tmp, index=False, compression="zstd")
        os.replace(tmp, path)
        return str(path)

    def ingest(self, symbol: str, timeframe: str, parquet_path: Path) -> str:
        """Adopt an already-validated parquet file (DuckDB wrote it)."""
        path = self._path(symbol, timeframe)
        path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(parquet_path, path)
        return str(path)

    def append(self, symbol: str, timeframe: str, frame: pd.DataFrame) -> str:
        if not self.exists(symbol, timeframe):
            return self.write(symbol, timeframe, frame)
        return self.write(
            symbol, timeframe,
            _dedupe(pd.concat([self.read(symbol, timeframe), frame])))

    def remove(self, symbol: str, timeframe: str) -> None:
        path = self._path(symbol, timeframe)
        if path.is_file():
            path.unlink()

    def stamp(self, symbol: str) -> str:
        """Cheap change token used to invalidate derived caches."""
        try:
            st = self._path(symbol, "M1").stat()
        except OSError:
            return "0_0"
        return f"{int(st.st_mtime)}_{st.st_size}"


class ArcticBars:
    """Opt-in store: one ArcticDB symbol per symbol/timeframe in a local LMDB."""

    name = "arctic"
    _library_name = "bars"

    def __init__(self) -> None:
        self._ac: Any = None
        self._lib: Any = None

    def _library(self) -> Any:
        if self._lib is None:
            try:
                import arcticdb as adb
            except ImportError as exc:  # pragma: no cover - env dependent
                raise RuntimeError(
                    "SQX_STORE=arctic needs the arctic extra: "
                    "uv pip install -e \".[arctic]\" (this pins pandas<3)."
                ) from exc
            ARCTIC_DIR.mkdir(parents=True, exist_ok=True)
            uri = f"lmdb://{ARCTIC_DIR.as_posix()}?map_size={ARCTIC_MAP_SIZE}"
            self._ac = adb.Arctic(uri)
            self._lib = self._ac.get_library(self._library_name, create_if_missing=True)
        return self._lib

    @staticmethod
    def _symbol(symbol: str, timeframe: str) -> str:
        return f"{symbol.upper()}__{timeframe.upper()}"

    def location(self, symbol: str, timeframe: str) -> str:
        return f"{ARCTIC_DIR.as_posix()}#{self._symbol(symbol, timeframe)}"

    def exists(self, symbol: str, timeframe: str) -> bool:
        return bool(self._library().has_symbol(self._symbol(symbol, timeframe)))

    def read(self, symbol: str, timeframe: str) -> pd.DataFrame:
        name = self._symbol(symbol, timeframe)
        if not self._library().has_symbol(name):
            raise FileNotFoundError(
                f"Missing {symbol} {timeframe.upper()} bars. Resample the data first.")
        return _flat(self._library().read(name).data)

    def write(self, symbol: str, timeframe: str, frame: pd.DataFrame) -> str:
        df = _flat(frame).set_index("ts")
        self._library().write(self._symbol(symbol, timeframe), df)
        return self.location(symbol, timeframe)

    def ingest(self, symbol: str, timeframe: str, parquet_path: Path) -> str:
        """Load a validated parquet file, then drop it: the library owns the data."""
        location = self.write(symbol, timeframe, pd.read_parquet(parquet_path))
        Path(parquet_path).unlink(missing_ok=True)
        return location

    def append(self, symbol: str, timeframe: str, frame: pd.DataFrame) -> str:
        name = self._symbol(symbol, timeframe)
        lib = self._library()
        if not lib.has_symbol(name):
            return self.write(symbol, timeframe, frame)
        new = _flat(frame)
        existing = _flat(lib.read(name).data)
        # ArcticDB appends strictly ordered rows only and happily duplicates a
        # repeated timestamp, so overlap is merged explicitly instead.
        if len(new) and len(existing) and new["ts"].iloc[0] <= existing["ts"].iloc[-1]:
            self.write(symbol, timeframe, _dedupe(pd.concat([existing, new])))
        else:
            lib.append(name, new.set_index("ts"))
        return self.location(symbol, timeframe)

    def remove(self, symbol: str, timeframe: str) -> None:
        name = self._symbol(symbol, timeframe)
        lib = self._library()
        if lib.has_symbol(name):
            lib.delete(name)

    def stamp(self, symbol: str) -> str:
        name = self._symbol(symbol, "M1")
        lib = self._library()
        if not lib.has_symbol(name):
            return "0_0"
        try:
            info = lib.get_info(name)
            return f"v{info.get('version', '')}_{info.get('index', '')}"
        except Exception:  # noqa: BLE001 - stamp is only a cache tag
            return "unknown"


def _select() -> ParquetBars | ArcticBars:
    if STORE_BACKEND == "parquet":
        return ParquetBars()
    if STORE_BACKEND == "arctic":
        return ArcticBars()
    raise ValueError(
        f"Unknown SQX_STORE={STORE_BACKEND!r}; use 'parquet' or 'arctic'.")


BARS: ParquetBars | ArcticBars = _select()
