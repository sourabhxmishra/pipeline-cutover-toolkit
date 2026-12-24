import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cutover import db as dbmod
from cutover import pipelines
from cutover.config import load_config


@pytest.fixture()
def project(tmp_path):
    """A throwaway copy of the example cutover.yaml with seeded synthetic data."""
    shutil.copy(ROOT / "cutover.yaml", tmp_path / "cutover.yaml")
    cfg = load_config(tmp_path / "cutover.yaml")
    conn = dbmod.connect(cfg.database)
    pipelines.seed(conn, rows=50)
    conn.close()
    return cfg


@pytest.fixture()
def conn(project):
    c = dbmod.connect(project.database)
    yield c
    c.close()
