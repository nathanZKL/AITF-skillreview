from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from .health import health

urlpatterns = [path("admin/", admin.site.urls), path("api/v2/health", health)]
urlpatterns += [
    path("api/v2/", include(f"modules.{name}.urls")) for name in settings.MODULE_NAMES
]
