"""swr_cache: fresh answers, stale-while-refresh, one fetch at a time, fallback on failure."""
import threading
import time
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase

from dashboard.services import swr_cache


def _fetcher(values):
    """A fetch function that returns the next value each time and counts its calls."""
    calls = {"n": 0}
    it = iter(values)

    def fetch():
        calls["n"] += 1
        v = next(it)
        if isinstance(v, Exception):
            raise v
        return v

    return fetch, calls


class CachedFetchTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.run_inline = mock.patch.object(swr_cache, "_spawn", side_effect=lambda fn: fn())
        self.run_inline.start()
        self.addCleanup(self.run_inline.stop)
        self.kw = dict(fresh_ttl=60, stale_ttl=1800, max_stale=600, lock_ttl=30, wait=2)

    def _age(self, key, seconds):
        entry = cache.get(key)
        entry["at"] -= seconds
        cache.set(key, entry, 1800)

    def test_cold_fetches_once_then_serves_from_cache(self):
        fetch, calls = _fetcher(["a", "b"])
        self.assertEqual(swr_cache.cached_fetch("k1", fetch, **self.kw), "a")
        self.assertEqual(swr_cache.cached_fetch("k1", fetch, **self.kw), "a")
        self.assertEqual(calls["n"], 1)

    def test_stale_value_is_returned_at_once_and_refreshed(self):
        fetch, calls = _fetcher(["old", "new"])
        swr_cache.cached_fetch("k2", fetch, **self.kw)
        self._age("k2", 120)  # older than fresh_ttl, younger than max_stale
        box = swr_cache.begin_tracking()
        self.assertEqual(swr_cache.cached_fetch("k2", fetch, **self.kw), "old")
        self.assertTrue(box, "a stale answer must be reported to the request")
        self.assertEqual(calls["n"], 2)  # the refresh ran (inline here)
        self.assertEqual(swr_cache.cached_fetch("k2", fetch, **self.kw), "new")

    def test_fresh_value_is_not_reported_as_stale(self):
        fetch, _ = _fetcher(["a"])
        swr_cache.cached_fetch("k3", fetch, **self.kw)
        box = swr_cache.begin_tracking()
        swr_cache.cached_fetch("k3", fetch, **self.kw)
        self.assertEqual(box, [])

    def test_too_old_to_serve_stale_waits_for_fresh_data(self):
        fetch, calls = _fetcher(["old", "new"])
        swr_cache.cached_fetch("k4", fetch, **self.kw)
        self._age("k4", 700)  # older than max_stale
        self.assertEqual(swr_cache.cached_fetch("k4", fetch, **self.kw), "new")

    def test_failed_refresh_keeps_serving_the_old_value(self):
        fetch, _ = _fetcher(["old", RuntimeError("upstream down")])
        swr_cache.cached_fetch("k5", fetch, **self.kw)
        self._age("k5", 120)
        self.assertEqual(swr_cache.cached_fetch("k5", fetch, **self.kw), "old")
        self.assertEqual(swr_cache.cached_fetch("k5", fetch, **self.kw), "old")  # lock released, still serves

    def test_failed_cold_fetch_falls_back_to_a_too_old_value(self):
        fetch, _ = _fetcher(["old", RuntimeError("upstream down")])
        swr_cache.cached_fetch("k6", fetch, **self.kw)
        self._age("k6", 700)
        self.assertEqual(swr_cache.cached_fetch("k6", fetch, **self.kw), "old")

    def test_failure_with_nothing_cached_raises(self):
        fetch, _ = _fetcher([RuntimeError("upstream down")])
        with self.assertRaises(RuntimeError):
            swr_cache.cached_fetch("k7", fetch, **self.kw)

    def test_only_one_refresh_starts_while_another_is_running(self):
        fetch, calls = _fetcher(["old", "new"])
        swr_cache.cached_fetch("k8", fetch, **self.kw)
        self._age("k8", 120)
        cache.add("k8:refreshing", 1, 30)  # someone else is already refreshing
        self.assertEqual(swr_cache.cached_fetch("k8", fetch, **self.kw), "old")
        self.assertEqual(calls["n"], 1)  # no second upstream call

    def test_concurrent_cold_requests_make_one_upstream_call(self):
        calls = {"n": 0}
        gate = threading.Event()

        def slow_fetch():
            calls["n"] += 1
            gate.wait(2)
            return "value"

        results = []
        threads = [threading.Thread(target=lambda: results.append(
            swr_cache.cached_fetch("k9", slow_fetch, **self.kw))) for _ in range(5)]
        for t in threads:
            t.start()
        time.sleep(0.4)  # all five are waiting on the first
        gate.set()
        for t in threads:
            t.join(5)
        self.assertEqual(results, ["value"] * 5)
        self.assertEqual(calls["n"], 1)

    # ---- review follow-ups -------------------------------------------------------------------

    def test_a_late_fetch_does_not_delete_another_requests_lock(self):
        token = swr_cache._try_lock("k10:refreshing", 30)
        cache.set("k10:refreshing", "someone-else", 30)  # our lock expired; another request took it
        swr_cache._release("k10:refreshing", token)
        self.assertEqual(cache.get("k10:refreshing"), "someone-else")

    def test_waiter_without_fallback_does_not_call_upstream_when_holder_is_still_running(self):
        calls = {"n": 0}

        def fetch():
            calls["n"] += 1
            return "x"

        cache.set("k11:refreshing", "holder", 30)  # another request holds the lock for a long time
        kw = dict(self.kw, wait=0.5)
        with self.assertRaises(swr_cache.UpstreamBusy):
            swr_cache.cached_fetch("k11", fetch, **kw)
        self.assertEqual(calls["n"], 0)

    def test_redis_down_still_returns_fetched_value(self):
        from unittest import mock
        boom = ConnectionError("redis down")
        with mock.patch.object(swr_cache.cache, "get", side_effect=boom), \
                mock.patch.object(swr_cache.cache, "set", side_effect=boom), \
                mock.patch.object(swr_cache.cache, "add", side_effect=boom), \
                mock.patch.object(swr_cache.cache, "delete", side_effect=boom):
            self.assertEqual(swr_cache.cached_fetch("k12", lambda: "live", **self.kw), "live")

    def test_stale_age_is_reported(self):
        fetch, _ = _fetcher(["old", "new"])
        swr_cache.cached_fetch("k13", fetch, **self.kw)
        self._age("k13", 120)
        box = swr_cache.begin_tracking()
        swr_cache.cached_fetch("k13", fetch, **self.kw)
        self.assertTrue(box and 100 < box[0] < 200)

    def test_end_tracking_stops_the_next_request_from_collecting(self):
        fetch, _ = _fetcher(["old", "new"])
        swr_cache.cached_fetch("k14", fetch, **self.kw)
        box = swr_cache.begin_tracking()
        swr_cache.end_tracking()
        self._age("k14", 120)
        swr_cache.cached_fetch("k14", fetch, **self.kw)
        self.assertEqual(box, [])
