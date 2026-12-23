from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from dashboard.models import Vehicle

NO_RBAC = [m for m in settings.MIDDLEWARE if not m.endswith("ProjectRBACMiddleware")]
URL = "/ultratech/api/vehicle-other-projects/"
CAN = "dashboard.services.rbacService.RBACService.can_access_project_url"


@override_settings(MIDDLEWARE=NO_RBAC)
class OtherProjectsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("op_user", password="x")
        self.client.force_login(self.user)
        Vehicle.objects.create(registration_number="MH12AB0001", project_name="NAGPUR")
        Vehicle.objects.create(registration_number="MH12AB0002", project_name="ULTRATECH")

    def get(self, number, allowed=lambda user, code: True):
        with mock.patch(CAN, side_effect=allowed):
            return self.client.get(URL, {"registration_number": number}, follow=True).json()

    def test_a_vehicle_of_another_accessible_project_is_offered(self):
        body = self.get("mh12ab0001")
        self.assertEqual([p["project"] for p in body["projects"]], ["NAGPUR"])
        self.assertEqual(body["projects"][0]["slug"], "nagpur")

    def test_projects_without_access_are_never_revealed(self):
        self.assertEqual(self.get("MH12AB0001", allowed=lambda user, code: False)["projects"], [])

    def test_the_current_project_is_not_offered(self):
        self.assertEqual(self.get("MH12AB0002")["projects"], [])

    def test_unknown_vehicle_returns_nothing(self):
        self.assertEqual(self.get("ZZ00ZZ0000")["projects"], [])

    def test_anonymous_users_are_sent_to_sign_in(self):
        self.client.logout()
        response = self.client.get(URL, {"registration_number": "MH12AB0001"})
        self.assertIn(response.status_code, (302, 401))
