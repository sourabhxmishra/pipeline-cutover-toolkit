"""Simulated v1 / v2 pipelines writing synthetic appointments.

Both versions produce the same business rows from a deterministic generator,
which is what makes a parity precheck meaningful before cutover. All data is
invented: residents are ``Resident 001`` etc. at a made-up community.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from .db import init_db, utcnow_iso

COMMUNITIES = ["Sunrise Valley", "Maple Grove", "Riverbend"]
APPOINTMENT_TYPES = ["checkup", "therapy", "dental", "vision"]
STATUSES = ["scheduled", "completed", "cancelled"]
TABLES = {"v1": "v1_appointments", "v2": "v2_appointments"}


def synthetic_rows(rows: int = 50, loaded_at: str | None = None) -> list[tuple]:
    loaded_at = loaded_at or utcnow_iso()
    base = date(2026, 1, 5)
    out = []
    for i in range(1, rows + 1):
        out.append((
            f"APT-{i:04d}",
            f"Resident {i:03d}",
            COMMUNITIES[i % len(COMMUNITIES)],
            APPOINTMENT_TYPES[i % len(APPOINTMENT_TYPES)],
            STATUSES[i % len(STATUSES)],
            (base + timedelta(days=i % 28)).isoformat(),
            loaded_at,
        ))
    return out


def run_pipeline(conn: sqlite3.Connection, version: str, rows: int = 50,
                 loaded_at: str | None = None) -> int:
    """Run one pipeline version: upsert its table, refresh ``_loaded_at``."""
    if version not in TABLES:
        raise ValueError(f"unknown pipeline version: {version!r} (expected v1 or v2)")
    init_db(conn)
    table = TABLES[version]
    data = synthetic_rows(rows, loaded_at)
    conn.executemany(
        f"""INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(appointment_id) DO UPDATE SET
              resident_name=excluded.resident_name, community=excluded.community,
              appointment_type=excluded.appointment_type, status=excluded.status,
              appointment_date=excluded.appointment_date, _loaded_at=excluded._loaded_at""",
        data,
    )
    conn.commit()
    return len(data)


def seed(conn: sqlite3.Connection, rows: int = 50) -> dict[str, int]:
    """Initial state: v1 live and loaded, v2 loaded by a backfill, v1 schedule on."""
    init_db(conn)
    return {"v1": run_pipeline(conn, "v1", rows), "v2": run_pipeline(conn, "v2", rows)}
