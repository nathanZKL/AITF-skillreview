from hashlib import sha256

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.core.cache.backends.redis import RedisCache
from django.http import HttpResponseForbidden, JsonResponse
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from modules.departments.services import departments

from .services import department_ids_for, is_admin


class LoginThrottle(SimpleRateThrottle):
    # shortcut: DRF limits can race; use an atomic limiter if a strict cap is needed.
    scope = "identity_login"
    # Shared proxies need a broader IP budget than the per-account limit.
    rate = "100/min"
    cache = RedisCache(settings.REDIS_URL, {"KEY_PREFIX": "aitf:identity"})

    def get_cache_key(self, request, view):
        # Do not let a client-supplied forwarded header evade the limit.
        return self.cache_format % {
            "scope": self.scope,
            "ident": request.META.get("REMOTE_ADDR", "unknown"),
        }


class UsernameLoginThrottle(LoginThrottle):
    scope = "identity_login_username"
    rate = "5/min"

    def get_cache_key(self, request, view):
        credentials = LoginSerializer(data=request.data)
        if not credentials.is_valid():
            return None
        username = (
            get_user_model()
            .normalize_username(credentials.validated_data["username"])
            .casefold()
        )
        return self.cache_format % {
            "scope": self.scope,
            "ident": sha256(username.encode()).hexdigest(),
        }


class SessionAuth(SessionAuthentication):
    def authenticate_header(self, request):
        return "Session"


class AuthView(APIView):
    authentication_classes = [SessionAuth]
    permission_classes = [IsAuthenticated]

    def handle_exception(self, exc):
        response = super().handle_exception(exc)
        detail = (
            response.data.get("detail") if isinstance(response.data, dict) else None
        )
        response.data = {
            "error": {
                "code": getattr(detail, "code", getattr(exc, "default_code", "error")),
                "message": str(detail) if detail else "Invalid request.",
                "details": {} if detail else response.data,
            }
        }
        return response


def _me(user):
    return {
        "username": user.username,
        "name": user.get_full_name(),
        "role": "admin" if is_admin(user) else "faculty",
        "departments": list(
            departments()
            .filter(pk__in=department_ids_for(user))
            .values("id", "code", "name")
        ),
    }


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(trim_whitespace=False, write_only=True)


class LoginView(AuthView):
    permission_classes = [AllowAny]
    throttle_classes = [LoginThrottle, UsernameLoginThrottle]

    def dispatch(self, request, *args, **kwargs):
        response = csrf_protect(super().dispatch)(request, *args, **kwargs)
        # Django rejects anonymous CSRF before DRF can format the error.
        if isinstance(response, HttpResponseForbidden):
            return JsonResponse(
                {
                    "error": {
                        "code": "csrf_failed",
                        "message": "CSRF validation failed.",
                        "details": {},
                    }
                },
                status=403,
            )
        return response

    def post(self, request):
        credentials = LoginSerializer(data=request.data)
        credentials.is_valid(raise_exception=True)
        user = authenticate(request=request, **credentials.validated_data)
        if user is None:
            return Response(
                {
                    "error": {
                        "code": "invalid_credentials",
                        "message": "Invalid username or password.",
                        "details": {},
                    }
                },
                status=400,
            )
        login(request, user)
        return Response(_me(user))


class LogoutView(AuthView):
    def post(self, request):
        logout(request)
        return Response(status=204)


class MeView(AuthView):
    def get(self, request):
        return Response(_me(request.user))


@method_decorator(ensure_csrf_cookie, name="dispatch")
class CsrfView(AuthView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response(status=204)
