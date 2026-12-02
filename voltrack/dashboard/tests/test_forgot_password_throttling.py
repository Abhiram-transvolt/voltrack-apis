"""Forgot-password flow: rate limiting on reset requests and OTP-guess attempts.

Added after a local security pass found this endpoint had no limiter at all --
unlike /login/, which requires a CAPTCHA, these views could be hit as fast as
a script could send requests, enabling email-bombing a real address and, since
a 6-digit OTP is only ~1,000,000 possibilities, brute-forcing it inside its
10-minute validity window.
"""
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from dashboard.views import AuthViews


def _ok_send(*a, **k):
    return {"success": True}


class ForgotPasswordRequestThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(
            username="reset-target", email="victim@example.com", password="whatever123"
        )

    def _post(self, email, ip="10.0.0.1"):
        return self.client.post(
            reverse("dashboard:forgot_password_request"),
            {"email": email},
            REMOTE_ADDR=ip,
        )

    @mock.patch("dashboard.views.AuthViews.cns_email_service.send_password_reset_otp", side_effect=_ok_send)
    def test_email_is_locked_out_after_the_limit(self, mock_send):
        for _ in range(AuthViews.RESET_REQUEST_EMAIL_LIMIT):
            self._post("victim@example.com")
        self.assertEqual(mock_send.call_count, AuthViews.RESET_REQUEST_EMAIL_LIMIT)

        # One more, from a different IP so the IP limit doesn't also kick in --
        # isolates that this block is the email limit, not the IP limit.
        resp = self._post("victim@example.com", ip="10.0.0.2")
        self.assertEqual(mock_send.call_count, AuthViews.RESET_REQUEST_EMAIL_LIMIT)
        self.assertContains(resp, "Too many password reset requests")

    @mock.patch("dashboard.views.AuthViews.cns_email_service.send_password_reset_otp", side_effect=_ok_send)
    def test_unknown_email_still_counts_against_the_limit(self, mock_send):
        # The "account doesn't exist" branch never calls the email service, but
        # must still be throttled -- otherwise it's an unlimited email-probe.
        for _ in range(AuthViews.RESET_REQUEST_EMAIL_LIMIT):
            self._post("no-such-user@example.com")
        resp = self._post("no-such-user@example.com")
        self.assertContains(resp, "Too many password reset requests")
        mock_send.assert_not_called()

    @mock.patch("dashboard.views.AuthViews.cns_email_service.send_password_reset_otp", side_effect=_ok_send)
    def test_ip_is_locked_out_after_the_limit_across_different_emails(self, mock_send):
        # A different, unique email per request so none of them individually
        # crosses the (lower) per-email limit -- isolates the IP limit alone.
        same_ip = "10.0.0.9"
        for i in range(AuthViews.RESET_REQUEST_IP_LIMIT):
            self._post(f"probe-{i}@example.com", ip=same_ip)

        resp = self._post("probe-last@example.com", ip=same_ip)
        self.assertContains(resp, "Too many password reset requests")

        # A fresh IP is unaffected by the first IP's lockout.
        resp2 = self._post("probe-fresh-ip@example.com", ip="10.0.0.42")
        self.assertNotContains(resp2, "Too many password reset requests")


class ForgotPasswordVerifyThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.email = "victim@example.com"
        self.user = User.objects.create_user(
            username="reset-target", email=self.email, password="originalpass123"
        )
        session = self.client.session
        session["reset_email"] = self.email
        session.save()
        cache.set(f"password_reset_otp_{self.email}", "123456", 600)

    def _verify(self, otp, new_password="newpassword123"):
        return self.client.post(
            reverse("dashboard:forgot_password_verify"),
            {"otp": otp, "new_password": new_password, "confirm_password": new_password},
        )

    def test_correct_otp_still_resets_password(self):
        resp = self._verify("123456")
        self.assertRedirects(resp, reverse("dashboard:login"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("newpassword123"))

    def test_otp_is_burned_after_the_wrong_attempt_limit(self):
        for _ in range(AuthViews.OTP_VERIFY_ATTEMPT_LIMIT - 1):
            resp = self._verify("000000")
            self.assertContains(resp, "Invalid OTP")

        # The limit-th wrong guess burns the OTP and bounces back to the request page.
        resp = self._verify("000000")
        self.assertRedirects(resp, reverse("dashboard:forgot_password_request"))
        self.assertIsNone(cache.get(f"password_reset_otp_{self.email}"))

        # The real OTP no longer works even though it was never guessed correctly.
        session = self.client.session
        session["reset_email"] = self.email
        session.save()
        cache.set(f"password_reset_otp_{self.email}", "123456", 600)
        resp = self._verify("123456")
        # New OTP was (re)seeded above, so this should succeed -- confirms the
        # lockout is per attempt-window, not a permanent ban on the address.
        self.assertRedirects(resp, reverse("dashboard:login"))

    def test_wrong_attempt_counter_resets_after_requesting_a_new_otp(self):
        for _ in range(AuthViews.OTP_VERIFY_ATTEMPT_LIMIT - 1):
            self._verify("000000")
        # Issuing a fresh OTP (what AuthViews.forgot_password_request does)
        # clears the old attempt counter so a new code gets a full allowance.
        AuthViews._clear_otp_attempts(self.email)
        cache.set(f"password_reset_otp_{self.email}", "654321", 600)
        for _ in range(AuthViews.OTP_VERIFY_ATTEMPT_LIMIT - 1):
            resp = self._verify("000000")
            self.assertContains(resp, "Invalid OTP")
        resp = self._verify("654321")
        self.assertRedirects(resp, reverse("dashboard:login"))
