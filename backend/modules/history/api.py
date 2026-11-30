from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.generics import ListAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated

from modules.identity.services import scope

from .models import ChangeEvent


class HistorySessionAuthentication(SessionAuthentication):
    def authenticate_header(self, request):
        return "Session"


class ChangeEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChangeEvent
        fields = (
            "id",
            "actor",
            "at",
            "item_type",
            "item_id",
            "department",
            "action",
            "before",
            "after",
            "note",
        )


class HistoryFilters(serializers.Serializer):
    item_type = serializers.CharField(required=False, max_length=100)
    item_id = serializers.CharField(required=False, max_length=255)
    actor = serializers.IntegerField(required=False, min_value=1)
    since = serializers.DateTimeField(required=False)
    until = serializers.DateTimeField(required=False)

    def validate(self, attrs):
        if "until" in attrs and len(self.initial_data["until"]) == 10:
            attrs["until"] = attrs["until"].replace(
                hour=23, minute=59, second=59, microsecond=999999
            )
        if "since" in attrs and "until" in attrs and attrs["since"] > attrs["until"]:
            raise serializers.ValidationError("since must not be later than until.")
        return attrs


class HistoryPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 1000


class HistoryView(ListAPIView):
    authentication_classes = [HistorySessionAuthentication]
    permission_classes = [IsAuthenticated]
    serializer_class = ChangeEventSerializer
    pagination_class = HistoryPagination

    def get_queryset(self):
        filters = HistoryFilters(data=self.request.query_params)
        filters.is_valid(raise_exception=True)
        rows = scope(ChangeEvent.objects.all(), self.request.user)
        for key, value in filters.validated_data.items():
            lookup = {"actor": "actor_id", "since": "at__gte", "until": "at__lte"}.get(
                key, key
            )
            rows = rows.filter(**{lookup: value})
        return rows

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
