from django.urls import path

from .api import CsrfView, LoginView, LogoutView, MeView

urlpatterns = [
    path("auth/login", LoginView.as_view(), name="identity-login"),
    path("auth/logout", LogoutView.as_view(), name="identity-logout"),
    path("auth/me", MeView.as_view(), name="identity-me"),
    path("auth/csrf", CsrfView.as_view(), name="identity-csrf"),
]
