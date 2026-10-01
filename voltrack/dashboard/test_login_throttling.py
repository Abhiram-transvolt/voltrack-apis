"""
Login throttling: 5 wrong-password attempts for the same username lock that
username out of login for 10 minutes; once the lockout expires, a fresh 5
tries are allowed (not a shrinking allowance). A successful login clears any
partial failure count.
"""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase

from dashboard.views.AuthViews import (
    LOGIN_FAILURE_LIMIT,
    _login_lockout_remaining_seconds,
    _login_throttle_keys,
)


class LoginThrottlingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="throttle-tester", password="correct-horse-battery")
        self.client = Client()
        cache.clear()

    def _post_login(self, username, password):
        with patch("dashboard.views.AuthViews.LoginCaptchaForm.is_valid", return_value=True):
            return self.client.post(
                "/login/", {"username": username, "password": password}, follow=True,
            )

    def _messages(self, response):
        return [str(m) for m in response.context["messages"]]

    def test_under_the_limit_still_shows_generic_invalid_message(self):
        for _ in range(LOGIN_FAILURE_LIMIT - 1):
            response = self._post_login("throttle-tester", "wrong")
        self.assertIn(
            "Invalid username or password. Please try again.", self._messages(response)
        )
        self.assertEqual(_login_lockout_remaining_seconds("throttle-tester"), 0)

    def test_reaching_the_limit_locks_the_account_out(self):
        for _ in range(LOGIN_FAILURE_LIMIT):
            response = self._post_login("throttle-tester", "wrong")

        self.assertGreater(_login_lockout_remaining_seconds("throttle-tester"), 0)
        self.assertTrue(
            any("Too many failed login attempts" in m for m in self._messages(response))
        )

    def test_correct_password_is_rejected_during_an_active_lockout(self):
        for _ in range(LOGIN_FAILURE_LIMIT):
            self._post_login("throttle-tester", "wrong")

        # Even the RIGHT password must not log in while locked out.
        response = self._post_login("throttle-tester", "correct-horse-battery")
        self.assertTrue(
            any("Too many failed login attempts" in m for m in self._messages(response))
        )
        self.assertFalse(response.context["user"].is_authenticated)

    def test_lockout_is_scoped_to_one_username(self):
        other = User.objects.create_user(username="innocent-bystander", password="pw12345678")
        for _ in range(LOGIN_FAILURE_LIMIT):
            self._post_login("throttle-tester", "wrong")

        self.assertEqual(_login_lockout_remaining_seconds("innocent-bystander"), 0)
        response = self._post_login("innocent-bystander", "pw12345678")
        self.assertTrue(response.context["user"].is_authenticated)

    def test_lockout_is_case_insensitive_on_username(self):
        for _ in range(LOGIN_FAILURE_LIMIT):
            self._post_login("throttle-tester", "wrong")

        self.assertGreater(_login_lockout_remaining_seconds("THROTTLE-TESTER"), 0)

    def test_fresh_five_tries_allowed_once_the_lockout_expires(self):
        for _ in range(LOGIN_FAILURE_LIMIT):
            self._post_login("throttle-tester", "wrong")
        self.assertGreater(_login_lockout_remaining_seconds("throttle-tester"), 0)

        # Simulate the lockout TTL expiring (backend eviction) without
        # sleeping 10 real minutes.
        _, locked_key = _login_throttle_keys("throttle-tester")
        cache.delete(locked_key)
        self.assertEqual(_login_lockout_remaining_seconds("throttle-tester"), 0)

        # One wrong attempt right after expiry must NOT re-lock immediately
        # -- it's a fresh count, not a leftover one sitting at the limit.
        response = self._post_login("throttle-tester", "still-wrong")
        self.assertEqual(_login_lockout_remaining_seconds("throttle-tester"), 0)
        self.assertIn(
            "Invalid username or password. Please try again.", self._messages(response)
        )

        # The correct password now logs in normally.
        response = self._post_login("throttle-tester", "correct-horse-battery")
        self.assertTrue(response.context["user"].is_authenticated)

    def test_successful_login_clears_a_partial_failure_count(self):
        for _ in range(LOGIN_FAILURE_LIMIT - 1):
            self._post_login("throttle-tester", "wrong")

        response = self._post_login("throttle-tester", "correct-horse-battery")
        self.assertTrue(response.context["user"].is_authenticated)

        fail_key, _ = _login_throttle_keys("throttle-tester")
        self.assertIsNone(cache.get(fail_key))
