import shutil
from pathlib import Path

from cutover.cli import main

ROOT = Path(__file__).resolve().parents[1]


def cli(tmp_path, *args):
    return main(["--config", str(tmp_path / "cutover.yaml"), *args])


def test_cli_end_to_end(tmp_path, capsys):
    shutil.copy(ROOT / "cutover.yaml", tmp_path / "cutover.yaml")
    assert cli(tmp_path, "seed") == 0
    assert cli(tmp_path, "plan") == 0
    assert "dry run" in capsys.readouterr().out
    assert cli(tmp_path, "run") == 0
    assert cli(tmp_path, "status") == 0
    out = capsys.readouterr().out
    assert "'v2': True" in out and "v2_appointments" in out
    assert cli(tmp_path, "freshness") == 0
    assert cli(tmp_path, "rollback", "--to-step", "0") == 0
    assert cli(tmp_path, "status") == 0
    out = capsys.readouterr().out
    assert "'v1': True" in out and "completed steps: []" in out


def test_cli_freshness_stale_exit_code(tmp_path, capsys):
    shutil.copy(ROOT / "cutover.yaml", tmp_path / "cutover.yaml")
    assert cli(tmp_path, "seed") == 0
    import sqlite3
    db = sqlite3.connect(tmp_path / "data" / "cutover.db")
    db.execute("UPDATE v2_appointments SET _loaded_at='2020-01-01T00:00:00+00:00'")
    db.commit(); db.close()
    assert cli(tmp_path, "freshness") == 1
    assert "ALERT" in capsys.readouterr().out


def test_cli_bad_config_exit_code(tmp_path):
    assert main(["--config", str(tmp_path / "missing.yaml"), "plan"]) == 1
