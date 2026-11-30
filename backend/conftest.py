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


@pytest.fixture(autouse=True)
def local_file_storage(settings, tmp_path):
    # Tests never reach MinIO; files tests may override this again.
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "store")},
        },
    }
