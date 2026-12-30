from django.urls import path

from .api import FlagsView, HistoryView, ResolveFlagView

urlpatterns = [
    path("history", HistoryView.as_view(), name="history"),
    path("flags", FlagsView.as_view(), name="flags"),
    path("flags/<int:flag_id>/resolve", ResolveFlagView.as_view(), name="flag-resolve"),
]
