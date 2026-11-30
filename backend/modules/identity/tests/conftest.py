from pathlib import Path

import pytest

from modules.departments import services as departments


@pytest.fixture
def department_config(db):
    departments.load_config(Path(__file__).resolve().parents[4] / "config")
    return departments
