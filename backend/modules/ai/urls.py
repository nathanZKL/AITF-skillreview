from rest_framework.routers import SimpleRouter

from .api import SuggestionViewSet

router = SimpleRouter(trailing_slash=False)
router.register("suggestions", SuggestionViewSet, basename="suggestions")
urlpatterns = router.urls
