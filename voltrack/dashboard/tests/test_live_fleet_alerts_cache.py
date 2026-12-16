"""Live fleet alerts: slow upstream calls are cached, 24-hour calls run side by side, stale answers are flagged."""
import importlib
import json
import threading
import time
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import RequestFactory, TestCase

from dashboard.services import live_obd_service, swr_cache
# `dashboard.views.live_fleet_alerts` is the view FUNCTION (it shadows the module), so load the module by name.
lfa = importlib.import_module("dashboard.views.live_fleet_alerts")


class ObdSnapshotTests(TestCase):
    def setUp(self):
        cache.clear()
        patcher = mock.patch.object(swr_cache, "_spawn", side_effect=lambda fn: fn())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_many_polls_make_one_upstream_call_while_fresh(self):
        with mock.patch.object(live_obd_service, "_fetch_latest_points_obd_upstream",
                               return_value={"MH01": {"soc": 50}}) as upstream:
            for _ in range(10):
                live_obd_service.fetch_latest_points_obd("intangles", "ULTRATECH")
        self.assertEqual(upstream.call_count, 1)

    def test_an_expired_snapshot_is_served_at_once_then_refreshed(self):
        with mock.patch.object(live_obd_service, "_fetch_latest_points_obd_upstream",
                               side_effect=[{"MH01": {"soc": 50}}, {"MH01": {"soc": 40}}]):
            live_obd_service.fetch_latest_points_obd("intangles", "ULTRATECH")
            key = "live_obd_snapshot_intangles_ULTRATECH"
            entry = cache.get(key)
            entry["at"] -= live_obd_service.RAW_TTL_SECONDS + 30
            cache.set(key, entry, 1800)
            box = swr_cache.begin_tracking()
            served = live_obd_service.fetch_latest_points_obd("intangles", "ULTRATECH")
            self.assertEqual(served["MH01"]["soc"], 50)  # the previous snapshot, no waiting
            self.assertTrue(box)
            self.assertEqual(
                live_obd_service.fetch_latest_points_obd("intangles", "ULTRATECH")["MH01"]["soc"], 40)

    def test_upstream_outage_serves_the_last_snapshot(self):
        import requests
        with mock.patch.object(live_obd_service, "_fetch_latest_points_obd_upstream",
                               side_effect=[{"MH01": {"soc": 50}}, requests.exceptions.ReadTimeout("slow")]):
            live_obd_service.fetch_latest_points_obd("intangles", "ULTRATECH")
            key = "live_obd_snapshot_intangles_ULTRATECH"
            entry = cache.get(key)
            entry["at"] -= live_obd_service.MAX_STALE_SECONDS + 60  # too old to serve as live
            cache.set(key, entry, 1800)
            self.assertEqual(
                live_obd_service.fetch_latest_points_obd("intangles", "ULTRATECH")["MH01"]["soc"], 50)


class TwentyFourHourTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_the_five_calls_run_side_by_side_and_are_cached(self):
        running, peak, lock = 0, 0, threading.Lock()

        def slow(spv, vendor, rule, metric, threshold=None, critical_at=None):
            nonlocal running, peak
            with lock:
                running += 1
                peak = max(peak, running)
            time.sleep(0.3)
            with lock:
                running -= 1
            return {"available": True, "vehicles": [], "snapshot": [], "count": 0}

        with mock.patch.object(lfa, "_livealerts_24h_uncached", side_effect=slow) as upstream:
            started = time.monotonic()
            lfa._build_obd("24h", "ULTRATECH", "intangles")
            first = time.monotonic() - started
            lfa._build_obd("24h", "ULTRATECH", "intangles")  # served from cache
        self.assertEqual(upstream.call_count, 5)
        self.assertGreaterEqual(peak, 4, "the five upstream calls should overlap")
        self.assertLess(first, 1.0, "five 0.3 s calls in parallel, not in a row (1.5 s)")

    def test_dtc_events_are_cached(self):
        with mock.patch.object(lfa, "_fetch_dtc_alerts_uncached",
                               return_value={"available": True, "vehicles": [], "snapshot": [], "count": 0}) as upstream:
            for _ in range(5):
                lfa._fetch_dtc_alerts("ULTRATECH", "intangles", 1)
        self.assertEqual(upstream.call_count, 1)


class ApiStaleFlagTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("lfa-user", password="x")

    def _call(self, **params):
        request = RequestFactory().get("/live-fleet-alerts/api/", params)
        request.user = self.user
        request.session = {"selected_project": "ULTRATECH"}
        return json.loads(lfa.live_fleet_alerts_api(request).content)

    def test_response_says_whether_it_was_served_stale(self):
        def fake_obd(mode, spv, vendor):
            swr_cache._note_stale()
            return {"temp": {"available": True, "vehicles": [], "snapshot": [], "count": 0}}

        with mock.patch.object(lfa, "_build_obd", side_effect=fake_obd):
            self.assertTrue(self._call(source="obd")["stale"])
        with mock.patch.object(lfa, "_build_obd", return_value={"temp": {}}):
            self.assertFalse(self._call(source="obd")["stale"])
