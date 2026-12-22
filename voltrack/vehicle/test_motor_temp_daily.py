from importlib import import_module
from unittest import mock

from django.contrib.auth.models import User
from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

from dashboard import spv_registry as reg

view = import_module("vehicle.views.vehicle_motor_temp_vs_time")

ROWS = {"data": [
    {"registration_number": "OD19AE3715", "timestamp": "2026-12-21 15:22:33.000", "dt": "2026-12-21", "max_motor_temperature": 24.0},
    {"registration_number": "OD19AE3715", "timestamp": "2026-12-20 14:15:45.000", "dt": "2026-12-20", "max_motor_temperature": 29.0},
    {"registration_number": "OTHER", "timestamp": "2026-12-21 10:00:00.000", "dt": "2026-12-21", "max_motor_temperature": 99.0},
]}


NO_RBAC = [m for m in settings.MIDDLEWARE if not m.endswith("ProjectRBACMiddleware")]


@override_settings(MIDDLEWARE=NO_RBAC)
class DailyMotorTemperatureTests(TestCase):
    def test_only_jindal_uses_the_daily_service(self):
        self.assertEqual({k for k, c in reg.SPV_REGISTRY.items() if c.motor_temp_daily}, {"JINDAL_STEEL_CEMENT"})

    def _call(self, project):
        user = User.objects.create_superuser("boss", "b@example.com", "x")
        self.client.force_login(user)
        session = self.client.session
        session["selected_project"] = project
        session.save()
        reply = mock.Mock(status_code=200, json=mock.Mock(return_value=ROWS), raise_for_status=mock.Mock())
        with mock.patch.object(view.requests, "get", return_value=reply) as get, \
                mock.patch.object(view, "fetch_mcu_raw_parsed", return_value={"data": []}) as raw:
            response = self.client.get(reverse("vehicle:motor_temp_vs_time_api"),
                                       {"registration_number": "od19ae3715", "date": "2026-12-22"}, follow=True)
        return response, get, raw

    def test_jindal_plots_the_daily_maximum_of_that_vehicle_only(self):
        response, get, raw = self._call("JINDAL_STEEL_CEMENT")
        data = response.json()
        self.assertEqual(data["chart_motor_temperature"], [29.0, 24.0])       # oldest first, other vehicle left out
        self.assertEqual(data["stats"]["max_temp"], 29.0)
        self.assertTrue(get.call_args.args[0].endswith("/analytics/motor-temperature"))
        self.assertEqual(get.call_args.kwargs["params"]["start_date"], "2026-12-09")
        raw.assert_not_called()

    def test_other_projects_still_use_the_raw_readings(self):
        _, get, raw = self._call("MBMT")
        raw.assert_called_once()
        get.assert_not_called()
