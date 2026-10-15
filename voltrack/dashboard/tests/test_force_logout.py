from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from dashboard.services.rbacService import RBACService
from dashboard.services.session_service import force_logout_users

ISOLATED_CACHE = override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "force-logout-tests"}}
)


@ISOLATED_CACHE
class ForceLogoutTests(TestCase):
    def setUp(self):
        cache.clear()
        self.victim = User.objects.create_user(username="victim", password="x")
        self.other = User.objects.create_user(username="other", password="x")
        self.victim_client, self.other_client = Client(), Client()
        self.victim_client.force_login(self.victim)
        self.other_client.force_login(self.other)

    def test_only_the_chosen_users_sessions_end(self):
        cache.set(f"user_session:{self.victim.id}", "abc")
        cache.set(f"rbac:ctx:{self.victim.id}", {"state": "ok"})
        ended = force_logout_users([self.victim.id])
        self.assertEqual(ended, 1)
        self.assertNotIn("_auth_user_id", self.victim_client.session)
        self.assertEqual(self.other_client.session["_auth_user_id"], str(self.other.id))
        self.assertIsNone(cache.get(f"user_session:{self.victim.id}"))
        self.assertIsNone(cache.get(f"rbac:ctx:{self.victim.id}"))

    def test_admin_action_logs_the_user_out(self):
        admin_user = User.objects.create_superuser("boss", "b@x.com", "x")
        c = Client()
        c.force_login(admin_user)
        resp = c.post(reverse("admin:auth_user_changelist"), {
            "action": "force_logout_selected", "_selected_action": [self.victim.id],
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Logged out 1 user(s)")
        self.assertNotIn("_auth_user_id", self.victim_client.session)
        self.assertIn("_auth_user_id", self.other_client.session)
