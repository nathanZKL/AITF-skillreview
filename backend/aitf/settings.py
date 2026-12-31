import os
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get("SECRET_KEY", "change-me-development-only")
DEBUG = os.environ.get("DEBUG", "false").lower() in {"1", "true", "yes"}
if not DEBUG and SECRET_KEY == "change-me-development-only":
    raise ImproperlyConfigured("SECRET_KEY must be configured when DEBUG is false")
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]").split(",")

MODULE_NAMES = (
    "departments",
    "identity",
    "ingest",
    "syllabi",
    "skills",
    "specializations",
    "content",
    "delivery",
    "history",
    "exports",
    "jobs",
    "ai",
    "files",
)
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "aitf",
    *[f"modules.{name}" for name in MODULE_NAMES],
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "aitf.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
WSGI_APPLICATION = "aitf.wsgi.application"
ASGI_APPLICATION = "aitf.asgi.application"

database = urlsplit(
    os.environ.get(
        "DATABASE_URL",
        "postgresql://aitf:change-me-local-db-password@localhost:5432/aitf",
    )
)
if database.scheme not in {"postgres", "postgresql"} or not database.path.strip("/"):
    raise ImproperlyConfigured("DATABASE_URL must name a PostgreSQL database")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": unquote(database.path.lstrip("/")),
        "USER": unquote(database.username or ""),
        "PASSWORD": unquote(database.password or ""),
        "HOST": database.hostname or "localhost",
        "PORT": database.port or 5432,
        "OPTIONS": dict(parse_qsl(database.query)),
    }
}
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_BEAT_SCHEDULE = {
    "sweep-stale-jobs": {"task": "jobs.sweep_stale", "schedule": 300.0},
    "skills-coverage-check": {"task": "skills.coverage_check", "schedule": 60.0},
    "specializations-flags": {"task": "specializations.flags", "schedule": 60.0},
}
# Cache (login throttle) on DB 1, apart from the Celery broker's DB.
cache_redis = urlsplit(REDIS_URL)
if (
    cache_redis.scheme not in {"redis", "rediss"}
    or "db" in dict(parse_qsl(cache_redis.query))
    or int(cache_redis.path.strip("/") or 0) == 1
):
    raise ImproperlyConfigured(
        "REDIS_URL must be redis:// or rediss://, name its DB in the path, "
        "and not use DB 1; the cache uses it"
    )
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": cache_redis._replace(path="/1").geturl(),
        "KEY_PREFIX": "aitf",
    }
}
# The project's own nginx is the only proxy in front of the API.
REST_FRAMEWORK = {"NUM_PROXIES": 1}
AITF_CONFIG_DIR = Path(os.environ.get("AITF_CONFIG_DIR", BASE_DIR.parent / "config"))
AITF_DEV_PASSWORD = os.environ.get("AITF_DEV_PASSWORD", "")

STORAGES = {
    "default": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "endpoint_url": os.environ.get("S3_ENDPOINT_URL", "http://localhost:9000"),
            "access_key": os.environ.get("S3_ACCESS_KEY", ""),
            "secret_key": os.environ.get("S3_SECRET_KEY", ""),
            "bucket_name": os.environ.get("S3_BUCKET_NAME", "aitf"),
            "region_name": os.environ.get("S3_REGION_NAME", "us-east-1"),
            "addressing_style": "path",
            "default_acl": None,
        },
    },
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
