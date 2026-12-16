from rest_framework.routers import SimpleRouter

from .api import SkillViewSet

router = SimpleRouter(trailing_slash=False)
router.register("skills", SkillViewSet, basename="skills")
urlpatterns = router.urls
