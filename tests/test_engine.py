import json

import pytest

from cutover import db as dbmod
from cutover import engine
from cutover.config import load_config


def test_plan_is_dry_run_and_mutates_nothing(project, conn):
    before = (dbmod.get_schedules(conn), dbmod.view_target(conn, "current_appointments"))
    lines = engine.plan(project)
    after = (dbmod.get_schedules(conn), dbmod.view_target(conn, "current_appointments"))
    assert before == after == ({"v1": True, "v2": False}, "v1_appointments")
    assert not project.state_file.exists()
    assert not project.log_dir.exists()
    assert any("Step 3: pause-v1" in line for line in lines)
    assert lines[-1].startswith("Plan OK")


def test_plan_rejects_both_schedules_on(tmp_path):
    (tmp_path / "cutover.yaml").write_text("""
name: bad-plan
steps:
  - id: enable-v2-first
    precheck: {type: noop}
    action: {type: schedule, pipeline: v2, enabled: true}
    verify: {type: noop}
    rollback: {type: schedule, pipeline: v2, enabled: false}
""")
    cfg = load_config(tmp_path / "cutover.yaml")  # no DB: defaults v1 on, v2 off
    with pytest.raises(engine.GuardError, match="both schedules"):
        engine.plan(cfg)


def test_run_happy_path(project, conn):
    state = engine.run(project)
    assert state["completed"] == [s.id for s in project.steps]
    assert dbmod.get_schedules(conn) == {"v1": False, "v2": True}
    assert dbmod.view_target(conn, "current_appointments") == "v2_appointments"
    # Timestamped JSONL step log exists and every event carries a timestamp.
    from pathlib import Path
    events = [json.loads(line) for line in
              Path(state["log_file"]).read_text(encoding="utf-8").splitlines()]
    assert events and all(e["ts"] and e["step"] and e["phase"] for e in events)
    assert any(e["step"] == "parity-precheck" and e["status"] == "ok" for e in events)


def test_run_is_idempotent(project):
    engine.run(project)
    state = engine.run(project)  # second run skips completed steps, no error
    assert len(state["completed"]) == len(project.steps)


def test_verify_failure_stops_later_steps(project, conn):
    # Remove a v1 row the v2 backfill cannot restore, so parity (step 2) fails.
    conn.execute("DELETE FROM v1_appointments WHERE appointment_id = 'APT-0001'")
    conn.commit()
    with pytest.raises(engine.CutoverError, match="parity-precheck"):
        engine.run(project)
    # Nothing after the failed step ran: schedules and view untouched.
    assert dbmod.get_schedules(conn) == {"v1": True, "v2": False}
    assert dbmod.view_target(conn, "current_appointments") == "v1_appointments"
    state = engine.load_state(project)
    assert state["completed"] == ["backfill-v2"]
    assert state["failed_step"] == "parity-precheck"


def test_guard_blocks_run_when_both_schedules_on(project, conn):
    dbmod.set_schedule(conn, "v2", True)  # v1 already on -> both on
    with pytest.raises(engine.GuardError, match="GUARD VIOLATION"):
        engine.run(project)


def test_rollback_to_step_restores_previous_state(project, conn):
    engine.run(project)
    state = engine.rollback(project, to_step=2)
    assert state["completed"] == ["backfill-v2", "parity-precheck"]
    assert dbmod.get_schedules(conn) == {"v1": True, "v2": False}
    assert dbmod.view_target(conn, "current_appointments") == "v1_appointments"


def test_rollback_to_zero_undoes_everything(project, conn):
    engine.run(project)
    state = engine.rollback(project, to_step=0)
    assert state["completed"] == []
    assert dbmod.get_schedules(conn) == {"v1": True, "v2": False}
    assert dbmod.view_target(conn, "current_appointments") == "v1_appointments"


def test_rollback_rejects_out_of_range(project):
    with pytest.raises(engine.CutoverError, match="between 0 and 6"):
        engine.rollback(project, to_step=99)
