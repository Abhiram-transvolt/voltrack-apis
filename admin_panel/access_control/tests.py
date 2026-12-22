"""
Tests for the performance page's caching. No database is touched: the queries
are replaced with fakes that count how often they are called.
"""

from datetime import datetime, timedelta, timezone
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase

from . import views

IST = views.IST


def bucket_row(t, requests=10):
    return {"bucket": t.replace(tzinfo=None), "requests": requests, "avg_ms": 100,
            "p95_ms": 200, "errors": 0, "label": t.strftime("%H:00")}


class IncrementalTrafficTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.calls = []

        def fake_traffic(unit, since, until, search, user_id, flt=views.NO_FLT):
            self.calls.append(since)
            step = views._UNIT_STEP[unit]
            t, rows = since, []
            while t < until:
                rows.append(bucket_row(t))
                t += step
            return rows, "per " + unit

        patcher = mock.patch.object(views, "_traffic", fake_traffic)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_at(self, now):
        since = now - timedelta(hours=24)
        return views._traffic_incremental("hour", since, now + timedelta(minutes=1), "", None, now)

    def test_second_load_only_queries_the_unfinished_tail(self):
        now = datetime(2026, 12, 17, 10, 40, tzinfo=timezone.utc)   # 16:10 IST
        first, _ = self.run_at(now)
        self.assertEqual(len(self.calls), 1)

        later = now + timedelta(seconds=30)
        second, _ = self.run_at(later)
        self.assertEqual(len(self.calls), 2)
        # the second query starts at the current hour, not 24 hours back
        self.assertEqual(self.calls[1], views._floor_ist(later, "hour"))
        self.assertEqual([r["label"] for r in first], [r["label"] for r in second])

    def test_a_new_hour_adds_one_bucket_without_requerying_history(self):
        now = datetime(2026, 12, 17, 10, 40, tzinfo=timezone.utc)   # 16:10 IST
        self.run_at(now)
        next_hour = now + timedelta(hours=1)
        rows, _ = self.run_at(next_hour)
        # only the bucket that just finished plus the live one are fetched
        self.assertGreaterEqual(self.calls[-1], views._floor_ist(now, "hour"))
        self.assertEqual(len(rows), 25)

    def test_buckets_with_no_traffic_are_remembered_not_requeried(self):
        def empty_traffic(unit, since, until, search, user_id, flt=views.NO_FLT):
            self.calls.append(since)
            return [], "per " + unit
        now = datetime(2026, 12, 17, 10, 40, tzinfo=timezone.utc)   # 16:10 IST
        with mock.patch.object(views, "_traffic", empty_traffic):
            self.run_at(now)
            self.run_at(now + timedelta(seconds=30))
        self.assertEqual(self.calls[1], views._floor_ist(now + timedelta(seconds=30), "hour"))

    def test_a_bucket_is_not_cached_until_it_has_settled(self):
        # The 16:00-17:00 IST bucket ends at 11:30 UTC.
        self.run_at(datetime(2026, 12, 17, 11, 31, tzinfo=timezone.utc))
        self.run_at(datetime(2026, 12, 17, 11, 31, 30, tzinfo=timezone.utc))
        # one minute after it ended it is still being re-queried
        self.assertEqual(self.calls[-1], views._floor_ist(
            datetime(2026, 12, 17, 11, 29, tzinfo=timezone.utc), "hour"))

        self.run_at(datetime(2026, 12, 17, 11, 33, tzinfo=timezone.utc))     # now settled and stored
        self.run_at(datetime(2026, 12, 17, 11, 33, 30, tzinfo=timezone.utc))
        # from here on only the new current hour is fetched
        self.assertEqual(self.calls[-1], views._floor_ist(
            datetime(2026, 12, 17, 11, 33, 30, tzinfo=timezone.utc), "hour"))


class CachedHelperTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_result_is_reused_and_callers_cannot_corrupt_it(self):
        calls = []

        def query(a):
            calls.append(a)
            return [{"endpoint": "/x", "n": 1}]

        first = views._cached(60, query, "k")
        first[0]["n"] = 999                      # the view mutates rows in place
        second = views._cached(60, query, "k")
        self.assertEqual(calls, ["k"])
        self.assertEqual(second[0]["n"], 1)

    def test_a_failing_query_is_not_cached(self):
        state = {"fail": True}

        def query():
            if state["fail"]:
                raise RuntimeError("db down")
            return ["ok"]

        with self.assertRaises(RuntimeError):
            views._cached(60, query)
        state["fail"] = False
        self.assertEqual(views._cached(60, query), ["ok"])

    def test_ttl_is_long_for_finished_ranges_and_short_for_live_ones(self):
        now = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(views._ttl(now - timedelta(hours=1), "log", now), views.PAST_TTL)
        self.assertEqual(views._ttl(now + timedelta(minutes=1), "log", now), views.LIVE_TTL)
        self.assertEqual(views._ttl(now + timedelta(minutes=1), "summary", now), views.SUMMARY_TTL)

    def test_now_is_quantised_so_nearby_loads_share_a_key(self):
        a = views._floor_seconds(datetime(2026, 12, 17, 10, 0, 1, tzinfo=timezone.utc), 15)
        b = views._floor_seconds(datetime(2026, 12, 17, 10, 0, 14, tzinfo=timezone.utc), 15)
        c = views._floor_seconds(datetime(2026, 12, 17, 10, 0, 16, tzinfo=timezone.utc), 15)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


class FilterClauseTests(SimpleTestCase):
    def test_no_filter_adds_nothing(self):
        self.assertEqual(views._flt_clause(views.NO_FLT), ("", []))

    def test_method_status_and_duration_combine(self):
        sql, params = views._flt_clause(("GET", "5xx", 500, 0))
        self.assertIn("method = %s", sql)
        self.assertIn("status_code >= 500", sql)
        self.assertIn("duration_ms >= %s", sql)
        self.assertEqual(params, ["GET", 500])

    def test_unknown_status_is_ignored_not_injected(self):
        self.assertEqual(views._flt_clause(("", "1; DROP TABLE x", 0, 0)), ("", []))

    def test_filter_is_part_of_the_traffic_cache_key(self):
        calls = []
        def fake(unit, since, until, search, user_id, flt):
            calls.append(flt)
            return [], "per hour"
        orig = views._traffic
        views._traffic = fake
        try:
            from django.core.cache import cache
            cache.clear()
            now = datetime.now(timezone.utc)
            for flt in (views.NO_FLT, ("GET", "", 0, 0)):
                views._traffic_incremental("hour", now - timedelta(hours=5), now, "", None, now, flt)
        finally:
            views._traffic = orig
        self.assertEqual(len(calls), 2)


class InsightTests(SimpleTestCase):
    def test_consumers_rank_by_total_time_with_shares(self):
        out = views._consumers([
            {"endpoint": "/a", "total_ms": 3000, "requests": 1, "avg_ms": 3000},
            {"endpoint": "/b", "total_ms": 1000, "requests": 9, "avg_ms": 111},
        ], "endpoint")
        self.assertEqual([o["name"] for o in out], ["/a", "/b"])
        self.assertEqual(out[0]["share"], 75.0)
        self.assertEqual(out[0]["req_share"], 10.0)

    def test_heat_grid_shape_and_busiest_hour(self):
        rows = [{"dow": 5, "hour": 14, "requests": 30, "avg_ms": 100, "p95_ms": 900},
                {"dow": 1, "hour": 3, "requests": 2, "avg_ms": 50, "p95_ms": 9000}]
        load, slow, busiest, slowest = views._heat_grids(rows)
        self.assertEqual((len(load), len(load[0]["cells"])), (7, 24))
        self.assertIn("Fri 14:00", busiest)
        self.assertIn("Fri 14:00", slowest)       # the 9 s hour has too few requests to count
        self.assertEqual(slow[0]["cells"][3]["color"], "")

    def test_slo_flags_regression_and_breach(self):
        base = dict(prev_avg_ms=100, avg_ms=100)
        rows = views._slo_rows([
            dict(endpoint="/ok", requests=500, good=500, p95_ms=100, prev_p95_ms=100, prev_requests=500, **base),
            dict(endpoint="/slower", requests=500, good=500, p95_ms=200, prev_p95_ms=100, prev_requests=500, **base),
            dict(endpoint="/breach", requests=500, good=400, p95_ms=100, prev_p95_ms=100, prev_requests=500, **base),
            dict(endpoint="/few", requests=2, good=0, p95_ms=900, prev_p95_ms=100, prev_requests=2, **base),
        ])
        self.assertEqual(rows[0]["endpoint"], "/slower")
        self.assertTrue(rows[0]["regressed"])
        by = {r["endpoint"]: r for r in rows}
        self.assertTrue(by["/breach"]["breach"])
        self.assertFalse(by["/few"]["breach"] or by["/few"]["regressed"])   # too little traffic to judge
        self.assertFalse(by["/ok"]["breach"] or by["/ok"]["regressed"])


