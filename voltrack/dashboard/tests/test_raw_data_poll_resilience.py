"""A transient error (502 / read timeout) on one status poll must not fail the export job."""

from unittest.mock import patch

from django.test import SimpleTestCase

from dashboard.services import raw_data_service as rds


def _err(code):
    return rds.RawDataAPIError("boom", status_code=code)


class PollResilienceTests(SimpleTestCase):
    def _run(self, side_effect):
        with patch.object(rds, "get_export_status", side_effect=side_effect) as m:
            return m, rds.run_export("bms", None, job_id="j", sleep=lambda s: None)

    def test_502_and_timeout_then_success(self):
        ok = {"status": "SUCCEEDED", "download_urls": []}
        m, out = self._run([_err(502), _err(None), {"status": "RUNNING"}, ok])
        self.assertEqual(out, ok)
        self.assertEqual(m.call_count, 4)

    def test_persistent_502_eventually_raises(self):
        with patch.object(rds, "get_export_status", side_effect=lambda *a: (_ for _ in ()).throw(_err(502))) as m:
            with self.assertRaises(rds.RawDataAPIError):
                rds.run_export("bms", None, job_id="j", sleep=lambda s: None)
        self.assertEqual(m.call_count, rds.POLL_MAX_TRANSIENT_ERRORS + 1)

    def test_non_transient_error_raises_immediately(self):
        with patch.object(rds, "get_export_status", side_effect=_err(401)) as m:
            with self.assertRaises(rds.RawDataAPIError):
                rds.run_export("bms", None, job_id="j", sleep=lambda s: None)
        self.assertEqual(m.call_count, 1)

    def test_429_is_retried(self):
        ok = {"status": "SUCCEEDED", "download_urls": []}
        m, out = self._run([_err(429), ok])
        self.assertEqual(out, ok)

    def test_error_count_resets_after_a_success(self):
        n = rds.POLL_MAX_TRANSIENT_ERRORS
        ok = {"status": "SUCCEEDED", "download_urls": []}
        seq = [_err(502)] * n + [{"status": "RUNNING"}] + [_err(502)] * n + [ok]
        m, out = self._run(seq)
        self.assertEqual(out, ok)

    def test_deadline_reached_while_retrying_raises(self):
        with patch.object(rds, "get_export_status", side_effect=_err(502)) as m:
            with self.assertRaises(rds.RawDataAPIError):
                rds.run_export("bms", None, job_id="j", total_timeout=0, sleep=lambda s: None)
        self.assertEqual(m.call_count, 1)
