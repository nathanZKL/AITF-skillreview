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
    list_display = ("id", "run")


@admin.register(PostingTag)
class PostingTagAdmin(ReadOnlyAdmin):
    list_display = ("id", "run", "posting", "skill")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(skill__department__in=department_ids_for(request.user))
        )


@admin.register(Score)
class ScoreAdmin(ReadOnlyAdmin):
    list_display = ("id", "skill", "run", "rank", "total", "growth_label")

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .filter(skill__department__in=department_ids_for(request.user))
        )
