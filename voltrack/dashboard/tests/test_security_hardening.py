"""Regression tests for the security-scan fixes (OTP randomness, CSP directives, cookie flags)."""
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase

from dashboard.services.otpservice import OTPService
from dashboard.views import utils as view_utils


class OtpGenerationTests(SimpleTestCase):
    def test_otps_are_numeric_with_requested_length(self):
        self.assertRegex(OTPService.generate_otp(), r"^\d{6}$")
        self.assertRegex(OTPService.generate_otp(8), r"^\d{8}$")
        self.assertRegex(view_utils.generate_otp(), r"^\d{6}$")

    def test_otps_come_from_secrets_not_random(self):
        with mock.patch("secrets.choice", return_value="7") as pick:
            self.assertEqual(OTPService.generate_otp(), "777777")
            self.assertEqual(pick.call_count, 6)


class SecuritySettingsTests(SimpleTestCase):
    def test_csp_defines_directives_with_no_fallback(self):
        d = settings.CONTENT_SECURITY_POLICY["DIRECTIVES"]
        self.assertEqual(d["base-uri"], ["'self'"])
        self.assertEqual(d["object-src"], ["'none'"])
        self.assertIn("'self'", d["form-action"])

    def test_session_cookie_is_http_only(self):
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)

    def test_twins_tls_verification_defaults_on(self):
        self.assertTrue(getattr(settings, "TWINS_API_VERIFY_SSL", True))
