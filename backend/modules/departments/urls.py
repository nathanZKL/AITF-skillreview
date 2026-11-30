from django.urls import path

from .api import DepartmentListView, SettingsView

urlpatterns = [
    path("departments", DepartmentListView.as_view(), name="departments"),
    path(
        "departments/<int:department_id>/settings",
        SettingsView.as_view(),
        name="department-settings",
    ),
]
