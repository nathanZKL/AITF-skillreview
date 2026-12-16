from django.contrib import admin

from modules.identity.services import department_ids_for, is_admin, scope

from .models import PostingTag, RunSkills, Score, Skill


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


@admin.register(Skill)
class SkillAdmin(ReadOnlyAdmin):
    list_display = ("id", "department", "key", "name", "status", "version")

    def get_queryset(self, request):
        return scope(super().get_queryset(request), request.user)


@admin.register(RunSkills)
class RunSkillsAdmin(ReadOnlyAdmin):
    list_display = fields = readonly_fields = ("id", "run_id", "skills")


@admin.register(PostingTag)
class PostingTagAdmin(ReadOnlyAdmin):
    # Raw ids: a relation here would make the admin join ingest tables.
    list_display = fields = readonly_fields = ("id", "run_id", "posting_id", "skill_id")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(skill__department__in=department_ids_for(request.user))
        )


@admin.register(Score)
class ScoreAdmin(ReadOnlyAdmin):
    list_display = ("id", "skill_id", "run_id", "rank", "total", "growth_label")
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