class ZoomParseTests(SimpleTestCase):
    def test_parse_dt_reads_ist_minutes(self):
        d = views._parse_dt("2026-12-18T14:05")
        self.assertEqual((d.hour, d.minute), (14, 5))
        self.assertEqual(d.utcoffset(), timedelta(hours=5, minutes=30))

    def test_parse_dt_rejects_garbage(self):
        for bad in ("", "2026-12-18", "nope", "2026-12-18 14:05", "2026-13-40T99:99"):
            self.assertIsNone(views._parse_dt(bad))


class StatusCodeTests(SimpleTestCase):
    def test_exact_status_code_filter(self):
        sql, params = views._flt_clause(("", "", 0, 401))
        self.assertIn("status_code = %s", sql)
        self.assertEqual(params, [401])

    def test_code_combines_with_method_and_duration_in_sql_order(self):
        sql, params = views._flt_clause(("POST", "", 300, 404))
        self.assertEqual(params, ["POST", 300, 404])
        self.assertLess(sql.index("method"), sql.index("duration_ms"))
        self.assertLess(sql.index("duration_ms"), sql.index("status_code = %s"))

    def test_client_errors_count_every_4xx_kind(self):
        r = {"c4xx": 3, "c401_403": 245, "throttled": 7}
        views._add_err4(r)
        self.assertEqual(r["err4"], 255)
        s = {"c4xx": None, "c401_403": 2, "throttled": None}   # the daily summary has no plain 4xx
        views._add_err4(s)
        self.assertEqual(s["err4"], 2)


class RequestsTabTests(SimpleTestCase):
    def _capture(self, fn, *args):
        seen = []
        with mock.patch.object(views, "_slowest_cols", lambda: ""), \
             mock.patch.object(views, "_rows", lambda sql, params: seen.append((sql, params)) or []):
            fn(*args)
        return seen[0]

    def test_requests_page_asks_for_one_extra_row_and_offsets(self):
        sql, params = self._capture(views._requests, "a", "b", "", None, "", views.NO_FLT, 200)
        self.assertIn(f"LIMIT {views.ROW_LIMIT + 1} OFFSET %s", sql)
        self.assertEqual(params[-1], 200)

    def test_requests_combines_endpoint_and_exact_code(self):
        sql, params = self._capture(views._requests, "a", "b", "x", None, "/api/v1/a", ("GET", "", 0, 404), 0)
        self.assertIn("endpoint = %s", sql)
        self.assertIn("status_code = %s", sql)
        self.assertIn("/api/v1/a", params)
        self.assertIn(404, params)
        self.assertEqual(params[2], "%x%")

    def test_status_code_chips_group_by_code_with_same_filters(self):
        sql, params = self._capture(views._status_codes, "a", "b", "", None, "", ("", "", 0, 401))
        self.assertIn("GROUP BY status_code", sql)
        self.assertIn(401, params)
