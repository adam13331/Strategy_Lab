"""DuckDB metadata store.

Writes go through one connection guarded by a lock (DuckDB is single-writer);
reads use a per-thread cursor, so a UI request does not queue behind the run
loop's inserts. Rows come back as plain dicts -- the pandas round-trip cost ~8x
more than decoding the arrow batches directly.
"""

from __future__ import annotations

import json
import shutil
import threading
import uuid
from typing import Any

import duckdb

from .settings import DB_PATH, ensure_dirs, RESULTS_DIR

def _json(value: Any, default: Any = None) -> Any:
    """Decode a JSON column that may be NULL/NaN when the DataFrame has gaps."""
    if isinstance(value, str) and value:
        try:
            return json.loads(value)
        except ValueError:
            return default if default is not None else {}
    return default if default is not None else {}



def _group_key(value: str | None) -> str | None:
    """Canonical bank group name ("Stress", "stress-testing" -> stress_testing)."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower().replace(" ", "_").replace("-", "_")
    if key in ("initial", "generation", "initial_gen"):
        return "initial_generation"
    if key in ("stress", "testing", "stress_test"):
        return "stress_testing"
    return key or None



class _Rows(list):
    """list[dict] with the two pandas attributes the queries relied on."""

    @property
    def empty(self) -> bool:
        return not self

    def to_dict(self, orient: str = "records") -> list[dict[str, Any]]:  # noqa: ARG002
        return list(self)


def _rows(cur: Any) -> _Rows:
    """Materialise a result set as dicts, without the pandas round-trip.

    The old dataframe path cost ~8x more than decoding the arrow batches
    directly (measured: 52 ms vs 6 ms for 2 000 rows).
    """
    columns = [d[0] for d in cur.description]
    return _Rows(dict(zip(columns, row)) for row in cur.fetchall())



_SCHEMA = """
CREATE TABLE IF NOT EXISTS symbols (
    symbol VARCHAR PRIMARY KEY,
    source_file VARCHAR,
    rows BIGINT,
    start_ts TIMESTAMP,
    end_ts TIMESTAMP,
    tz_assumed VARCHAR,
    sha256 VARCHAR,
    manifest_id VARCHAR,
    imported_at TIMESTAMP,
    quality_json VARCHAR
);
CREATE TABLE IF NOT EXISTS instruments (
    symbol VARCHAR PRIMARY KEY,
    contract_size DOUBLE,
    pip_size DOUBLE,
    tick_size DOUBLE,
    digits INTEGER,
    min_lot DOUBLE,
    lot_step DOUBLE,
    commission_per_lot DOUBLE,
    spread_pips DOUBLE,
    slippage_pips DOUBLE,
    swap_long_per_lot DOUBLE,
    swap_short_per_lot DOUBLE,
    swap_triple_day INTEGER,
    market_hours VARCHAR,
    quote_currency VARCHAR,
    account_currency VARCHAR,
    conversion VARCHAR,
    conversion_rate DOUBLE,
    tick_value DOUBLE,
    source VARCHAR,
    updated_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bar_cache (
    symbol VARCHAR,
    timeframe VARCHAR,
    anchor VARCHAR,
    rows BIGINT,
    start_ts TIMESTAMP,
    end_ts TIMESTAMP,
    path VARCHAR,
    built_at TIMESTAMP,
    PRIMARY KEY (symbol, timeframe, anchor)
);
CREATE TABLE IF NOT EXISTS runs (
    run_id VARCHAR PRIMARY KEY,
    name VARCHAR,
    config_json VARCHAR,
    seed BIGINT,
    status VARCHAR,
    created_at TIMESTAMP,
    started_at TIMESTAMP,
    finished_at TIMESTAMP,
    stats_json VARCHAR,
    error VARCHAR,
    config_hash VARCHAR,
    data_fingerprint VARCHAR
);
CREATE TABLE IF NOT EXISTS strategies (
    strategy_id VARCHAR PRIMARY KEY,
    run_id VARCHAR,
    spec_json VARCHAR,
    spec_hash VARCHAR,
    symbol VARCHAR,
    timeframe VARCHAR,
    direction VARCHAR,
    metrics_is_json VARCHAR,
    metrics_oos_json VARCHAR,
    robustness_json VARCHAR,
    provenance_json VARCHAR,
    score DOUBLE,
    correlation_max DOUBLE,
    nearest_id VARCHAR,
    trades INTEGER,
    created_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS attempts (
    run_id VARCHAR,
    attempt BIGINT,
    symbol VARCHAR,
    timeframe VARCHAR,
    status VARCHAR,
    reason VARCHAR,
    is_trades INTEGER,
    oos_trades INTEGER,
    is_sharpe DOUBLE,
    oos_sharpe DOUBLE,
    spec_hash VARCHAR,
    spec_json VARCHAR,
    created_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS stress_runs (
    stress_id VARCHAR PRIMARY KEY,
    name VARCHAR,
    source_run_id VARCHAR,
    config_json VARCHAR,
    status VARCHAR,
    created_at TIMESTAMP,
    started_at TIMESTAMP,
    finished_at TIMESTAMP,
    stats_json VARCHAR,
    bank_id VARCHAR,
    error VARCHAR
);
CREATE TABLE IF NOT EXISTS stress_results (
    stress_id VARCHAR,
    strategy_id VARCHAR,
    survival BOOLEAN,
    stages_json VARCHAR,
    tests_requested INTEGER,
    tests_run INTEGER,
    pass_rate DOUBLE,
    metrics_json VARCHAR,
    created_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS schema_meta (
    key VARCHAR PRIMARY KEY,
    value VARCHAR
);
CREATE TABLE IF NOT EXISTS run_events (
    event_id VARCHAR PRIMARY KEY,
    run_id VARCHAR,
    level VARCHAR,
    stage VARCHAR,
    message VARCHAR,
    created_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS revalidation_marks (
    mark_id VARCHAR PRIMARY KEY,
    symbol VARCHAR,
    bank_id VARCHAR,
    strategy_id VARCHAR,
    archive_id VARCHAR,
    reason VARCHAR,
    created_at TIMESTAMP,
    cleared_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS strategy_archives (
    archive_id VARCHAR PRIMARY KEY,
    strategy_id VARCHAR,
    name VARCHAR,
    bank_id VARCHAR,
    snapshot_json VARCHAR,
    created_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS holdout_looks (
    look_id VARCHAR PRIMARY KEY,
    run_id VARCHAR,
    bank_id VARCHAR,
    strategy_id VARCHAR,
    purpose VARCHAR,
    detail_json VARCHAR,
    created_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS banks (
    bank_id VARCHAR PRIMARY KEY,
    name VARCHAR,
    source_run_id VARCHAR,
    rob_id VARCHAR,
    config_json VARCHAR,
    bank_group VARCHAR,
    count INTEGER,
    created_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bank_strategies (
    bank_id VARCHAR,
    strategy_id VARCHAR,
    source_run_id VARCHAR,
    spec_json VARCHAR,
    symbol VARCHAR,
    timeframe VARCHAR,
    direction VARCHAR,
    metrics_is_json VARCHAR,
    metrics_oos_json VARCHAR,
    metrics_all_json VARCHAR,
    robustness_json VARCHAR,
    provenance_json VARCHAR,
    score DOUBLE,
    created_at TIMESTAMP,
    PRIMARY KEY (bank_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS mt5_runs (
    mt5_run_id VARCHAR PRIMARY KEY,
    name VARCHAR,
    bank_id VARCHAR,
    status VARCHAR,
    settings_json VARCHAR,
    stats_json VARCHAR,
    created_at TIMESTAMP,
    started_at TIMESTAMP,
    finished_at TIMESTAMP,
    error VARCHAR
);
CREATE TABLE IF NOT EXISTS mt5_results (
    mt5_run_id VARCHAR,
    strategy_id VARCHAR,
    symbol VARCHAR,
    timeframe VARCHAR,
    status VARCHAR,
    verdict VARCHAR,
    similarity DOUBLE,
    summary_json VARCHAR,
    parity_json VARCHAR,
    error VARCHAR,
    created_at TIMESTAMP,
    PRIMARY KEY (mt5_run_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS mt5_strategies (
    strategy_id VARCHAR PRIMARY KEY,
    name VARCHAR,
    symbol VARCHAR,
    timeframe VARCHAR,
    metrics_json VARCHAR,
    trades_count INTEGER,
    start_ts VARCHAR,
    end_ts VARCHAR,
    source_file VARCHAR,
    created_at TIMESTAMP
);
"""


_REVALIDATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS revalidations (
    revalidation_id VARCHAR,
    bank_id VARCHAR,
    strategy_id VARCHAR,
    symbol VARCHAR,
    timeframe VARCHAR,
    status VARCHAR,
    accepted BOOLEAN,
    reason VARCHAR,
    gate_segment VARCHAR,
    metrics_json VARCHAR,
    previous_json VARCHAR,
    delta_json VARCHAR,
    ratios_json VARCHAR,
    quick_json VARCHAR,
    created_at TIMESTAMP
);
"""


SCHEMA_VERSION = 7


class Store:
    def __init__(self, path=DB_PATH) -> None:
        ensure_dirs()
        self._lock = threading.RLock()
        self._local = threading.local()
        self.conn = duckdb.connect(str(path))
        with self._lock:
            self.conn.execute(_SCHEMA)
            self.conn.execute(_REVALIDATION_SCHEMA)
            # A previous process may have died mid-run. Those runs can never
            # resume, so surface them as interrupted instead of "running".
            self.conn.execute(
                """UPDATE runs SET status = 'interrupted', finished_at = now()
                   WHERE status IN ('queued', 'running', 'stopping')"""
            )
            self.conn.execute(
                """UPDATE stress_runs SET status = 'interrupted', finished_at = now()
                   WHERE status IN ('queued', 'running', 'stopping')"""
            )
            self.conn.execute(
                """UPDATE mt5_runs SET status = 'interrupted', finished_at = now()
                   WHERE status IN ('queued', 'running', 'stopping')"""
            )
            try:
                self.conn.execute(
                    "ALTER TABLE banks ADD COLUMN IF NOT EXISTS bank_group VARCHAR")
            except Exception:  # noqa: BLE001
                pass
            try:
                self.conn.execute(
                    "ALTER TABLE bank_strategies ADD COLUMN IF NOT EXISTS bank_group VARCHAR")
            except Exception:  # noqa: BLE001
                pass
            try:
                self.conn.execute(
                    "ALTER TABLE instruments ADD COLUMN IF NOT EXISTS market_hours VARCHAR")
            except Exception:  # noqa: BLE001
                pass
            for ddl in (
                "ALTER TABLE instruments ADD COLUMN IF NOT EXISTS swap_long_per_lot DOUBLE",
                "ALTER TABLE instruments ADD COLUMN IF NOT EXISTS swap_short_per_lot DOUBLE",
                "ALTER TABLE instruments ADD COLUMN IF NOT EXISTS swap_triple_day INTEGER",
                "ALTER TABLE strategies ADD COLUMN IF NOT EXISTS robustness_json VARCHAR",
                "ALTER TABLE strategies ADD COLUMN IF NOT EXISTS provenance_json VARCHAR",
                "ALTER TABLE symbols ADD COLUMN IF NOT EXISTS manifest_id VARCHAR",
                "ALTER TABLE bank_strategies ADD COLUMN IF NOT EXISTS robustness_json VARCHAR",
                "ALTER TABLE bank_strategies ADD COLUMN IF NOT EXISTS provenance_json VARCHAR",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS config_hash VARCHAR",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS data_fingerprint VARCHAR",
            ):
                try:
                    self.conn.execute(ddl)
                except Exception:  # noqa: BLE001
                    pass
            self.conn.execute(
                """INSERT OR REPLACE INTO schema_meta (key, value)
                   VALUES ('schema_version', ?)""",
                [str(SCHEMA_VERSION)],
            )

    def _read(self):
        """A per-thread read connection.

        DuckDB gives every connection its own MVCC snapshot, so a read does not
        have to queue behind the run loop's writes (or behind other reads) the
        way one connection behind one lock made it.
        """
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self.conn.cursor()
            self._local.conn = conn
        return conn

    # ------------------------------------------------------------------ symbols
    def upsert_symbol(self, **kw: Any) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT OR REPLACE INTO symbols
                   (symbol, source_file, rows, start_ts, end_ts, tz_assumed,
                    sha256, manifest_id, imported_at, quality_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, now(), ?)""",
                [
                    kw["symbol"], kw["source_file"], kw["rows"], kw["start_ts"],
                    kw["end_ts"], kw.get("tz_assumed", "UTC"), kw.get("sha256"),
                    kw.get("manifest_id"),
                    json.dumps(kw.get("quality", {})),
                ],
            )

    def ensure_instrument(self, symbol: str, **kw: Any) -> None:
        """Insert inferred economics only when the symbol has no record yet."""
        if self.instrument(symbol) is not None:
            return
        self.upsert_instrument(symbol, **kw)

    _INSTRUMENT_FIELDS = (
        "contract_size", "pip_size", "tick_size", "digits", "min_lot",
        "lot_step", "commission_per_lot", "spread_pips", "slippage_pips",
        "swap_long_per_lot", "swap_short_per_lot", "swap_triple_day",
        "market_hours", "quote_currency", "account_currency", "conversion",
        "conversion_rate", "tick_value", "source",
    )

    def upsert_instrument(self, symbol: str, **kw: Any) -> None:
        fields = [f for f in self._INSTRUMENT_FIELDS if kw.get(f) is not None]
        cols = ", ".join(["symbol", *fields])
        marks = ", ".join(["?"] * (len(fields) + 1))
        values = []
        for f in fields:
            val = kw[f]
            if f == "market_hours" and not isinstance(val, str):
                val = json.dumps(val)
            values.append(val)
        with self._lock:
            self.conn.execute(
                f"INSERT OR REPLACE INTO instruments ({cols}, updated_at) "
                f"VALUES ({marks}, now())",
                [str(symbol).upper(), *values],
            )

    @staticmethod
    def _decode_instrument(rec: dict[str, Any]) -> dict[str, Any]:
        raw = rec.get("market_hours")
        if isinstance(raw, str) and raw.strip():
            try:
                rec["market_hours"] = json.loads(raw)
            except ValueError:
                rec["market_hours"] = None
        else:
            rec["market_hours"] = None
        rec["updated_at"] = str(rec.get("updated_at"))
        return rec

    def instrument(self, symbol: str) -> dict[str, Any] | None:
        rows = _rows(self._read().execute(
            "SELECT * FROM instruments WHERE symbol = ?", [str(symbol).upper()]
        )).to_dict("records")
        if not rows:
            return None
        return self._decode_instrument(rows[0])

    def instruments(self) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            "SELECT * FROM instruments ORDER BY symbol"))
        return [self._decode_instrument(rec) for rec in rows.to_dict("records")]

    def symbols(self) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            "SELECT symbol, source_file, rows, start_ts, end_ts, tz_assumed,"
            " sha256, manifest_id, imported_at, quality_json"
            " FROM symbols ORDER BY symbol"
        ))
        out = []
        for r in rows.to_dict("records"):
            r["start_ts"] = str(r["start_ts"])
            r["end_ts"] = str(r["end_ts"])
            r["imported_at"] = str(r["imported_at"])
            r["quality"] = _json(r.pop("quality_json"))
            out.append(r)
        return out

    def symbol(self, symbol: str) -> dict[str, Any] | None:
        for s in self.symbols():
            if s["symbol"] == symbol:
                return s
        return None

    # --------------------------------------------------------------- bar cache
    def set_bar_cache(self, symbol: str, timeframe: str, anchor: str, rows: int,
                      start_ts, end_ts, path: str) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT OR REPLACE INTO bar_cache
                   (symbol, timeframe, anchor, rows, start_ts, end_ts, path, built_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, now())""",
                [symbol, timeframe, anchor, rows, start_ts, end_ts, path],
            )

    def bar_caches(self, symbol: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM bar_cache"
        args: list[Any] = []
        if symbol:
            q += " WHERE symbol = ?"
            args.append(symbol)
        rows = _rows(self._read().execute(q + " ORDER BY symbol, timeframe", args))
        return rows.to_dict("records")

    # --------------------------------------------------------------------- runs
    def create_run(self, run_id: str, name: str, config: dict[str, Any],
                   seed: int, config_hash: str = "",
                   data_fingerprint: str = "") -> None:
        with self._lock:
            self.conn.execute(
                """INSERT INTO runs (run_id, name, config_json, seed, status,
                   created_at, config_hash, data_fingerprint)
                   VALUES (?, ?, ?, ?, 'queued', now(), ?, ?)""",
                [run_id, name, json.dumps(config), seed, config_hash,
                 data_fingerprint],
            )

    def update_run(self, run_id: str, **kw: Any) -> None:
        sets, args = [], []
        for key in ("status", "started_at", "finished_at", "stats_json",
                    "error", "config_hash", "data_fingerprint"):
            if key in kw:
                sets.append(f"{key} = ?")
                args.append(kw[key])
        if not sets:
            return
        args.append(run_id)
        with self._lock:
            self.conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE run_id = ?", args)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        rows = _rows(self._read().execute("SELECT * FROM runs WHERE run_id = ?", [run_id]))
        if rows.empty:
            return None
        r = rows.to_dict("records")[0]
        r["config"] = _json(r.pop("config_json"))
        r["stats"] = _json(r.pop("stats_json"))
        for k in ("created_at", "started_at", "finished_at"):
            if r.get(k) is not None:
                r[k] = str(r[k])
        return r

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            "SELECT run_id, name, seed, status, created_at, started_at,"
            " finished_at, stats_json, error FROM runs ORDER BY created_at DESC LIMIT ?",
            [limit],
        ))
        out = []
        for r in rows.to_dict("records"):
            r["stats"] = _json(r.pop("stats_json"))
            for k in ("created_at", "started_at", "finished_at"):
                if r.get(k) is not None:
                    r[k] = str(r[k])
            out.append(r)
        return out

    def schema_version(self) -> int:
        row = self._read().execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
        try:
            return int(row[0]) if row else 0
        except (TypeError, ValueError):
            return 0

    def add_run_event(self, run_id: str, level: str, stage: str,
                      message: str) -> None:
        event_id = "evt_" + uuid.uuid4().hex[:12]
        with self._lock:
            self.conn.execute(
                """INSERT INTO run_events
                   (event_id, run_id, level, stage, message, created_at)
                   VALUES (?, ?, ?, ?, ?, now())""",
                [event_id, run_id, level, stage, message[:2000]],
            )

    def list_run_events(self, run_id: str, limit: int = 200
                        ) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            """SELECT event_id, run_id, level, stage, message, created_at
               FROM run_events WHERE run_id = ?
               ORDER BY created_at DESC LIMIT ?""", [run_id, int(limit)]))
        out = []
        for r in rows.to_dict("records"):
            if r.get("created_at") is not None:
                r["created_at"] = str(r["created_at"])
            out.append(r)
        return out

    def mark_revalidation_needed(self, symbol: str, reason: str) -> dict[str, int]:
        """Flag saved bank rows and archives that use ``symbol`` as stale."""
        symbol = str(symbol or "").upper()
        if not symbol:
            return {"banks": 0, "strategies": 0, "archives": 0}
        now_rows = self._read().execute(
            """SELECT DISTINCT bank_id, strategy_id FROM bank_strategies
               WHERE upper(symbol) = ?""", [symbol]).fetchall()
        archives = []
        for aid, sid, raw in self._read().execute(
                "SELECT archive_id, strategy_id, snapshot_json FROM strategy_archives"
        ).fetchall():
            try:
                snap = json.loads(raw or "{}")
            except (TypeError, ValueError):
                snap = {}
            gen = snap.get("generation") or {}
            syms = {str(gen.get("symbol") or "").upper()}
            if symbol in syms:
                archives.append((aid, sid))
        active = set(self._read().execute(
            """SELECT bank_id, strategy_id, archive_id FROM revalidation_marks
               WHERE cleared_at IS NULL""").fetchall())
        banks_hit: set[str] = set()
        inserted = 0
        with self._lock:
            for bid, sid in now_rows:
                banks_hit.add(str(bid))
                if (bid, sid, None) in active:
                    continue
                self.conn.execute(
                    """INSERT INTO revalidation_marks
                       (mark_id, symbol, bank_id, strategy_id, archive_id,
                        reason, created_at) VALUES (?, ?, ?, ?, NULL, ?, now())""",
                    ["rm_" + uuid.uuid4().hex[:12], symbol, bid, sid, reason],
                )
                inserted += 1
            for aid, sid in archives:
                if (None, sid, aid) in active:
                    continue
                self.conn.execute(
                    """INSERT INTO revalidation_marks
                       (mark_id, symbol, bank_id, strategy_id, archive_id,
                        reason, created_at) VALUES (?, ?, NULL, ?, ?, ?, now())""",
                    ["rm_" + uuid.uuid4().hex[:12], symbol, sid, aid, reason],
                )
        return {"banks": len(banks_hit), "strategies": inserted,
                "archives": len(archives)}

    def list_revalidation_marks(self, active_only: bool = True,
                                bank_id: str | None = None,
                                strategy_id: str | None = None,
                                archive_id: str | None = None
                                ) -> list[dict[str, Any]]:
        where = []
        args: list[Any] = []
        if active_only:
            where.append("cleared_at IS NULL")
        if bank_id is not None:
            where.append("bank_id = ?")
            args.append(bank_id)
        if strategy_id is not None:
            where.append("strategy_id = ?")
            args.append(strategy_id)
        if archive_id is not None:
            where.append("archive_id = ?")
            args.append(archive_id)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        rows = _rows(self._read().execute(
            f"SELECT * FROM revalidation_marks {clause} ORDER BY created_at DESC",
            args))
        out = []
        for r in rows.to_dict("records"):
            for k in ("created_at", "cleared_at"):
                if r.get(k) is not None:
                    r[k] = str(r[k])
            out.append(r)
        return out

    def clear_revalidation_marks(self, bank_id: str | None = None,
                                 strategy_id: str | None = None,
                                 archive_id: str | None = None) -> int:
        where = ["cleared_at IS NULL"]
        args: list[Any] = []
        if bank_id is not None:
            where.append("bank_id = ?")
            args.append(bank_id)
        if strategy_id is not None:
            where.append("strategy_id = ?")
            args.append(strategy_id)
        if archive_id is not None:
            where.append("archive_id = ?")
            args.append(archive_id)
        with self._lock:
            n = len(self.conn.execute(
                f"SELECT 1 FROM revalidation_marks WHERE {' AND '.join(where)}",
                args).fetchall())
            self.conn.execute(
                f"UPDATE revalidation_marks SET cleared_at = now() "
                f"WHERE {' AND '.join(where)}", args)
        return n

    # ------------------------------------------------------------------ results
    def attempt_hashes(self, run_id: str) -> list[str]:
        """Spec hashes this run already evaluated, so a resume can skip them."""
        rows = self._read().execute(
            """SELECT DISTINCT spec_hash FROM attempts
               WHERE run_id = ? AND spec_hash IS NOT NULL""", [run_id]).fetchall()
        return [r[0] for r in rows]

    def strategy_hashes(self, run_id: str) -> list[str]:
        rows = self._read().execute(
            """SELECT spec_hash FROM strategies
               WHERE run_id = ? AND spec_hash IS NOT NULL""", [run_id]).fetchall()
        return [r[0] for r in rows]

    def attempt_reasons(self, run_id: str) -> list[str]:
        """Rejection reasons of a run stored before the reason counts existed."""
        rows = self._read().execute(
            """SELECT reason FROM attempts
               WHERE run_id = ? AND status = 'rejected'
                 AND reason IS NOT NULL AND reason <> ''""",
            [run_id]).fetchall()
        return [str(r[0]) for r in rows]

    def insert_attempts(self, rows: list[tuple]) -> None:
        if not rows:
            return
        with self._lock:
            self.conn.executemany(
                """INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, now())""",
                rows,
            )

    def insert_strategy(self, row: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT OR REPLACE INTO strategies
                   (strategy_id, run_id, spec_json, spec_hash, symbol, timeframe,
                    direction, metrics_is_json, metrics_oos_json,
                    robustness_json, provenance_json, score, correlation_max,
                    nearest_id, trades, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, now())""",
                [
                    row["strategy_id"], row["run_id"], json.dumps(row["spec"]),
                    row["spec_hash"], row["symbol"], row["timeframe"],
                    row["direction"], json.dumps(row["metrics_is"]),
                    json.dumps(row["metrics_oos"]),
                    json.dumps(row.get("robustness") or {}),
                    json.dumps(row.get("provenance") or {}), row["score"],
                    row.get("correlation_max"), row.get("nearest_id"),
                    row["trades"],
                ],
            )

    # ---------------------------------------------------------- revalidation
    def insert_revalidation(self, row: dict[str, Any]) -> str:
        rid = row.get("revalidation_id") or ("rev_" + uuid.uuid4().hex[:10])
        with self._lock:
            self.conn.execute(
                """INSERT INTO revalidations
                   (revalidation_id, bank_id, strategy_id, symbol, timeframe,
                    status, accepted, reason, gate_segment, metrics_json,
                    previous_json, delta_json, ratios_json, quick_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, now())""",
                [rid, row.get("bank_id"), row.get("strategy_id"),
                 row.get("symbol"), row.get("timeframe"), row.get("status"),
                 bool(row.get("accepted")), row.get("reason"),
                 row.get("gate_segment"),
                 json.dumps(row.get("metrics") or {}),
                 json.dumps(row.get("previous") or {}),
                 json.dumps(row.get("delta") or {}),
                 json.dumps(row.get("ratios") or {}),
                 json.dumps(row.get("quick") or {})],
            )
        return rid

    def list_revalidations(self, bank_id: str | None = None,
                           limit: int = 200) -> list[dict[str, Any]]:
        where, args = "", []
        if bank_id:
            where, args = "WHERE bank_id = ?", [bank_id]
        rows = _rows(self._read().execute(
            f"""SELECT * FROM revalidations {where}
                ORDER BY created_at DESC LIMIT ?""", args + [limit]))
        out: list[dict[str, Any]] = []
        for r in rows.to_dict("records"):
            for key in ("metrics", "previous", "delta", "ratios", "quick"):
                r[key] = _json(r.pop(f"{key}_json", None))
            r["created_at"] = str(r.get("created_at"))
            out.append(r)
        return out

    # ---------------------------------------------------------------- holdout
    def record_holdout_look(self, *, purpose: str, run_id: str = "",
                            bank_id: str = "", strategy_id: str = "",
                            detail: dict[str, Any] | None = None) -> str:
        """Write one OOS (holdout) look to the audit ledger."""
        look_id = "look_" + uuid.uuid4().hex[:12]
        with self._lock:
            self.conn.execute(
                """INSERT INTO holdout_looks
                   (look_id, run_id, bank_id, strategy_id, purpose,
                    detail_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, now())""",
                [look_id, run_id or None, bank_id or None,
                 strategy_id or None, purpose, json.dumps(detail or {})],
            )
        return look_id

    def count_holdout_looks(self, *, purpose: str | None = None,
                            strategy_id: str | None = None,
                            run_id: str | None = None,
                            bank_id: str | None = None) -> int:
        clauses: list[str] = []
        args: list[Any] = []
        for column, value in (("purpose", purpose),
                              ("strategy_id", strategy_id),
                              ("run_id", run_id), ("bank_id", bank_id)):
            if value:
                clauses.append(f"{column} = ?")
                args.append(value)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        row = self._read().execute(
            f"SELECT count(*) FROM holdout_looks {where}", args).fetchone()
        return int(row[0] or 0) if row else 0

    def list_holdout_looks(self, *, purpose: str | None = None,
                           strategy_id: str | None = None,
                           run_id: str | None = None,
                           limit: int = 200) -> list[dict[str, Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        for column, value in (("purpose", purpose),
                              ("strategy_id", strategy_id),
                              ("run_id", run_id)):
            if value:
                clauses.append(f"{column} = ?")
                args.append(value)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = _rows(self._read().execute(
            f"""SELECT * FROM holdout_looks {where}
                ORDER BY created_at DESC LIMIT ?""",
            args + [max(1, int(limit))]))
        out: list[dict[str, Any]] = []
        for r in rows.to_dict("records"):
            r["detail"] = _json(r.pop("detail_json", None)) or {}
            r["created_at"] = str(r.get("created_at"))
            out.append(r)
        return out

    def holdout_counts(self) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            """SELECT purpose, count(*) AS looks FROM holdout_looks
               GROUP BY purpose ORDER BY looks DESC"""))
        return [dict(r) for r in rows.to_dict("records")]

    def list_strategies(self, run_id: str | None = None, limit: int = 500,
                        offset: int = 0) -> list[dict[str, Any]]:
        where, args = "", []
        if run_id:
            where = "WHERE run_id = ?"
            args.append(run_id)
        rows = _rows(self._read().execute(
            f"""SELECT strategy_id, run_id, spec_hash, symbol, timeframe,
                direction, metrics_is_json, metrics_oos_json, robustness_json,
                provenance_json, score, correlation_max, nearest_id, trades,
                created_at
                FROM strategies {where}
                ORDER BY score DESC NULLS LAST
                LIMIT ? OFFSET ?""",
            args + [limit, offset],
        ))
        out = []
        for r in rows.to_dict("records"):
            r["metrics_is"] = _json(r.pop("metrics_is_json"))
            r["metrics_oos"] = _json(r.pop("metrics_oos_json"))
            r["robustness"] = _json(r.pop("robustness_json", None)) or {}
            r["provenance"] = _json(r.pop("provenance_json", None)) or {}
            r["created_at"] = str(r["created_at"])
            out.append(r)
        return out

    def strategy_specs_for_runs(self, run_ids: list[str]) -> list[dict[str, Any]]:
        """Stored specs for all accepted strategies of the given runs."""
        ids = [str(r) for r in run_ids if r]
        if not ids:
            return []
        marks = ", ".join("?" for _ in ids)
        rows = _rows(self._read().execute(
            f"SELECT run_id, spec_json FROM strategies WHERE run_id IN ({marks})",
            ids,
        ))
        out = []
        for r in rows.to_dict("records"):
            out.append({"run_id": r["run_id"],
                        "spec": _json(r.get("spec_json")) or {}})
        return out

    def count_strategies(self, run_id: str | None = None) -> int:
        where, args = "", []
        if run_id:
            where, args = "WHERE run_id = ?", [run_id]
        return int(self._read().execute(
            f"SELECT count(*) FROM strategies {where}", args
        ).fetchone()[0])

    # -------------------------------------------------------- stress pipeline
    def create_stress(self, stress_id: str, name: str, source_run_id: str,
                      config: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT INTO stress_runs
                   (stress_id, name, source_run_id, config_json, status, created_at)
                   VALUES (?, ?, ?, ?, 'queued', now())""",
                [stress_id, name, source_run_id, json.dumps(config)],
            )

    def update_stress(self, stress_id: str, **kw: Any) -> None:
        sets, args = [], []
        for key in ("status", "started_at", "finished_at", "stats_json",
                    "bank_id", "error"):
            if key in kw:
                sets.append(f"{key} = ?")
                args.append(kw[key])
        if not sets:
            return
        args.append(stress_id)
        with self._lock:
            self.conn.execute(
                f"UPDATE stress_runs SET {', '.join(sets)} WHERE stress_id = ?",
                args)

    @staticmethod
    def _stress_row(r: dict[str, Any]) -> dict[str, Any]:
        r["config"] = _json(r.pop("config_json", None))
        r["stats"] = _json(r.pop("stats_json", None))
        for k in ("created_at", "started_at", "finished_at"):
            if r.get(k) is not None:
                r[k] = str(r[k])
        return r

    def get_stress(self, stress_id: str) -> dict[str, Any] | None:
        rows = _rows(self._read().execute(
            "SELECT * FROM stress_runs WHERE stress_id = ?",
            [stress_id]))
        if rows.empty:
            return None
        return self._stress_row(rows.to_dict("records")[0])

    def list_stress(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            """SELECT stress_id, name, source_run_id, status, created_at,
               started_at, finished_at, stats_json, bank_id, error
               FROM stress_runs ORDER BY created_at DESC LIMIT ?""",
            [limit]))
        return [self._stress_row(r) for r in rows.to_dict("records")]

    def insert_stress_result(self, row: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT INTO stress_results
                   (stress_id, strategy_id, survival, stages_json,
                    tests_requested, tests_run, pass_rate, metrics_json,
                    created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, now())""",
                [row["stress_id"], row["strategy_id"], row["survival"],
                 json.dumps(row.get("stages", {})),
                 row.get("tests_requested", 0), row.get("tests_run", 0),
                 row.get("pass_rate", 0.0),
                 json.dumps(row.get("metrics", {}))],
            )

    def list_stress_results(self, stress_id: str) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            """SELECT * FROM stress_results WHERE stress_id = ?
               ORDER BY survival DESC, pass_rate DESC""",
            [stress_id]))
        out = []
        for r in rows.to_dict("records"):
            r["stages"] = _json(r.pop("stages_json"))
            r["metrics"] = _json(r.pop("metrics_json"))
            r["created_at"] = str(r["created_at"])
            out.append(r)
        return out

    def list_stress_results_for_strategy(
            self, strategy_id: str) -> list[dict[str, Any]]:
        """Every stress verdict for one strategy, newest run first."""
        rows = _rows(self._read().execute(
            """SELECT r.*, s.name AS stress_name, s.status AS stress_status,
                      s.source_run_id AS stress_source_run_id,
                      s.created_at AS stress_created_at
               FROM stress_results r
               LEFT JOIN stress_runs s ON r.stress_id = s.stress_id
               WHERE r.strategy_id = ?
               ORDER BY r.created_at DESC""", [strategy_id]))
        out = []
        for r in rows.to_dict("records"):
            r["stages"] = _json(r.pop("stages_json"))
            r["metrics"] = _json(r.pop("metrics_json"))
            for key in ("created_at", "stress_created_at"):
                if r.get(key) is not None:
                    r[key] = str(r[key])
            out.append(r)
        return out

    def insert_archive(self, row: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT INTO strategy_archives
                   (archive_id, strategy_id, name, bank_id, snapshot_json,
                    created_at)
                   VALUES (?, ?, ?, ?, ?, now())""",
                [row["archive_id"], row["strategy_id"], row.get("name"),
                 row.get("bank_id"),
                 json.dumps(row.get("snapshot") or {}, default=str)],
            )

    def list_archives(self, strategy_id: str | None = None,
                      limit: int = 100) -> list[dict[str, Any]]:
        where, args = "", []
        if strategy_id:
            where, args = "WHERE strategy_id = ?", [strategy_id]
        rows = _rows(self._read().execute(
            f"""SELECT archive_id, strategy_id, name, bank_id, created_at
                FROM strategy_archives {where}
                ORDER BY created_at DESC LIMIT ?""", args + [limit]))
        marks = self.list_revalidation_marks(active_only=True)
        mark_by_archive: dict[str, list[dict[str, Any]]] = {}
        for m in marks:
            aid = m.get("archive_id")
            if aid:
                mark_by_archive.setdefault(aid, []).append(m)
        out = []
        for r in rows.to_dict("records"):
            r["created_at"] = str(r.get("created_at"))
            arch_marks = mark_by_archive.get(r["archive_id"], [])
            r["needs_revalidation"] = bool(arch_marks)
            r["stale_symbols"] = sorted({str(m.get("symbol") or "") for m in arch_marks})
            out.append(r)
        return out

    def get_archive(self, archive_id: str) -> dict[str, Any] | None:
        rows = _rows(self._read().execute(
            "SELECT * FROM strategy_archives WHERE archive_id = ?",
            [archive_id]))
        if rows.empty:
            return None
        r = rows.to_dict("records")[0]
        r["snapshot"] = _json(r.pop("snapshot_json", None)) or {}
        r["created_at"] = str(r.get("created_at"))
        marks = self.list_revalidation_marks(active_only=True, archive_id=archive_id)
        r["needs_revalidation"] = bool(marks)
        r["stale_symbols"] = sorted({str(m.get("symbol") or "") for m in marks})
        return r

    # ------------------------------------------------------------------ banks
    def create_bank(self, bank_id: str, name: str, source_run_id: str,
                    rob_id: str | None = None, config: dict[str, Any] | None = None,
                    group: str | None = None) -> None:
        if config is None:
            config = {}
        g = _group_key(group)
        if not g:
            g = "stress_testing" if rob_id else "initial_generation"
        with self._lock:
            self.conn.execute(
                """INSERT OR REPLACE INTO banks
                   (bank_id, name, source_run_id, rob_id, config_json,
                    bank_group, count, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 0, now())""",
                [bank_id, name, source_run_id, rob_id, json.dumps(config), g],
            )

    def add_bank_strategy(self, bank_id: str, row: dict[str, Any]) -> None:
        g = _group_key(row.get("group") or row.get("bank_group"))
        if not g:
            try:
                with self._lock:
                    rows = _rows(self.conn.execute(
                        "SELECT bank_group FROM banks WHERE bank_id = ?",
                        [bank_id]))
                if not rows.empty:
                    g = rows.to_dict("records")[0].get("bank_group")
            except Exception:  # noqa: BLE001
                g = None
        if not g:
            g = "stress_testing"
        with self._lock:
            self.conn.execute(
                """INSERT OR REPLACE INTO bank_strategies
                   (bank_id, strategy_id, source_run_id, spec_json, symbol,
                    timeframe, direction, metrics_is_json, metrics_oos_json,
                    metrics_all_json, robustness_json, provenance_json, score,
                    bank_group, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, now())""",
                [bank_id, row["strategy_id"], row["source_run_id"],
                 json.dumps(row["spec"]), row["symbol"], row["timeframe"],
                 row["direction"], json.dumps(row.get("metrics_is", {})),
                 json.dumps(row.get("metrics_oos", {})),
                 json.dumps(row.get("metrics_all", {})),
                 json.dumps(row.get("robustness") or {}),
                 json.dumps(row.get("provenance") or {}),
                 row.get("score", 0.0), g],
            )
            self.conn.execute(
                "UPDATE banks SET count = (SELECT count(*) FROM bank_strategies"
                " WHERE bank_id = ?) WHERE bank_id = ?", [bank_id, bank_id])

    def ensure_hall_of_fame(self, name: str = "Hall of fame") -> str:
        banks = self.list_banks(group="hall_of_fame")
        if banks:
            return banks[0]["bank_id"]
        bank_id = "bank_hof"
        self.create_bank(bank_id, name, None, None, {}, group="hall_of_fame")
        return bank_id

    def delete_bank(self, bank_id: str) -> bool:
        with self._lock:
            self.conn.execute(
                "DELETE FROM bank_strategies WHERE bank_id = ?", [bank_id])
            self.conn.execute("DELETE FROM banks WHERE bank_id = ?", [bank_id])
        return True

    def delete_banks(self, group: str | None = None,
                     source_run_id: str | None = None) -> int:
        g = group
        if isinstance(g, str):
            g = _group_key(g)
        with self._lock:
            where = "1=1"
            args: list[Any] = []
            if g:
                where += " AND bank_group = ?"
                args.append(g)
            if source_run_id:
                where += " AND source_run_id = ?"
                args.append(source_run_id)
            ids = [r[0] for r in self.conn.execute(
                f"SELECT bank_id FROM banks WHERE {where}", args).fetchall()]
            for bid in ids:
                self.conn.execute(
                    "DELETE FROM bank_strategies WHERE bank_id = ?", [bid])
                try:
                    shutil.rmtree(RESULTS_DIR / "banks" / bid, ignore_errors=True)
                except Exception:  # noqa: BLE001
                    pass
            self.conn.execute(f"DELETE FROM banks WHERE {where}", args)
        return len(ids)

    def clear_banks(self, group: str | None = None,
                    source_run_id: str | None = None) -> int:
        return self.delete_banks(group=group, source_run_id=source_run_id)

    def list_banks(self, group: str | None = None,
                   limit: int | None = None, offset: int = 0,
                   ) -> list[dict[str, Any]]:
        g = _group_key(group)
        where = ""
        args: list[Any] = []
        if g:
            where = "WHERE bank_group = ?"
            args.append(g)
        sql = (f"""SELECT bank_id, name, source_run_id, rob_id, bank_group,
                   count, created_at FROM banks {where}
                   ORDER BY created_at DESC""")
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            args = args + [int(limit), int(offset)]
        rows = _rows(self._read().execute(sql, args))
        marks = self.list_revalidation_marks(active_only=True)
        mark_count: dict[str, int] = {}
        mark_symbols: dict[str, set[str]] = {}
        for m in marks:
            bid = m.get("bank_id")
            if not bid:
                continue
            mark_count[bid] = mark_count.get(bid, 0) + 1
            mark_symbols.setdefault(bid, set()).add(str(m.get("symbol") or ""))
        out = []
        for r in rows.to_dict("records"):
            r["created_at"] = str(r["created_at"])
            r["group"] = r.get("bank_group")
            r["needs_revalidation"] = mark_count.get(r["bank_id"], 0)
            r["stale_symbols"] = sorted(mark_symbols.get(r["bank_id"], set()))
            out.append(r)
        return out

    def get_bank(self, bank_id: str) -> dict[str, Any] | None:
        rows = _rows(self._read().execute(
            "SELECT * FROM banks WHERE bank_id = ?", [bank_id]))
        if rows.empty:
            return None
        r = rows.to_dict("records")[0]
        r["config"] = _json(r.pop("config_json", None))
        r["created_at"] = str(r["created_at"])
        r["group"] = r.get("bank_group")
        marks = self.list_revalidation_marks(active_only=True, bank_id=bank_id)
        r["needs_revalidation"] = len(marks)
        r["stale_symbols"] = sorted({str(m.get("symbol") or "") for m in marks})
        return r

    def list_bank_strategies(self, bank_id: str, limit: int = 500,
                             offset: int = 0) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            """SELECT bank_id, strategy_id, source_run_id, symbol, timeframe,
               direction, metrics_is_json, metrics_oos_json, metrics_all_json,
               robustness_json, provenance_json, score, bank_group, created_at
               FROM bank_strategies
               WHERE bank_id = ? ORDER BY score DESC NULLS LAST
               LIMIT ? OFFSET ?""", [bank_id, limit, offset]))
        out = []
        for r in rows.to_dict("records"):
            r["metrics_is"] = _json(r.pop("metrics_is_json"))
            r["metrics_oos"] = _json(r.pop("metrics_oos_json"))
            r["metrics_all"] = _json(r.pop("metrics_all_json"))
            r["robustness"] = _json(r.pop("robustness_json", None)) or {}
            r["provenance"] = _json(r.pop("provenance_json", None)) or {}
            grp = r.get("bank_group")
            r["group"] = grp
            r["created_at"] = str(r["created_at"])
            out.append(r)
        return out

    def get_bank_strategy(self, bank_id: str,
                          strategy_id: str) -> dict[str, Any] | None:
        rows = _rows(self._read().execute(
            "SELECT * FROM bank_strategies WHERE bank_id = ? AND strategy_id = ?",
            [bank_id, strategy_id]))
        if rows.empty:
            return None
        r = rows.to_dict("records")[0]
        r["spec"] = _json(r.pop("spec_json"))
        r["metrics_is"] = _json(r.pop("metrics_is_json"))
        r["metrics_oos"] = _json(r.pop("metrics_oos_json"))
        r["metrics_all"] = _json(r.pop("metrics_all_json"))
        r["robustness"] = _json(r.pop("robustness_json", None)) or {}
        r["provenance"] = _json(r.pop("provenance_json", None)) or {}
        grp = r.get("bank_group")
        r["group"] = grp
        r["created_at"] = str(r["created_at"])
        return r

    # --------------------------------------------------------- mt5 backtests
    def insert_mt5_strategy(self, strategy_id: str, name: str,
                            metrics: dict[str, Any],
                            source_file: str) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT OR REPLACE INTO mt5_strategies
                   (strategy_id, name, symbol, timeframe, metrics_json,
                    trades_count, start_ts, end_ts, source_file, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, now())""",
                [strategy_id, name, metrics.get("symbol"),
                 metrics.get("timeframe"), json.dumps(metrics),
                 int(metrics.get("trades") or 0), metrics.get("start"),
                 metrics.get("end"), source_file],
            )

    def list_mt5_strategies(self) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            """SELECT * FROM mt5_strategies
               ORDER BY created_at DESC"""))
        out = []
        for r in rows.to_dict("records"):
            r["metrics"] = _json(r.pop("metrics_json"))
            r["created_at"] = str(r["created_at"])
            out.append(r)
        return out

    def get_mt5_strategy(self, strategy_id: str) -> dict[str, Any] | None:
        rows = _rows(self._read().execute(
            "SELECT * FROM mt5_strategies WHERE strategy_id = ?",
            [strategy_id]))
        if rows.empty:
            return None
        r = rows.to_dict("records")[0]
        r["metrics"] = _json(r.pop("metrics_json"))
        r["created_at"] = str(r["created_at"])
        return r

    def delete_mt5_strategy(self, strategy_id: str) -> bool:
        with self._lock:
            self.conn.execute(
                "DELETE FROM mt5_strategies WHERE strategy_id = ?",
                [strategy_id])
        return True

    # -------------------------------------------------- mt5 tester backtests
    def insert_mt5_run(self, row: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT OR REPLACE INTO mt5_runs
                   (mt5_run_id, name, bank_id, status, settings_json, stats_json,
                    created_at, started_at, finished_at, error)
                   VALUES (?, ?, ?, ?, ?, ?, now(), ?, ?, ?)""",
                [row["mt5_run_id"], row.get("name"), row.get("bank_id"),
                 row.get("status", "queued"),
                 json.dumps(row.get("settings") or {}),
                 json.dumps(row.get("stats") or {}),
                 row.get("started_at"), row.get("finished_at"),
                 row.get("error")],
            )

    def update_mt5_run(self, mt5_run_id: str, **kw: Any) -> None:
        fields: list[str] = []
        args: list[Any] = []
        for key, value in kw.items():
            if key in ("settings", "stats"):
                fields.append(f"{key}_json = ?")
                args.append(json.dumps(value or {}))
            elif key in ("name", "bank_id", "status", "error"):
                fields.append(f"{key} = ?")
                args.append(value)
            elif key in ("started_at", "finished_at"):
                fields.append(f"{key} = ?")
                args.append(value)
        if not fields:
            return
        with self._lock:
            self.conn.execute(
                f"UPDATE mt5_runs SET {', '.join(fields)} WHERE mt5_run_id = ?",
                [*args, mt5_run_id],
            )

    def get_mt5_run(self, mt5_run_id: str) -> dict[str, Any] | None:
        rows = _rows(self._read().execute(
            "SELECT * FROM mt5_runs WHERE mt5_run_id = ?", [mt5_run_id]))
        if rows.empty:
            return None
        r = rows.to_dict("records")[0]
        r["settings"] = _json(r.pop("settings_json"))
        r["stats"] = _json(r.pop("stats_json"))
        r["created_at"] = str(r["created_at"])
        return r

    def list_mt5_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            """SELECT mt5_run_id, name, bank_id, status, settings_json,
                      stats_json, created_at, started_at, finished_at, error
               FROM mt5_runs ORDER BY created_at DESC LIMIT ?""",
            [max(1, int(limit))]))
        out = []
        for r in rows.to_dict("records"):
            r["settings"] = _json(r.pop("settings_json"))
            r["stats"] = _json(r.pop("stats_json"))
            r["created_at"] = str(r["created_at"])
            out.append(r)
        return out

    def upsert_mt5_result(self, row: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT OR REPLACE INTO mt5_results
                   (mt5_run_id, strategy_id, symbol, timeframe, status, verdict,
                    similarity, summary_json, parity_json, error, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, now())""",
                [row["mt5_run_id"], row["strategy_id"], row.get("symbol"),
                 row.get("timeframe"), row.get("status", "queued"),
                 row.get("verdict"), row.get("similarity"),
                 json.dumps(row.get("summary") or {}),
                 json.dumps(row.get("parity") or {}), row.get("error")],
            )

    def list_mt5_results(self, mt5_run_id: str) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            """SELECT mt5_run_id, strategy_id, symbol, timeframe, status,
                      verdict, similarity, summary_json, error, created_at
               FROM mt5_results WHERE mt5_run_id = ?
               ORDER BY similarity DESC NULLS LAST, strategy_id""",
            [mt5_run_id]))
        out = []
        for r in rows.to_dict("records"):
            r["summary"] = _json(r.pop("summary_json"))
            r["created_at"] = str(r["created_at"])
            out.append(r)
        return out

    def get_mt5_result(self, mt5_run_id: str,
                       strategy_id: str) -> dict[str, Any] | None:
        rows = _rows(self._read().execute(
            """SELECT * FROM mt5_results
               WHERE mt5_run_id = ? AND strategy_id = ?""",
            [mt5_run_id, strategy_id]))
        if rows.empty:
            return None
        r = rows.to_dict("records")[0]
        r["summary"] = _json(r.pop("summary_json"))
        r["parity"] = _json(r.pop("parity_json"))
        r["created_at"] = str(r["created_at"])
        return r

    def list_mt5_results_for_strategy(
            self, strategy_id: str) -> list[dict[str, Any]]:
        """Every MT5 parity result for one strategy, newest first."""
        rows = _rows(self._read().execute(
            """SELECT r.*, m.name AS mt5_run_name, m.status AS mt5_run_status,
                      m.created_at AS mt5_run_created_at
               FROM mt5_results r
               LEFT JOIN mt5_runs m ON r.mt5_run_id = m.mt5_run_id
               WHERE r.strategy_id = ?
               ORDER BY r.created_at DESC""", [strategy_id]))
        out = []
        for r in rows.to_dict("records"):
            r["summary"] = _json(r.pop("summary_json", None)) or {}
            r["parity"] = _json(r.pop("parity_json", None)) or {}
            for key in ("created_at", "mt5_run_created_at"):
                if r.get(key) is not None:
                    r[key] = str(r[key])
            out.append(r)
        return out

    def strategy_id_exists(self, strategy_id: str) -> bool:
        """True when the id is used by a run strategy or any bank copy."""
        rows = self._read().execute(
            "SELECT 1 FROM strategies WHERE strategy_id = ? UNION ALL "
            "SELECT 1 FROM bank_strategies WHERE strategy_id = ? LIMIT 1",
            [strategy_id, strategy_id]).fetchall()
        return bool(rows)

    def search_strategies(self, query: str = "", limit: int = 60
                          ) -> list[dict[str, Any]]:
        """Find strategies by name (id), symbol or run/bank name."""
        q = (query or "").strip().lower()
        like = f"%{q}%"
        lim = max(1, min(200, int(limit or 60)))
        out: list[dict[str, Any]] = []
        seen: set[str] = set()

        def add(row: dict[str, Any], source: str, bank_id: str | None,
                bank_name: str | None, run_id: Any) -> None:
            sid = str(row.get("strategy_id") or "")
            if not sid or sid in seen:
                return
            seen.add(sid)
            out.append({
                "strategy_id": sid, "source": source, "bank_id": bank_id,
                "bank_name": bank_name, "run_id": run_id,
                "symbol": row.get("symbol") or "",
                "timeframe": row.get("timeframe") or "",
                "direction": row.get("direction") or "",
                "score": row.get("score"),
                "metrics_is": _json(row.get("metrics_is_json")) or {},
                "metrics_oos": _json(row.get("metrics_oos_json")) or {},
            })

        if q:
            rows = _rows(self._read().execute(
                """SELECT strategy_id, run_id, symbol, timeframe, direction,
                          score, metrics_is_json, metrics_oos_json
                   FROM strategies
                   WHERE lower(strategy_id) LIKE ? OR lower(symbol) LIKE ?
                      OR lower(run_id) LIKE ?
                   ORDER BY created_at DESC, score DESC NULLS LAST LIMIT ?""",
                [like, like, like, lim]))
        else:
            rows = _rows(self._read().execute(
                """SELECT strategy_id, run_id, symbol, timeframe, direction,
                          score, metrics_is_json, metrics_oos_json
                   FROM strategies
                   ORDER BY created_at DESC LIMIT ?""", [lim]))
        for r in rows.to_dict("records"):
            add(r, "run", None, None, r.get("run_id"))
        if len(out) < lim:
            where = ("WHERE lower(s.strategy_id) LIKE ? OR lower(s.symbol) LIKE ? "
                     "OR lower(b.name) LIKE ?") if q else ""
            args = [like, like, like] if q else []
            brows = _rows(self._read().execute(
                f"""SELECT s.bank_id, b.name AS bank_name, s.strategy_id,
                           s.source_run_id, s.symbol, s.timeframe, s.direction,
                           s.score, s.metrics_is_json, s.metrics_oos_json
                    FROM bank_strategies s
                    JOIN banks b ON b.bank_id = s.bank_id
                    {where}
                    ORDER BY s.created_at DESC LIMIT ?""",
                args + [lim]))
            for r in brows.to_dict("records"):
                add(r, "bank", r.get("bank_id"), r.get("bank_name"),
                    r.get("source_run_id"))
        return out[:lim]

    def get_strategy(self, strategy_id: str) -> dict[str, Any] | None:
        rows = _rows(self._read().execute(
            "SELECT * FROM strategies WHERE strategy_id = ?", [strategy_id]
        ))
        if rows.empty:
            return None
        r = rows.to_dict("records")[0]
        r["spec"] = _json(r.pop("spec_json"))
        r["metrics_is"] = _json(r.pop("metrics_is_json"))
        r["metrics_oos"] = _json(r.pop("metrics_oos_json"))
        r["robustness"] = _json(r.pop("robustness_json", None)) or {}
        r["provenance"] = _json(r.pop("provenance_json", None)) or {}
        r["created_at"] = str(r["created_at"])
        return r

    def list_revalidations_for_strategy(
            self, strategy_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = _rows(self._read().execute(
            """SELECT * FROM revalidations WHERE strategy_id = ?
               ORDER BY created_at DESC LIMIT ?""", [strategy_id, limit]))
        out = []
        for r in rows.to_dict("records"):
            for key in ("metrics", "previous", "delta", "ratios", "quick"):
                r[key] = _json(r.pop(f"{key}_json", None)) or {}
            r["created_at"] = str(r.get("created_at"))
            out.append(r)
        return out

    # ------------------------------------------------------- bulk delete
    def delete_all_runs(self) -> dict[str, int]:
        """Delete every generated run, strategy, attempt and event."""
        with self._lock:
            run_ids = [r[0] for r in self.conn.execute(
                "SELECT run_id FROM runs").fetchall()]
            strategies = self.conn.execute(
                "SELECT count(*) FROM strategies").fetchone()[0]
            attempts = self.conn.execute(
                "SELECT count(*) FROM attempts").fetchone()[0]
            self.conn.execute("DELETE FROM strategies")
            self.conn.execute("DELETE FROM attempts")
            try:
                self.conn.execute("DELETE FROM run_events")
            except Exception:  # noqa: BLE001
                pass
            self.conn.execute("DELETE FROM runs")
        for rid in run_ids:
            shutil.rmtree(RESULTS_DIR / str(rid), ignore_errors=True)
        return {"runs": len(run_ids), "strategies": int(strategies),
                "attempts": int(attempts)}

    def delete_all_stress(self) -> dict[str, int]:
        """Delete every stress run and its stored verdicts."""
        with self._lock:
            ids = [r[0] for r in self.conn.execute(
                "SELECT stress_id FROM stress_runs").fetchall()]
            results = self.conn.execute(
                "SELECT count(*) FROM stress_results").fetchone()[0]
            self.conn.execute("DELETE FROM stress_results")
            self.conn.execute("DELETE FROM stress_runs")
        for sid in ids:
            shutil.rmtree(RESULTS_DIR / "stress" / str(sid), ignore_errors=True)
        return {"runs": len(ids), "results": int(results)}

    def delete_all_mt5_runs(self) -> dict[str, int]:
        """Delete every MT5 parity run and its stored results."""
        with self._lock:
            ids = [r[0] for r in self.conn.execute(
                "SELECT mt5_run_id FROM mt5_runs").fetchall()]
            results = self.conn.execute(
                "SELECT count(*) FROM mt5_results").fetchone()[0]
            self.conn.execute("DELETE FROM mt5_results")
            self.conn.execute("DELETE FROM mt5_runs")
        for rid in ids:
            shutil.rmtree(RESULTS_DIR.parent / "mt5" / str(rid),
                          ignore_errors=True)
        return {"runs": len(ids), "results": int(results)}

    def delete_all_archives(self) -> int:
        """Delete every permanent archive record and its revalidation marks."""
        with self._lock:
            count = self.conn.execute(
                "SELECT count(*) FROM strategy_archives").fetchone()[0]
            self.conn.execute("DELETE FROM strategy_archives")
            try:
                self.conn.execute("DELETE FROM revalidation_marks")
            except Exception:  # noqa: BLE001
                pass
        return int(count)


store = Store()
