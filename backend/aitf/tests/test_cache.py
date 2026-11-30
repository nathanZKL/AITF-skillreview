import importlib

import pytest
from django.core.exceptions import ImproperlyConfigured

from aitf import settings as project_settings


def test_cache_uses_its_own_redis_db_and_one_trusted_proxy():
    cache = project_settings.CACHES["default"]
    assert cache["BACKEND"] == "django.core.cache.backends.redis.RedisCache"
    assert cache["LOCATION"].rsplit("/", 1)[1] == "1"
    assert project_settings.CELERY_BROKER_URL.rsplit("/", 1)[1] != "1"
    assert project_settings.REST_FRAMEWORK["NUM_PROXIES"] == 1


def test_cache_db_follows_redis_url(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://:synthetic@cache-host:6380/0")
    try:
        reloaded = importlib.reload(project_settings)
        assert reloaded.CACHES["default"]["LOCATION"] == (
            "redis://:synthetic@cache-host:6380/1"
        )
        for clash in (
            "redis://cache-host:6380/1",
            "redis://cache-host:6380/01",
            "redis://cache-host:6380/0?db=1",
            "unix:///run/redis.sock",
        ):
            monkeypatch.setenv("REDIS_URL", clash)
            with pytest.raises(ImproperlyConfigured):
                importlib.reload(project_settings)
    finally:
        monkeypatch.undo()
        importlib.reload(project_settings)
