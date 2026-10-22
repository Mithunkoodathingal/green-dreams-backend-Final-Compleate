from rest_framework.routers import DefaultRouter

from .views import PanchayathViewSet, WardViewSet

router = DefaultRouter(trailing_slash=True)
router.include_root_view = False
router.register("panchayaths", PanchayathViewSet, basename="panchayath")
router.register("wards", WardViewSet, basename="ward")
urlpatterns = router.urls
