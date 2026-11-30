from django.contrib import admin

from modules.identity.services import is_admin, scope

from .models import ChangeEvent, Event


class HistoryAdmin(admin.ModelAdmin):
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return is_admin(request.user)

    def get_queryset(self, request):
        return scope(super().get_queryset(request), request.user)


@admin.register(ChangeEvent)
class ChangeEventAdmin(HistoryAdmin):
    list_display = (
        "id",
        "at",
        "actor_id",
        "item_type",
        "item_id",
        "department_id",
        "action",
    )
    fields = readonly_fields = list_display + ("before", "after", "note")


@admin.register(Event)
class EventAdmin(HistoryAdmin):
    list_display = ("id", "type", "department_id", "created_at")
    fields = readonly_fields = list_display + ("payload",)
