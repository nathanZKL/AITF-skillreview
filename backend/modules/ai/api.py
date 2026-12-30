from rest_framework.exceptions import ValidationError
from rest_framework.mixins import ListModelMixin
from rest_framework.viewsets import GenericViewSet

from aitf.api import ApiViewMixin, Pagination
from modules.identity.services import scope

from .models import Suggestion
from .suggestions import as_dict


class SuggestionViewSet(ApiViewMixin, ListModelMixin, GenericViewSet):
    pagination_class = Pagination

    def get_queryset(self):
        return scope(Suggestion.objects.all(), self.request.user)

    def list(self, request):
        item_type = request.query_params.get("item_type")
        item_id = request.query_params.get("item_id")
        if not item_type or not item_id:
            raise ValidationError("item_type and item_id are required.")
        rows = (
            self.get_queryset()
            .filter(item_type=item_type, item_id=item_id)
            .select_related("created_by", "resolved_by")
            .order_by("-id")
        )
        page = self.paginate_queryset(rows)
        return self.get_paginated_response([as_dict(row) for row in page])
