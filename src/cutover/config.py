"""Load and validate ``cutover.yaml``.

Each step must declare all four phases -- ``precheck``, ``action``,
``verify``, ``rollback`` -- so a runbook can never silently lack a way back.
Paths in the config are resolved relative to the config file's folder.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

PHASES = ("precheck", "action", "verify", "rollback")

KNOWN_OPS = {
    "noop", "tables_exist", "parity_check", "run_pipeline", "schedule",
    "assert_schedule", "repoint_view", "assert_view_target",
    "assert_row_count", "freshness_check",
}


class ConfigError(ValueError):
    pass


@dataclass
class Step:
    id: str
    description: str
    phases: dict[str, dict]


@dataclass
class CutoverConfig:
    name: str
    base_dir: Path
    database: Path
    state_file: Path
    log_dir: Path
    steps: list[Step]
    freshness_tables: list[str] = field(default_factory=list)
    freshness_max_age_minutes: float = 1440.0
    webhook_env: str = "ALERT_WEBHOOK_URL"

    def step_index(self, step_id: str) -> int:
        for i, s in enumerate(self.steps, start=1):
            if s.id == step_id:
                return i
        raise ConfigError(f"unknown step id: {step_id!r}")


def _resolve(base: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else base / p


def _validate_op(step_id: str, phase: str, op: object) -> dict:
    if not isinstance(op, dict) or "type" not in op:
        raise ConfigError(f"step {step_id!r} phase {phase!r}: expected a mapping with 'type'")
    if op["type"] not in KNOWN_OPS:
        raise ConfigError(
            f"step {step_id!r} phase {phase!r}: unknown operation {op['type']!r} "
            f"(known: {', '.join(sorted(KNOWN_OPS))})")
    return op


def load_config(path: str | Path) -> CutoverConfig:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"config file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config must be a YAML mapping")
    base = path.resolve().parent

    raw_steps = raw.get("steps")
    if not raw_steps or not isinstance(raw_steps, list):
        raise ConfigError("config must define a non-empty 'steps' list")

    steps, seen = [], set()
    for n, raw_step in enumerate(raw_steps, start=1):
        if not isinstance(raw_step, dict) or not raw_step.get("id"):
            raise ConfigError(f"step #{n}: missing 'id'")
        sid = str(raw_step["id"])
        if sid in seen:
            raise ConfigError(f"duplicate step id: {sid!r}")
        seen.add(sid)
        phases = {}
        for phase in PHASES:
            if phase not in raw_step:
                raise ConfigError(f"step {sid!r}: missing phase {phase!r} "
                                  "(every step needs precheck/action/verify/rollback)")
            phases[phase] = _validate_op(sid, phase, raw_step[phase])
        steps.append(Step(id=sid, description=str(raw_step.get("description", "")),
                          phases=phases))

    freshness = raw.get("freshness") or {}
    return CutoverConfig(
        name=str(raw.get("name", "cutover")),
        base_dir=base,
        database=_resolve(base, str(raw.get("database", "data/cutover.db"))),
        state_file=_resolve(base, str(raw.get("state_file", "data/cutover-state.json"))),
        log_dir=_resolve(base, str(raw.get("log_dir", "logs"))),
        steps=steps,
        freshness_tables=list(freshness.get("tables", [])),
        freshness_max_age_minutes=float(freshness.get("max_age_minutes", 1440)),
        webhook_env=str(freshness.get("webhook_env", "ALERT_WEBHOOK_URL")),
    )
