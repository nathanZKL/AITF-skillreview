from django.urls import path

from .api import HistoryView

urlpatterns = [path("history", HistoryView.as_view(), name="history")]
