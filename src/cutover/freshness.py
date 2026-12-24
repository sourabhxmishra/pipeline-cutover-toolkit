"""Freshness monitor: latest ``_loaded_at`` per table, alert if stale.

The webhook POST is injectable (``poster``) so tests mock it and never touch
the network. In real use point ``ALERT_WEBHOOK_URL`` at your own test
Slack/Teams incoming webhook.
"""
from __future__ import annotations

import json
import sqlite3
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from .db import safe_ident, table_exists

Poster = Callable[[str, dict], int]


@dataclass
class FreshnessResult:
    table: str
    latest_loaded_at: str | None
    age_minutes: float | None
    max_age_minutes: float

    @property
    def stale(self) -> bool:
        return self.age_minutes is None or self.age_minutes > self.max_age_minutes

    def summary(self) -> str:
        if self.latest_loaded_at is None:
            return f"{self.table}: STALE (no rows / no _loaded_at)"
        state = "STALE" if self.stale else "fresh"
        return (f"{self.table}: {state}, latest _loaded_at={self.latest_loaded_at}, "
                f"age={self.age_minutes:.1f} min (limit {self.max_age_minutes:g} min)")


def _parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def check_table(conn: sqlite3.Connection, table: str, max_age_minutes: float,
                now: datetime | None = None) -> FreshnessResult:
    table = safe_ident(table)
    if not table_exists(conn, table):
        raise ValueError(f"table does not exist: {table}")
    row = conn.execute(f"SELECT MAX(_loaded_at) AS latest FROM {table}").fetchone()
    latest = row["latest"] if row else None
    if not latest:
        return FreshnessResult(table, None, None, max_age_minutes)
    now = now or datetime.now(UTC)
    age = (now - _parse(latest)).total_seconds() / 60.0
    return FreshnessResult(table, latest, age, max_age_minutes)


def default_poster(url: str, payload: dict) -> int:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status


def check_and_alert(conn: sqlite3.Connection, tables: list[str], max_age_minutes: float,
                    webhook_url: str | None = None, poster: Poster | None = None,
                    now: datetime | None = None) -> list[FreshnessResult]:
    """Check every table; POST one alert listing the stale ones, if any."""
    results = [check_table(conn, t, max_age_minutes, now=now) for t in tables]
    stale = [r for r in results if r.stale]
    if stale and webhook_url:
        text = "Pipeline freshness alert (stale tables):\n" + "\n".join(
            f"- {r.summary()}" for r in stale)
        (poster or default_poster)(webhook_url, {"text": text})
    return results
