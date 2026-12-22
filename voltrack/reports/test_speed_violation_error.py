from unittest import mock

import requests
from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

NO_RBAC = [m for m in settings.MIDDLEWARE if not m.endswith("ProjectRBACMiddleware")]


def _error(status, body):
    response = requests.Response()
    response.status_code = status
    response._content = body
    return requests.exceptions.HTTPError(response=response)


@override_settings(MIDDLEWARE=NO_RBAC)
class SpeedViolationErrorTests(TestCase):
    def _page(self, error):
        self.client.force_login(User.objects.create_superuser("boss", "b@example.com", "x"))
        session = self.client.session
        session["selected_project"] = "JINDAL_STEEL_CEMENT"
        session.save()
        with mock.patch("reports.views.speed_violation.fetch_speed_data", side_effect=error):
            return self.client.get(reverse("reports:speed_violation_report"), follow=True).context["error"]

    def test_a_vendor_the_api_does_not_support_is_said_plainly(self):
        message = self._page(_error(400, b'{"detail":"vendor \'qucev\' is not supported"}'))
        self.assertEqual(message, "Speed violation data is not available for Jindal Steel Cement yet.")

    def test_other_errors_show_the_real_status_not_unknown(self):
        message = self._page(_error(500, b"oops"))
        self.assertEqual(message, "API returned HTTP 500. Please check your filters.")
