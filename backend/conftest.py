import pytest
from django.db import connection


@pytest.fixture(scope="session", autouse=True)
def require_postgresql():
    if connection.vendor != "postgresql":
        pytest.fail("The backend test suite requires PostgreSQL, never SQLite")
