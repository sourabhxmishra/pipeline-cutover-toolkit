"""Local SQLite storage simulating two pipeline versions in separate schemas.

Table names act as the schema boundary locally (``v1_appointments`` /
``v2_appointments``) so the whole toolkit runs with no Docker and no server.
``docker-compose.yml`` in the repo root shows the equivalent Postgres layout.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

_IDENT = re.compile(r"^[a-z][a-z0-9_]*$")


def utcnow_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def safe_ident(name: str) -> str:
    """Validate an identifier coming from config before interpolating into SQL."""
    if not _IDENT.match(str(name)):
        raise ValueError(f"unsafe SQL identifier: {name!r}")
    return str(name)


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


APPOINTMENT_COLUMNS = (
    "appointment_id", "resident_name", "community",
    "appointment_type", "status", "appointment_date", "_loaded_at",
)


def init_db(conn: sqlite3.Connection) -> None:
    """Create schedule registry, v1/v2 tables and the serving view (idempotent)."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS schedules (
            pipeline   TEXT PRIMARY KEY,
            enabled    INTEGER NOT NULL CHECK (enabled IN (0, 1)),
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS v1_appointments (
            appointment_id   TEXT PRIMARY KEY,
            resident_name    TEXT NOT NULL,
            community        TEXT NOT NULL,
            appointment_type TEXT NOT NULL,
            status           TEXT NOT NULL,
            appointment_date TEXT NOT NULL,
            _loaded_at       TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS v2_appointments (
            appointment_id   TEXT PRIMARY KEY,
            resident_name    TEXT NOT NULL,
            community        TEXT NOT NULL,
            appointment_type TEXT NOT NULL,
            status           TEXT NOT NULL,
            appointment_date TEXT NOT NULL,
            _loaded_at       TEXT NOT NULL
        );
        """
    )
    now = utcnow_iso()
    conn.executemany(
        "INSERT OR IGNORE INTO schedules (pipeline, enabled, updated_at) VALUES (?, ?, ?)",
        [("v1", 1, now), ("v2", 0, now)],
    )
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='view' AND name='current_appointments'"
    ).fetchone()
    if not exists:
        conn.execute(
            "CREATE VIEW current_appointments AS SELECT * FROM v1_appointments"
        )
    conn.commit()


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name = ?",
        (table,),
    ).fetchone()
    return row is not None


def get_schedules(conn: sqlite3.Connection) -> dict[str, bool]:
    return {
        r["pipeline"]: bool(r["enabled"])
        for r in conn.execute("SELECT pipeline, enabled FROM schedules ORDER BY pipeline")
    }


def set_schedule(conn: sqlite3.Connection, pipeline: str, enabled: bool) -> None:
    cur = conn.execute(
        "UPDATE schedules SET enabled = ?, updated_at = ? WHERE pipeline = ?",
        (1 if enabled else 0, utcnow_iso(), pipeline),
    )
    if cur.rowcount == 0:
        raise ValueError(f"unknown pipeline schedule: {pipeline!r}")
    conn.commit()


def view_target(conn: sqlite3.Connection, view: str) -> str | None:
    """Return the table a simple ``SELECT * FROM <table>`` view points at."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='view' AND name = ?", (view,)
    ).fetchone()
    if not row or not row["sql"]:
        return None
    m = re.search(r"FROM\s+([a-z][a-z0-9_]*)", row["sql"], re.IGNORECASE)
    return m.group(1) if m else None


def repoint_view(conn: sqlite3.Connection, view: str, target: str) -> None:
    view, target = safe_ident(view), safe_ident(target)
    if not table_exists(conn, target):
        raise ValueError(f"target table does not exist: {target}")
    conn.execute(f"DROP VIEW IF EXISTS {view}")
    conn.execute(f"CREATE VIEW {view} AS SELECT * FROM {target}")
    conn.commit()
