from unittest import mock

from voltrack import health

from django.test import SimpleTestCase


class HealthEndpointTests(SimpleTestCase):
    databases = {"default"}

    def setUp(self):
        health._last_result.update(at=0.0, checks=None)  # each test starts without a cached answer

    def test_repeated_probes_reuse_the_last_result(self):
        with mock.patch("voltrack.health._check_database") as db:
            self.client.get("/health/ready/")
            self.client.get("/health/ready/")
        self.assertEqual(db.call_count, 1)

    def test_probe_does_not_queue_behind_hung_checks(self):
        busy = [health._slots.acquire(blocking=False) for _ in range(health.MAX_INFLIGHT_CHECKS)]
        try:
            with mock.patch("voltrack.health._check_database") as db:
                response = self.client.get("/health/ready/")
            self.assertEqual(response.status_code, 503)
            db.assert_not_called()
        finally:
            for ok in busy:
                if ok:
                    health._slots.release()

    def test_live_needs_no_login_and_no_dependencies(self):
        with mock.patch("voltrack.health._check_database", side_effect=AssertionError("must not run")):
            response = self.client.get("/health/live/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_ready_is_ok_when_database_and_cache_work(self):
        response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["checks"], {"database": "ok", "redis": "ok"})

    def test_ready_is_503_when_the_database_is_down(self):
        with mock.patch("voltrack.health._check_database", side_effect=RuntimeError("db down")):
            response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["checks"]["database"], "fail")
        self.assertNotIn("db down", response.content.decode())  # no error detail leaks out

    def test_ready_stays_200_but_degraded_when_only_redis_is_down(self):
        with mock.patch("voltrack.health._check_redis", side_effect=RuntimeError("redis down")):
            response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "degraded")

    def test_strict_mode_turns_a_redis_outage_into_503(self):
        with mock.patch("voltrack.health._check_redis", side_effect=RuntimeError("redis down")):
            response = self.client.get("/health/ready/?strict=1")
        self.assertEqual(response.status_code, 503)

    def test_a_hung_dependency_is_reported_as_a_failure(self):
        with mock.patch("voltrack.health.CHECK_TIMEOUT_SECONDS", 0.2), \
                mock.patch("voltrack.health._check_database", side_effect=lambda: __import__("time").sleep(1)):
            response = self.client.get("/health/ready/")
        self.assertEqual(response.status_code, 503)

    def test_unlisted_paths_and_post_are_left_alone(self):
        self.assertEqual(self.client.post("/health/live/").status_code, 404)
