from datetime import date

from django.test import SimpleTestCase

from dashboard.services import raw_data_service as rds

TODAY = date(2026, 10, 28)


def _params(start, end):
    return rds.ExportParams(vendor="intangles", spv="ultratech", start_date=start, end_date=end)


class RawDataDateRuleTests(SimpleTestCase):
    def _errors(self, start, end):
        try:
            _params(start, end).validate(today=TODAY)
        except rds.RawDataValidationError as exc:
            return str(exc)
        return ""

    def test_yesterday_alone_is_allowed(self):
        self.assertEqual(self._errors("2026-10-27", "2026-10-27"), "")

    def test_two_days_ending_yesterday_is_allowed(self):
        self.assertEqual(self._errors("2026-10-26", "2026-10-27"), "")

    def test_three_days_is_rejected(self):
        self.assertIn("span must be <= 2 days", self._errors("2026-10-25", "2026-10-27"))

    def test_today_and_future_end_dates_are_rejected(self):
        self.assertIn("yesterday or earlier", self._errors("2026-10-27", "2026-10-28"))
        self.assertIn("yesterday or earlier", self._errors("2026-10-27", "2026-10-30"))

    def test_lookback_limit_still_applies(self):
        self.assertIn("within the last 90 days", self._errors("2026-07-01", "2026-07-02"))
