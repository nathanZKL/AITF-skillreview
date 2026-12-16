from django.contrib import admin

from modules.identity.services import department_ids_for, is_admin, scope

from .models import Posting, Run


class ReadOnlyAdmin(admin.ModelAdmin):
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return is_admin(request.user)


@admin.register(Run)
class RunAdmin(ReadOnlyAdmin):
    list_display = ("id", "department", "status", "started_at", "posting_count")
    fields = readonly_fields = (
        "id",
        "department",
        "status",
        "message",
        "job_id",
        "started_by",
        "started_at",
        "finished_at",
        "posting_count",
        "source_results",
        "settings",
    )

    def get_queryset(self, request):
        return scope(super().get_queryset(request), request.user)


@admin.register(Posting)
class PostingAdmin(ReadOnlyAdmin):
    list_display = ("id", "run", "source", "external_id", "title")
    fields = readonly_fields = (
        "id",
        "run",
        "source",
        "external_id",
        "company",
        "title",
        "location",
        "url",
        "posted_at",
        "text",
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(run__department__in=department_ids_for(request.user))
        )
