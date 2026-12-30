from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from aitf.api import ApiViewMixin, Pagination, department_param
from modules.identity.services import scope

from .models import ChangeEvent, Flag
from .services import resolve_flag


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


class HistoryPagination(Pagination):
    page_size_query_param = "page_size"
    max_page_size = 1000


class HistoryView(ApiViewMixin, ListAPIView):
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


class FlagSerializer(serializers.ModelSerializer):
    open = serializers.SerializerMethodField()

    def get_open(self, flag):
        return flag.resolved_at is None

    class Meta:
        model = Flag
        fields = (
            "id",
            "department",
            "item_type",
            "item_id",
            "title",
            "message",
            "event",
            "created_at",
            "resolved_at",
            "resolved_by",
            "version",
            "open",
        )


class FlagsView(ApiViewMixin, ListAPIView):
    serializer_class = FlagSerializer
    pagination_class = Pagination

    def get_queryset(self):
        department = department_param(
            self.request.query_params.get("department"), self.request.user
        )
        flags = Flag.objects.filter(department=department)
        match self.request.query_params.get("open"):
            case None:
                return flags
            case "true":
                return flags.filter(resolved_at__isnull=True)
            case "false":
                return flags.filter(resolved_at__isnull=False)
        raise serializers.ValidationError({"open": "Use true or false."})


class ResolveFlagView(ApiViewMixin, APIView):
    def post(self, request, flag_id):
        version = (
            request.data.get("version") if isinstance(request.data, dict) else None
        )
        if type(version) is not int or version < 1:
            raise serializers.ValidationError({"version": "A version is required."})
        return Response(resolve_flag(flag_id, version, request.user))
