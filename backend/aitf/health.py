from django.conf import settings
from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from redis import Redis, RedisError


@require_GET
def health(request):
    result = {"status": "ok", "db": "ok", "redis": "ok"}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except (DatabaseError, OSError):
        result["db"] = "error"
    try:
        with Redis.from_url(
            settings.REDIS_URL, socket_connect_timeout=1, socket_timeout=1
        ) as client:
            client.ping()
    except (RedisError, OSError):
        result["redis"] = "error"
    if "error" in result.values():
        result["status"] = "error"
    return JsonResponse(result, status=200 if result["status"] == "ok" else 503)
