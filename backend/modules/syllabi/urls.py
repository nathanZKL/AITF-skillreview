from rest_framework.routers import SimpleRouter

from .api import CourseViewSet, SyllabusViewSet

router = SimpleRouter(trailing_slash=False)
router.register("syllabi", SyllabusViewSet, basename="syllabi")
router.register("courses", CourseViewSet, basename="courses")
urlpatterns = router.urls
