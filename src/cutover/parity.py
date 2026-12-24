"""Simple built-in parity precheck: row counts + key sets + value diffs.

Deliberately self-contained (no dependency on any other repo): enough to gate
a cutover on "the new pipeline produced the same records as the old one".
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from .db import safe_ident, table_exists


@dataclass
class ParityResult:
    left: str
    right: str
    key: str
    left_rows: int
    right_rows: int
    only_in_left: list[str] = field(default_factory=list)
    only_in_right: list[str] = field(default_factory=list)
    differing_rows: int = 0

    @property
    def ok(self) -> bool:
        return (self.left_rows == self.right_rows
                and not self.only_in_left and not self.only_in_right
                and self.differing_rows == 0)

    def summary(self) -> str:
        verdict = "PASS" if self.ok else "FAIL"
        return (f"parity {verdict}: {self.left}={self.left_rows} rows, "
                f"{self.right}={self.right_rows} rows, "
                f"only_in_left={len(self.only_in_left)}, "
                f"only_in_right={len(self.only_in_right)}, "
                f"differing_rows={self.differing_rows}")


def compare(conn: sqlite3.Connection, left: str, right: str, key: str = "appointment_id",
            ignore_cols: tuple[str, ...] = ("_loaded_at",)) -> ParityResult:
    left, right, key = safe_ident(left), safe_ident(right), safe_ident(key)
    for t in (left, right):
        if not table_exists(conn, t):
            raise ValueError(f"table does not exist: {t}")

    def load(table: str) -> dict[str, tuple]:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        compare_cols = [c for c in cols if c not in ignore_cols]
        rows = conn.execute(
            f"SELECT {', '.join(compare_cols)} FROM {table}").fetchall()
        key_idx = compare_cols.index(key)
        return {str(r[key_idx]): tuple(r) for r in rows}

    a, b = load(left), load(right)
    common = a.keys() & b.keys()
    differing = sum(1 for k in common if a[k] != b[k])
    return ParityResult(
        left=left, right=right, key=key,
        left_rows=len(a), right_rows=len(b),
        only_in_left=sorted(a.keys() - b.keys()),
        only_in_right=sorted(b.keys() - a.keys()),
        differing_rows=differing,
    )
