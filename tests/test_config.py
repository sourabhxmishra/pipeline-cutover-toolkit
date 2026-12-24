import pytest

from cutover.config import ConfigError, load_config

BASE = """
name: t
steps:
  - id: only
    precheck: {type: noop}
    action: {type: noop}
    verify: {type: noop}
    rollback: {type: noop}
"""


def write(tmp_path, text):
    p = tmp_path / "cutover.yaml"
    p.write_text(text)
    return p


def test_example_config_loads(project):
    assert project.name == "appointments-v1-to-v2"
    assert [s.id for s in project.steps] == [
        "backfill-v2", "parity-precheck", "pause-v1",
        "enable-v2", "repoint-view", "freshness-verify"]
    assert project.freshness_tables == ["v2_appointments"]


def test_missing_phase_rejected(tmp_path):
    bad = BASE.replace("    rollback: {type: noop}\n", "")
    with pytest.raises(ConfigError, match="missing phase 'rollback'"):
        load_config(write(tmp_path, bad))


def test_unknown_operation_rejected(tmp_path):
    bad = BASE.replace("action: {type: noop}", "action: {type: drop_everything}")
    with pytest.raises(ConfigError, match="unknown operation"):
        load_config(write(tmp_path, bad))


def test_duplicate_step_id_rejected(tmp_path):
    dup = BASE + BASE.split("steps:")[1]
    with pytest.raises(ConfigError, match="duplicate step id"):
        load_config(write(tmp_path, dup))


def test_missing_file_rejected(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.yaml")
