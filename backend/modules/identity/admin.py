from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group
from django.http import HttpResponseForbidden
from django.views.generic import RedirectView

from .models import UserDepartment


def config_password_change(request, extra_context=None):
    return HttpResponseForbidden("User passwords are managed by configuration.")


admin.site.login = RedirectView.as_view(url="/sign-in")
admin.site.password_change = config_password_change


class ConfigReadOnly:
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.unregister(get_user_model())
admin.site.unregister(Group)


@admin.register(get_user_model())
class ConfigUserAdmin(ConfigReadOnly, UserAdmin):
    pass


@admin.register(Group)
class ConfigGroupAdmin(ConfigReadOnly, GroupAdmin):
    pass


@admin.register(UserDepartment)
class UserDepartmentAdmin(ConfigReadOnly, admin.ModelAdmin):
    list_display = ("user", "department")
