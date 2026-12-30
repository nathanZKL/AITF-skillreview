from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from aitf.api import ApiViewMixin, Pagination
from modules.identity.services import scope

from .models import Job
from .serializers import JobSerializer
from .services import cancel as cancel_job


class JobViewSet(ApiViewMixin, ReadOnlyModelViewSet):
    serializer_class = JobSerializer
    pagination_class = Pagination

    def get_queryset(self):
        return scope(Job.objects.all(), self.request.user)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        job = cancel_job(pk, request.user)
        return Response(self.get_serializer(job).data)
