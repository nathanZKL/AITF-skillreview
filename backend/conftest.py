import os

import django
import pytest
from django.db import connection

os.environ.setdefault("SECRET_KEY", "synthetic-pytest-only-secret-key")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "aitf.settings")
django.setup()


@pytest.fixture(scope="session", autouse=True)
def require_postgresql():
    if connection.vendor != "postgresql":
        pytest.fail("The backend test suite requires PostgreSQL, never SQLite")
