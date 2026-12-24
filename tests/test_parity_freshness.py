from datetime import UTC, datetime, timedelta

from cutover import freshness, parity, pipelines


def test_parity_passes_for_identical_pipelines(conn):
    result = parity.compare(conn, "v1_appointments", "v2_appointments")
    assert result.ok
    assert result.left_rows == result.right_rows == 50


def test_parity_detects_missing_and_changed_rows(conn):
    conn.execute("DELETE FROM v2_appointments WHERE appointment_id IN ('APT-0001','APT-0002')")
    conn.execute("UPDATE v2_appointments SET status='completed' WHERE appointment_id='APT-0003'")
    conn.execute("INSERT INTO v2_appointments VALUES "
                 "('APT-9999','Resident 999','Sunrise Valley','checkup','scheduled',"
                 "'2026-01-06','2026-01-06T00:00:00+00:00')")
    conn.commit()
    result = parity.compare(conn, "v1_appointments", "v2_appointments")
    assert not result.ok
    assert result.only_in_left == ["APT-0001", "APT-0002"]
    assert result.only_in_right == ["APT-9999"]
    assert result.differing_rows >= 1


def test_pipelines_write_separate_tables(conn):
    conn.execute("DELETE FROM v1_appointments")
    conn.execute("DELETE FROM v2_appointments")
    conn.commit()
    assert pipelines.run_pipeline(conn, "v1", rows=10) == 10
    assert conn.execute("SELECT COUNT(*) c FROM v1_appointments").fetchone()["c"] == 10
    assert conn.execute("SELECT COUNT(*) c FROM v2_appointments").fetchone()["c"] == 0


def test_fresh_table_no_alert(conn):
    calls = []
    results = freshness.check_and_alert(
        conn, ["v2_appointments"], max_age_minutes=60,
        webhook_url="https://example.invalid/hook",
        poster=lambda url, payload: calls.append((url, payload)) or 200)
    assert not results[0].stale
    assert calls == []  # webhook not called when fresh


def test_stale_table_alerts_mocked_webhook(conn):
    old = (datetime.now(UTC) - timedelta(days=3)).isoformat(timespec="seconds")
    conn.execute("UPDATE v2_appointments SET _loaded_at = ?", (old,))
    conn.commit()
    calls = []
    results = freshness.check_and_alert(
        conn, ["v2_appointments"], max_age_minutes=60,
        webhook_url="https://example.invalid/hook",
        poster=lambda url, payload: calls.append((url, payload)) or 200)
    assert results[0].stale
    assert len(calls) == 1
    assert calls[0][0] == "https://example.invalid/hook"
    assert "v2_appointments" in calls[0][1]["text"]


def test_empty_table_is_stale(conn):
    conn.execute("DELETE FROM v2_appointments")
    conn.commit()
    result = freshness.check_table(conn, "v2_appointments", max_age_minutes=60)
    assert result.stale and result.latest_loaded_at is None
