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


class ResetClientIpTests(TestCase):
    """The app sits directly behind the shared ALB in every deployed
    environment (ALB -> ECS Fargate target, no other proxy in between), so
    REMOTE_ADDR alone is the ALB's own address, not the visitor's -- that
    would let any single reset request lock the endpoint for everyone. The
    real client IP is the LAST entry of X-Forwarded-For (the one the ALB
    itself appends); anything earlier in that header came from the client
    and must not be trusted.
    """

    factory_path = "dashboard:forgot_password_request"

    def _ip_for(self, **extra):
        request = type("R", (), {"META": extra})()
        return AuthViews._reset_client_ip(request)

    def test_uses_remote_addr_when_no_forwarded_header(self):
        self.assertEqual(self._ip_for(REMOTE_ADDR="10.0.0.5"), "10.0.0.5")

    def test_uses_the_last_forwarded_for_entry(self):
        # ALB format: "<client>, <anything a misbehaving client already sent>"
        # is never produced by the ALB itself -- the ALB appends to the end,
        # so the trustworthy entry is always the last one.
        self.assertEqual(
            self._ip_for(
                HTTP_X_FORWARDED_FOR="203.0.113.9, 10.0.1.23",
                REMOTE_ADDR="10.0.1.23",
            ),
            "10.0.1.23",
        )

    def test_a_spoofed_leading_entry_does_not_let_an_attacker_pick_their_own_ip(self):
        # An attacker who sends their own X-Forwarded-For can only ever
        # control everything except the last entry, since the ALB appends
        # the real source IP after whatever the client sent.
        attacker_claim = "1.2.3.4"
        real_ip = "198.51.100.7"
        self.assertNotEqual(
            self._ip_for(HTTP_X_FORWARDED_FOR=f"{attacker_claim}, {real_ip}"),
            attacker_claim,
        )

    @mock.patch("dashboard.views.AuthViews.cns_email_service.send_password_reset_otp", side_effect=_ok_send)
    def test_one_real_visitor_hammering_the_endpoint_is_still_caught(self, mock_send):
        # All of these share the same ALB (REMOTE_ADDR) *and* the same real
        # visitor IP in the trusted last X-Forwarded-For slot -- one attacker,
        # so the IP limit must still bite, same as it would with no ALB at all.
        cache.clear()
        for i in range(AuthViews.RESET_REQUEST_IP_LIMIT):
            self.client.post(
                reverse("dashboard:forgot_password_request"),
                {"email": f"probe-{i}@example.com"},
                HTTP_X_FORWARDED_FOR=f"attacker-supplied-{i}, 10.0.1.23",
                REMOTE_ADDR="10.0.1.23",
            )
        resp = self.client.post(
            reverse("dashboard:forgot_password_request"),
            {"email": "probe-last@example.com"},
            HTTP_X_FORWARDED_FOR="attacker-supplied-last, 10.0.1.23",
            REMOTE_ADDR="10.0.1.23",
        )
        self.assertContains(resp, "Too many password reset requests")

    @mock.patch("dashboard.views.AuthViews.cns_email_service.send_password_reset_otp", side_effect=_ok_send)
    def test_two_different_real_visitors_do_not_share_one_ip_bucket(self, mock_send):
        # Same ALB (REMOTE_ADDR) for both, but each has a distinct real IP in
        # the trusted last X-Forwarded-For slot -- this is the case the old
        # REMOTE_ADDR-only code got wrong, since it would have bucketed both
        # under the ALB's single address.
        cache.clear()
        for i in range(AuthViews.RESET_REQUEST_IP_LIMIT):
            self.client.post(
                reverse("dashboard:forgot_password_request"),
                {"email": f"probe-{i}@example.com"},
                HTTP_X_FORWARDED_FOR=f"10.0.1.23, 203.0.113.{i}",
                REMOTE_ADDR="10.0.1.23",
            )
        resp = self.client.post(
            reverse("dashboard:forgot_password_request"),
            {"email": "someone-else@example.com"},
            HTTP_X_FORWARDED_FOR="10.0.1.23, 203.0.113.200",
            REMOTE_ADDR="10.0.1.23",
        )
        self.assertNotContains(resp, "Too many password reset requests")


class WindowedCounterRaceTests(TestCase):
    """cache.incr raises ValueError if the key expires between the add-check
    and the incr call. Rare, but the throttle windows here are short enough
    (up to 10 minutes) that it isn't negligible, and an unhandled ValueError
    here would 500 the whole forgot-password page for the next visitor.
    """

    def setUp(self):
        cache.clear()

    def test_incr_recovers_if_the_key_vanished_in_between(self):
        key = "race_test_counter"
        cache.set(key, 1, 1)

        real_incr = cache.incr

        def flaky_incr(k, *a, **kw):
            cache.delete(k)  # simulate the key expiring right before incr runs
            return real_incr(k, *a, **kw)

        with mock.patch.object(cache, "incr", side_effect=flaky_incr):
            count = AuthViews._incr_windowed_counter(key)
        self.assertEqual(count, 1)  # recovered via the retry, not a 500
