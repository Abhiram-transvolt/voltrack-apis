"""Login request-rate limit: per client IP, fails open, honours the proxy's last X-Forwarded-For."""
from django.core.cache import cache
from django.test import Client, TestCase, override_settings


@override_settings(LOGIN_PAGE_RATE_LIMIT=5, LOGIN_SUBMIT_RATE_LIMIT=3, LOGIN_RATE_WINDOW_SECONDS=60)
class LoginRateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()

    def test_requests_under_the_limit_are_served(self):
        for _ in range(5):
            self.assertEqual(self.client.get("/login/").status_code, 200)

    def test_requests_over_the_limit_get_429_with_retry_after(self):
        for _ in range(5):
            self.client.get("/login/")
        response = self.client.get("/login/")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "60")

    def test_form_submissions_have_a_stricter_limit(self):
        statuses = [self.client.post("/login/", {"username": "x", "password": "y"}).status_code for _ in range(5)]
        self.assertEqual(statuses[3:], [429, 429])
        self.assertNotIn(429, statuses[:3])

    def test_each_client_ip_has_its_own_allowance(self):
        for _ in range(6):
            self.client.get("/login/", HTTP_X_FORWARDED_FOR="10.0.0.9, 203.0.113.1")
        self.assertEqual(self.client.get("/login/", HTTP_X_FORWARDED_FOR="10.0.0.9, 203.0.113.1").status_code, 429)
        self.assertEqual(self.client.get("/login/", HTTP_X_FORWARDED_FOR="10.0.0.9, 203.0.113.2").status_code, 200)

    def test_a_forged_forwarded_header_does_not_buy_a_fresh_allowance(self):
        # Only the LAST entry (added by the proxy) is trusted, so changing the first one changes nothing.
        for i in range(6):
            self.client.get("/login/", HTTP_X_FORWARDED_FOR=f"forged-{i}, 203.0.113.50")
        response = self.client.get("/login/", HTTP_X_FORWARDED_FOR="forged-new, 203.0.113.50")
        self.assertEqual(response.status_code, 429)

    def test_a_cache_outage_does_not_block_login(self):
        from unittest import mock
        with mock.patch("dashboard.views.AuthViews.cache.add", side_effect=ConnectionError("redis down")):
            self.assertEqual(self.client.get("/login/").status_code, 200)
