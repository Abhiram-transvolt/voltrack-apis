from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TestCase, override_settings

from dashboard.models import GroupAccess, Project, UserProfile
from dashboard.views import AuthViews
from email_service.services.emailservice import cns_email_service

RECIPIENTS = ["divyansh.p@transvolt.in", "kashish.s@transvolt.in", "parth.d@transvolt.in"]


class NoAccessLoginAlertTests(TestCase):
    def setUp(self):
        cache.clear()

    def _callback(self, user):
        with mock.patch.object(
            AuthViews.microsoft_auth_service, "process_callback", return_value=(True, "ok", user)
        ), mock.patch.object(AuthViews, "session_login"), mock.patch.object(
            cns_email_service, "send_no_access_login_alert_async"
        ) as alert:
            self.client.get("/microsoft/callback/?code=abc", HTTP_USER_AGENT="TestBrowser/1.0")
        return alert

    def test_default_recipients_are_the_three_admins(self):
        from django.conf import settings

        self.assertEqual(settings.NO_ACCESS_LOGIN_ALERT_RECIPIENTS, RECIPIENTS)

    def test_alert_sent_for_user_without_access(self):
        user = User.objects.create_user("new@transvolt.in", email="new@transvolt.in")
        alert = self._callback(user)
        alert.assert_called_once()
        self.assertEqual(alert.call_args.args[0], user)
        self.assertTrue(alert.call_args.kwargs["is_first_login"])
        self.assertEqual(alert.call_args.kwargs["user_agent"], "TestBrowser/1.0")

    def test_alert_sent_once_a_day_per_user(self):
        user = User.objects.create_user("new@transvolt.in", email="new@transvolt.in")
        self.assertEqual(self._callback(user).call_count, 1)
        self.assertEqual(self._callback(user).call_count, 0)

    def test_no_alert_when_user_has_project_access(self):
        user = User.objects.create_user("ok@transvolt.in", email="ok@transvolt.in")
        group = Group.objects.create(name="Ops")
        access = GroupAccess.objects.create(group=group)
        access.projects.add(Project.objects.create(name="Alpha", is_active=True))
        UserProfile.objects.filter(user=user).update(group=group)
        self.assertEqual(self._callback(user).call_count, 0)

    def test_alert_failure_does_not_break_sign_in(self):
        user = User.objects.create_user("new@transvolt.in", email="new@transvolt.in")
        with mock.patch.object(
            AuthViews.microsoft_auth_service, "process_callback", return_value=(True, "ok", user)
        ), mock.patch.object(AuthViews, "session_login"), mock.patch.object(
            cns_email_service, "send_no_access_login_alert_async", side_effect=RuntimeError("boom")
        ):
            response = self.client.get("/microsoft/callback/?code=abc")
        self.assertEqual(response.status_code, 302)


class NoAccessAlertEmailTests(TestCase):
    def test_email_goes_to_all_three_with_user_details(self):
        user = User.objects.create_user(
            "a.b@transvolt.in", email="a.b@transvolt.in", first_name="Asha", last_name="<b>Bose</b>"
        )
        with mock.patch.object(cns_email_service, "access_key", "k"), override_settings(
            NO_ACCESS_LOGIN_ALERT_RECIPIENTS=RECIPIENTS
        ), mock.patch.object(
            cns_email_service, "_make_request", return_value={"success": True}
        ) as send:
            cns_email_service.send_no_access_login_alert(
                user, is_first_login=True, ip="1.2.3.4", user_agent="UA"
            )
        payload = send.call_args.args[0]
        self.assertEqual(payload["recipients"], RECIPIENTS)
        self.assertIn("a.b@transvolt.in", payload["content"])
        self.assertIn("Microsoft", payload["content"])
        self.assertIn("1.2.3.4", payload["content"])
        self.assertIn("First-time sign-in", payload["content"])
        self.assertNotIn("<b>Bose</b>", payload["content"])  # escaped
