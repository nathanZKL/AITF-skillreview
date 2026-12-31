from django.contrib import admin

from modules.identity.services import department_ids_for, is_admin, scope

from .models import (
    Coverage,
    CoverageState,
    MatchCache,
    PostingTag,
    RunSkills,
    Score,
    Skill,
)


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


class IngestIds:
    # Sorting by an id attribute would sort by the relation and join ingest tables.
    @admin.display(description="run", ordering="run_id")
    def run_number(self, obj):
        return obj.run_id

    @admin.display(description="posting", ordering="posting_id")
    def posting_number(self, obj):
        return obj.posting_id


@admin.register(Skill)
class SkillAdmin(ReadOnlyAdmin):
    list_display = ("id", "department", "key", "name", "status", "version")

    def get_queryset(self, request):
        return scope(super().get_queryset(request), request.user)


@admin.register(RunSkills)
class RunSkillsAdmin(IngestIds, ReadOnlyAdmin):
    list_display = ("id", "run_number", "skills")
    fields = readonly_fields = ("id", "run_id", "skills")


@admin.register(PostingTag)
class PostingTagAdmin(IngestIds, ReadOnlyAdmin):
    # Raw ids: a relation here would make the admin join ingest tables.
    list_display = ("id", "run_number", "posting_number", "skill_id")
    fields = readonly_fields = ("id", "run_id", "posting_id", "skill_id")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(skill__department__in=department_ids_for(request.user))
        )


@admin.register(Score)
class ScoreAdmin(IngestIds, ReadOnlyAdmin):
    list_display = ("id", "skill_id", "run_number", "rank", "total", "growth_label")
    fields = readonly_fields = (
        "id",
        "skill_id",
        "run_id",
        "scored_at",
        "demand",
        "growth",
        "gap",
        "expert",
        "total",
        "rank",
        "growth_label",
        "counts",
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(skill__department__in=department_ids_for(request.user))
        )


@admin.register(Coverage)
class CoverageAdmin(ReadOnlyAdmin):
    list_display = ("id", "department", "skill_id", "course_id", "status", "source")
    list_select_related = ("department",)

    def get_queryset(self, request):
        return scope(super().get_queryset(request), request.user)


@admin.register(CoverageState)
class CoverageStateAdmin(ReadOnlyAdmin):
    list_display = ("id", "department", "failed_at")
    list_select_related = ("department",)


@admin.register(MatchCache)
class MatchCacheAdmin(ReadOnlyAdmin):
    list_display = ("id", "model", "status", "created_at")
