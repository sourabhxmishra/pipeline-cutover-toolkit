"""Cutover engine: plan (dry run), run, rollback -- with hard guards.

Guards enforced here, not left to the operator:
  * never both pipeline schedules enabled at once (checked after every
    action/rollback, and simulated during ``plan``);
  * stop immediately when a precheck or verify fails -- later steps never run;
  * every phase is written to a timestamped JSONL step log.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from . import db as dbmod
from . import freshness as freshness_mod
from . import parity as parity_mod
from . import pipelines
from .config import PHASES, CutoverConfig, Step


class CutoverError(RuntimeError):
    pass


class GuardError(CutoverError):
    pass


# ---------------------------------------------------------------- state / log
def load_state(cfg: CutoverConfig) -> dict:
    if cfg.state_file.exists():
        return json.loads(cfg.state_file.read_text(encoding="utf-8"))
    return {"completed": [], "failed_step": None, "history": []}


def save_state(cfg: CutoverConfig, state: dict) -> None:
    cfg.state_file.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = dbmod.utcnow_iso()
    cfg.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")


class StepLog:
    """Append-only JSONL log; one file per run, timestamp on every event."""

    def __init__(self, log_dir: Path, label: str):
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self.path = log_dir / f"cutover-{label}-{stamp}.jsonl"

    def emit(self, step: str, phase: str, status: str, detail: str = "") -> dict:
        event = {"ts": dbmod.utcnow_iso(), "step": step, "phase": phase,
                 "status": status, "detail": detail}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event) + "\n")
        print(f"[{event['ts']}] {step} {phase}: {status}" + (f" - {detail}" if detail else ""))
        return event


# ---------------------------------------------------------------- operations
def execute_op(conn: sqlite3.Connection, op: dict) -> tuple[bool, str]:
    """Run one typed operation. Returns (ok, human-readable detail)."""
    kind = op["type"]
    if kind == "noop":
        return True, str(op.get("message", "nothing to do"))
    if kind == "tables_exist":
        missing = [t for t in op["tables"] if not dbmod.table_exists(conn, t)]
        return (not missing), ("all tables exist" if not missing
                                else f"missing tables: {', '.join(missing)}")
    if kind == "parity_check":
        result = parity_mod.compare(conn, op["left"], op["right"],
                                    key=op.get("key", "appointment_id"))
        return result.ok, result.summary()
    if kind == "run_pipeline":
        n = pipelines.run_pipeline(conn, op["version"], rows=int(op.get("rows", 50)))
        return True, f"{op['version']} pipeline wrote {n} rows"
    if kind == "schedule":
        dbmod.set_schedule(conn, op["pipeline"], bool(op["enabled"]))
        state = "enabled" if op["enabled"] else "paused"
        return True, f"schedule {op['pipeline']} {state}"
    if kind == "assert_schedule":
        actual = dbmod.get_schedules(conn).get(op["pipeline"])
        ok = actual == bool(op["enabled"])
        return ok, f"schedule {op['pipeline']} enabled={actual} (expected {bool(op['enabled'])})"
    if kind == "repoint_view":
        dbmod.repoint_view(conn, op["view"], op["target"])
        return True, f"view {op['view']} -> {op['target']}"
    if kind == "assert_view_target":
        actual = dbmod.view_target(conn, op["view"])
        return actual == op["target"], f"view {op['view']} -> {actual} (expected {op['target']})"
    if kind == "assert_row_count":
        table = dbmod.safe_ident(op["table"])
        count = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
        if "equals" in op:
            return count == int(op["equals"]), f"{table} rows={count} (expected {op['equals']})"
        minimum = int(op.get("min_rows", 1))
        return count >= minimum, f"{table} rows={count} (min {minimum})"
    if kind == "freshness_check":
        result = freshness_mod.check_table(
            conn, op["table"], float(op.get("max_age_minutes", 1440)))
        return not result.stale, result.summary()
    raise CutoverError(f"unknown operation: {kind!r}")  # config validation prevents this


def check_schedule_guard(conn: sqlite3.Connection) -> None:
    enabled = [p for p, on in dbmod.get_schedules(conn).items() if on]
    if len(enabled) > 1:
        raise GuardError(
            f"GUARD VIOLATION: multiple schedules enabled at once: {', '.join(enabled)}. "
            "Refusing to continue -- pause one pipeline first.")


# ---------------------------------------------------------------- plan
def describe_op(op: dict) -> str:
    params = ", ".join(f"{k}={v}" for k, v in op.items() if k != "type")
    return f"{op['type']}({params})" if params else op["type"]


def plan(cfg: CutoverConfig) -> list[str]:
    """Dry run: print steps and simulate schedule toggles. Mutates nothing."""
    lines = [f"Cutover plan: {cfg.name} ({len(cfg.steps)} steps, dry run -- nothing will change)"]
    # Simulate schedules from the live DB if it exists, else the seeded default.
    if cfg.database.exists():
        conn = dbmod.connect(cfg.database)
        try:
            simulated = dbmod.get_schedules(conn)
        finally:
            conn.close()
    else:
        simulated = {"v1": True, "v2": False}
    lines.append(f"  starting schedules: {simulated}")

    for i, step in enumerate(cfg.steps, start=1):
        lines.append(f"Step {i}: {step.id}" + (f" - {step.description}" if step.description else ""))
        for phase in PHASES:
            lines.append(f"    {phase:9s} {describe_op(step.phases[phase])}")
        action = step.phases["action"]
        if action["type"] == "schedule":
            simulated[action["pipeline"]] = bool(action["enabled"])
            on = [p for p, v in simulated.items() if v]
            if len(on) > 1:
                raise GuardError(
                    f"plan would enable both schedules at step {i} ({step.id}): {on}. "
                    "Pause the old pipeline before enabling the new one.")
            lines.append(f"    -> schedules after step: {simulated}")
    lines.append("Plan OK: no step leaves both schedules on.")
    return lines


# ---------------------------------------------------------------- run / rollback
def _run_phase(conn, cfg, log, step: Step, phase: str) -> None:
    ok, detail = execute_op(conn, step.phases[phase])
    log.emit(step.id, phase, "ok" if ok else "FAILED", detail)
    if not ok:
        raise CutoverError(
            f"step {step.id!r} {phase} failed: {detail}. Stopping -- no later steps ran. "
            f"Fix the cause, or roll back with: cutover rollback --to-step "
            f"{cfg.step_index(step.id) - 1}")


def run(cfg: CutoverConfig, conn: sqlite3.Connection | None = None) -> dict:
    conn = conn or dbmod.connect(cfg.database)
    dbmod.init_db(conn)
    check_schedule_guard(conn)
    state = load_state(cfg)
    log = StepLog(cfg.log_dir, "run")
    log.emit("-", "run", "start", f"{cfg.name}: {len(cfg.steps)} steps")
    try:
        for step in cfg.steps:
            if step.id in state["completed"]:
                log.emit(step.id, "action", "skipped", "already completed in a previous run")
                continue
            _run_phase(conn, cfg, log, step, "precheck")
            _run_phase(conn, cfg, log, step, "action")
            check_schedule_guard(conn)  # guard right after the mutating action
            _run_phase(conn, cfg, log, step, "verify")
            state["completed"].append(step.id)
            state["failed_step"] = None
            state["history"].append({"step": step.id, "event": "completed",
                                     "ts": dbmod.utcnow_iso()})
            save_state(cfg, state)
    except CutoverError as exc:
        # Record which step failed so status/rollback know where things stand.
        state["failed_step"] = str(exc).split("'")[1] if "'" in str(exc) else None
        save_state(cfg, state)
        log.emit("-", "run", "FAILED", str(exc))
        raise
    log.emit("-", "run", "complete", f"completed steps: {state['completed']}")
    state["log_file"] = str(log.path)
    return state


def rollback(cfg: CutoverConfig, to_step: int,
             conn: sqlite3.Connection | None = None) -> dict:
    """Undo completed steps after ``to_step`` (0 = undo everything), newest first."""
    if to_step < 0 or to_step > len(cfg.steps):
        raise CutoverError(f"--to-step must be between 0 and {len(cfg.steps)}")
    conn = conn or dbmod.connect(cfg.database)
    dbmod.init_db(conn)
    state = load_state(cfg)
    log = StepLog(cfg.log_dir, "rollback")
    keep = {s.id for s in cfg.steps[:to_step]}
    todo = [s for s in reversed(cfg.steps)
            if s.id in state["completed"] and s.id not in keep]
    if not todo:
        log.emit("-", "rollback", "noop", f"nothing completed after step {to_step}")
        return state
    for step in todo:
        ok, detail = execute_op(conn, step.phases["rollback"])
        log.emit(step.id, "rollback", "ok" if ok else "FAILED", detail)
        if not ok:
            raise CutoverError(f"rollback of step {step.id!r} failed: {detail}")
        check_schedule_guard(conn)
        state["completed"].remove(step.id)
        state["history"].append({"step": step.id, "event": "rolled_back",
                                 "ts": dbmod.utcnow_iso()})
        save_state(cfg, state)
    state["failed_step"] = None
    save_state(cfg, state)
    log.emit("-", "rollback", "complete",
             f"state now as after step {to_step}; completed: {state['completed']}")
    state["log_file"] = str(log.path)
    return state
