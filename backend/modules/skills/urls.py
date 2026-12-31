from rest_framework.routers import SimpleRouter

from .api import SkillViewSet
from .coverage_api import CoverageViewSet

router = SimpleRouter(trailing_slash=False)
router.register("skills", SkillViewSet, basename="skills")
router.register("coverage", CoverageViewSet, basename="coverage")
urlpatterns = router.urls
