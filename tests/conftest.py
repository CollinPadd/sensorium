from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from sensorium.db import connect


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    c = connect(tmp_path / "t.sqlite")
    yield c
    c.close()
