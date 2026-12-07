from types import SimpleNamespace
from unittest import mock

from django.test import RequestFactory, SimpleTestCase

from dashboard.services import project_access as pa


def _request(spv=None, session_project="MBMT", superuser=False):
    request = RequestFactory().get("/x/", {"spv": spv} if spv is not None else {})
    request.session = {"selected_project": session_project}
    request.user = SimpleNamespace(is_superuser=superuser, is_authenticated=True, username="u")
    return request


class ProjectOverrideGuardTests(SimpleTestCase):
    def test_no_override_or_own_project_needs_no_rbac_check(self):
        with mock.patch.object(pa.RBACService, "can_access_project_url") as check:
            self.assertTrue(pa.may_use_project_override(_request()))
            self.assertTrue(pa.may_use_project_override(_request(spv="mbmt")))
            self.assertTrue(pa.may_use_project_override(_request(spv="  ")))
        check.assert_not_called()

    def test_another_project_needs_access(self):
        with mock.patch.object(pa.RBACService, "can_access_project_url", return_value=True):
            self.assertTrue(pa.may_use_project_override(_request(spv="NAGPUR")))
        with mock.patch.object(pa.RBACService, "can_access_project_url", return_value=False):
            self.assertFalse(pa.may_use_project_override(_request(spv="NAGPUR")))

    def test_superusers_may_use_any_project(self):
        with mock.patch.object(pa.RBACService, "can_access_project_url", return_value=False):
            self.assertTrue(pa.may_use_project_override(_request(spv="NAGPUR", superuser=True)))

    def test_the_decorator_answers_403_without_calling_the_view(self):
        called = []

        @pa.spv_override_allowed
        def view(request):
            called.append(1)

        with mock.patch.object(pa.RBACService, "can_access_project_url", return_value=False):
            response = view(_request(spv="NAGPUR"))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(called, [])

    def test_every_view_that_reads_spv_is_guarded(self):
        import importlib
        for module, names in (
            ("dashboard.views.vehicle_dashboard", ["vehicle_dashboard_live_api", "vehicle_dashboard_extras_api",
             "vehicle_dashboard_cell_imbal_api", "vehicle_dashboard_search_api",
             "vehicle_dashboard_alerts_summary_api", "vehicle_dashboard_dtc_summary_api"]),
            ("dashboard.views.live_fleet_alerts", ["live_fleet_alerts_api"]),
            ("battery.views.battery_health_overview", ["vehicle_soh_history_api"]),
            ("globaltracker.views", ["twins_api_proxy"]),
        ):
            mod = importlib.import_module(module)
            for name in names:
                fn = getattr(mod, name)
                with mock.patch.object(pa.RBACService, "can_access_project_url", return_value=False):
                    response = fn(_request(spv="NAGPUR"))
                self.assertEqual(response.status_code, 403, f"{module}.{name}")
