from netbox.api.routers import NetBoxRouter

from netbox_compare.api.views import (
    CommandRunViewSet,
    CommandTemplateViewSet,
    ComparisonPolicyViewSet,
    ComparisonRunViewSet,
    ComparisonScheduleViewSet,
    ComparisonViewSet,
)

router = NetBoxRouter()
router.register("policies", ComparisonPolicyViewSet)
router.register("schedules", ComparisonScheduleViewSet)
router.register("runs", ComparisonRunViewSet)
router.register("comparisons", ComparisonViewSet)
router.register("commands", CommandTemplateViewSet)
router.register("command-runs", CommandRunViewSet)
urlpatterns = router.urls
