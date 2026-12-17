from rest_framework.routers import SimpleRouter

from .api import RunViewSet

router = SimpleRouter(trailing_slash=False)
router.register("runs", RunViewSet, basename="runs")
urlpatterns = router.urls
