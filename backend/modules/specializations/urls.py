from rest_framework.routers import SimpleRouter

from .api import SpecializationViewSet

router = SimpleRouter(trailing_slash=False)
router.register("specializations", SpecializationViewSet, basename="specializations")
urlpatterns = router.urls
