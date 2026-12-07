"""High-temperature events report: fetching, caching, completeness and the CSV download."""
from types import SimpleNamespace
from unittest import mock

from django.test import RequestFactory, SimpleTestCase

import reports.views.high_temperature_events as v


class FakeCache:
    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, timeout=None):
        self.store[key] = value


def _page(rows, next_cursor=None):
    return {"data": rows, "pagination": {"has_next": bool(next_cursor), "next_cursor": next_cursor}}


def _row(reg="MH12AB1234", dt="2026-11-01", status="NORMAL", **extra):
    return {"registration_number": reg, "dt": dt, "status": status, "max_temperature": 30.0, **extra}


class FetchAllRecordsTests(SimpleTestCase):
    def setUp(self):
        self.cache = FakeCache()
        patcher = mock.patch.object(v, "cache", self.cache)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _fetch_with(self, responses, **kwargs):
        calls = []

        def fake(**params):
            calls.append(params)
            value = responses[min(len(calls), len(responses)) - 1]
            return value() if callable(value) else value

        with mock.patch.object(v, "fetch_high_temperature_events", fake):
            result = v._fetch_all_records("MBMT", kwargs.pop("search", ""), "2026-11-01", "2026-11-30", **kwargs)
        return result, calls

    def test_follows_the_cursor_and_marks_the_result_complete(self):
        result, calls = self._fetch_with([_page([_row("A")], "c1"), _page([_row("B")])])
        self.assertEqual([r["registration_number"] for r in result.records], ["A", "B"])
        self.assertTrue(result.complete)
        self.assertEqual(calls[1]["cursor"], "c1")
        self.assertEqual(calls[0]["limit"], v.API_PAGE_SIZE)

    def test_a_failed_page_is_reported_as_incomplete_and_not_cached(self):
        result, _ = self._fetch_with([_page([_row("A")], "c1"), None])
        self.assertEqual(len(result.records), 1)
        self.assertFalse(result.complete)
        self.assertEqual(self.cache.store, {})

    def test_strict_mode_raises_instead_of_returning_a_short_result(self):
        with self.assertRaises(v.ApiUnavailable):
            self._fetch_with([_page([_row("A")], "c1"), None], strict=True)

    def test_a_repeated_cursor_stops_the_loop(self):
        # An API that keeps answering with the same next page must not spin until the worker dies.
        with self.assertLogs(v.logger, level="ERROR"):
            result, calls = self._fetch_with([_page([_row("A")], "same")])
        self.assertFalse(result.complete)
        self.assertEqual(len(calls), 2)

    def test_the_page_count_is_bounded(self):
        counter = iter(range(10_000))
        with mock.patch.object(v, "MAX_PAGES", 5), self.assertLogs(v.logger, level="ERROR"):
            result, calls = self._fetch_with([lambda: _page([_row()], f"cursor-{next(counter)}")])
        self.assertEqual(len(calls), 5)
        self.assertFalse(result.complete)
        self.assertEqual(self.cache.store, {})

    def test_the_bound_makes_strict_mode_fail_too(self):
        counter = iter(range(10_000))
        with mock.patch.object(v, "MAX_PAGES", 3), self.assertLogs(v.logger, level="ERROR"), self.assertRaises(v.ApiUnavailable):
            self._fetch_with([lambda: _page([_row()], f"cursor-{next(counter)}")], strict=True)

    def test_a_complete_result_is_cached_and_reused(self):
        first, calls = self._fetch_with([_page([_row("A")])])
        self.assertEqual(len(calls), 1)
        with mock.patch.object(v, "fetch_high_temperature_events", side_effect=AssertionError("must come from cache")):
            second = v._fetch_all_records("MBMT", "", "2026-11-01", "2026-11-30")
        self.assertEqual(second.records, first.records)
        self.assertTrue(second.complete)

    def test_huge_results_are_served_but_not_cached(self):
        with mock.patch.object(v, "CACHE_MAX_RECORDS", 2):
            result, _ = self._fetch_with([_page([_row("A"), _row("B"), _row("C")])])
        self.assertEqual(len(result.records), 3)
        self.assertEqual(self.cache.store, {})

    def test_spelling_variants_of_a_search_share_one_cache_entry(self):
        self._fetch_with([_page([_row("MH12AB1234")])], search="mh12")
        self.assertEqual(len(self.cache.store), 1)
        with mock.patch.object(v, "fetch_high_temperature_events", side_effect=AssertionError("must come from cache")):
            v._fetch_all_records("MBMT", " MH12 ", "2026-11-01", "2026-11-30")
        self.assertEqual(len(self.cache.store), 1)

    def test_the_search_is_sent_upper_case_and_trimmed(self):
        _, calls = self._fetch_with([_page([])], search="  mh12ab  ")
        self.assertEqual(calls[0]["registration_number"], "MH12AB")

    def test_a_broken_cache_falls_back_to_the_api(self):
        class Broken:
            def get(self, key):
                raise ConnectionError("redis down")

            def set(self, *a, **k):
                raise ConnectionError("redis down")

        with mock.patch.object(v, "cache", Broken()), self.assertLogs(v.logger, level="WARNING"):
            result, _ = self._fetch_with([_page([_row("A")])])
        self.assertEqual(len(result.records), 1)


class HelperTests(SimpleTestCase):
    def test_positive_int_never_raises(self):
        for raw, expected in (("3", 3), ("abc", 1), ("", 1), (None, 1), ("0", 1), ("-4", 1), ("2.5", 1)):
            self.assertEqual(v._positive_int(raw), expected, raw)

    def test_high_event_follows_the_apis_status(self):
        self.assertTrue(v._is_high_event({"status": "SEVERE"}))
        self.assertFalse(v._is_high_event({"status": "normal"}))
        # no status: fall back to the API's own reading count
        self.assertTrue(v._is_high_event({"status": "", "high_temp_readings_count": 3}))
        self.assertFalse(v._is_high_event({"status": None, "high_temp_readings_count": 0}))
        self.assertFalse(v._is_high_event({}))

    def test_event_times_with_a_timezone_are_shown_in_ist(self):
        self.assertEqual(v._format_event_time("2026-11-14T17:23:47Z"), "14 Nov 2026, 10:53 PM")
        self.assertEqual(v._format_event_time("2026-11-14 22:53:47.000"), "14 Nov 2026, 10:53 PM")  # naive: as-is

    def test_only_overheating_statuses_count_as_high(self):
        for status in ("WARNING", "severe", "CRITICAL"):
            self.assertTrue(v._is_high_event({"status": status}), status)
        for status in ("NORMAL", "NO_DATA", "UNKNOWN"):
            self.assertFalse(v._is_high_event({"status": status}), status)


class ReportViewTests(SimpleTestCase):
    def _get(self, params=None, records=None, complete=True):
        request = RequestFactory().get("/reports/high-temperature-events/", params or {})
        request.session = {"selected_project": "MBMT"}
        request.user = SimpleNamespace(is_authenticated=True)
        captured = {}
        fetched = v.FetchResult(records if records is not None else [_row()], complete)
        with mock.patch.object(v, "_fetch_all_records", return_value=fetched), \
                mock.patch.object(v, "render", lambda req, tpl, ctx: captured.update(ctx) or ctx):
            v.high_temperature_events_report.__wrapped__(request)
        return captured

    def test_an_incomplete_fetch_is_flagged_for_the_page(self):
        self.assertTrue(self._get(complete=False)["partial_data"])
        self.assertFalse(self._get(complete=True)["partial_data"])

    def test_a_bad_page_number_does_not_crash(self):
        for raw in ("abc", "-1", "0", ""):
            self.assertEqual(self._get({"page": raw})["page"], 1, raw)

    def test_the_highlight_flag_matches_the_event_rule(self):
        rows = [
            _row("SEV", status="SEVERE"),
            _row("OK", status="NORMAL"),
            _row("NOSTATUS", status="", high_temp_readings_count=0),
        ]
        flags = {r["registration_number"]: r["is_high_event"] for r in self._get(records=rows)["records"]}
        self.assertEqual(flags, {"SEV": True, "OK": False, "NOSTATUS": False})


class HighFilterTests(ReportViewTests):
    def test_the_high_filter_keeps_one_hottest_row_per_vehicle_and_day(self):
        rows = [
            _row("A", status="SEVERE", max_temperature=48.0),
            _row("A", status="WARNING", max_temperature=52.0),
            _row("A", status="SEVERE", dt="2026-11-02", max_temperature=45.0),
            _row("B", status="NO_DATA", max_temperature=28.0),
        ]
        ctx = self._get({"temp_filter": "high"}, records=rows)
        self.assertEqual(ctx["total_records"], 2)
        self.assertEqual(ctx["records"][0]["max_temperature"], 52.0)
        self.assertEqual(ctx["summary"]["high_temp_vehicles"], 1)


class TableSearchTests(ReportViewTests):
    def _many(self):
        # 120 vehicles = 3 pages of 50; the one we look for sits on the last page.
        rows = [_row("MH12AB%04d" % i, status="NORMAL", max_temperature=60.0 - i * 0.1) for i in range(120)]
        rows[119]["status"] = "WARNING"
        return rows

    def test_search_covers_every_page_not_just_the_visible_one(self):
        ctx = self._get({"table_search": "AB0119"}, records=self._many())
        self.assertEqual(ctx["total_records"], 1)
        self.assertEqual(ctx["records"][0]["registration_number"], "MH12AB0119")

    def test_search_terms_all_have_to_match_and_ignore_case(self):
        ctx = self._get({"table_search": "mh12ab0119 warning"}, records=self._many())
        self.assertEqual(ctx["total_records"], 1)
        self.assertEqual(self._get({"table_search": "AB0119 severe"}, records=self._many())["total_records"], 0)

    def test_search_is_carried_into_page_links_and_the_download(self):
        ctx = self._get({"table_search": "AB01"}, records=self._many())
        self.assertIn("table_search=AB01", ctx["extra_qs"])
        self.assertTrue(ctx["table_filtered"])


class TableSortTests(ReportViewTests):
    def _rows(self):
        return [_row("MH12AB10", max_temperature=40.0, min_temperature=20.0, status="WARNING"),
                _row("MH12AB2", max_temperature=55.0, min_temperature=25.0, status="SEVERE"),
                _row("MH12AB3", max_temperature=47.0, min_temperature=None, status="WARNING"),
                _row("MH12AB4", status="WARNING", max_temperature=None, min_temperature=22.0)]

    def _order(self, params, rows=None):
        return [r["registration_number"] for r in self._get(params, records=rows or self._rows())["records"]]

    def test_the_default_is_highest_max_temp_first_with_blanks_last(self):
        self.assertEqual(self._order({}), ["MH12AB2", "MH12AB3", "MH12AB10", "MH12AB4"])

    def test_vehicle_sort_is_natural_and_covers_every_page(self):
        self.assertEqual(self._order({"sort": "vehicle", "dir": "asc"}), ["MH12AB2", "MH12AB3", "MH12AB4", "MH12AB10"])
        many = [_row("V%03d" % i, max_temperature=30 + i * 0.01) for i in range(120)]
        ctx = self._get({"sort": "vehicle", "dir": "asc", "page": "3"}, records=many)
        self.assertEqual(ctx["records"][0]["registration_number"], "V100")  # page 3 starts at the 101st vehicle
        ctx = self._get({"sort": "vehicle", "dir": "desc"}, records=many)
        self.assertEqual(ctx["records"][0]["registration_number"], "V119")  # the last vehicle is on page 1

    def test_blank_values_stay_last_in_both_directions(self):
        self.assertEqual(self._order({"sort": "max", "dir": "asc"})[-1], "MH12AB4")
        self.assertEqual(self._order({"sort": "max", "dir": "desc"})[-1], "MH12AB4")
        self.assertEqual(self._order({"sort": "min", "dir": "asc"}), ["MH12AB10", "MH12AB4", "MH12AB2", "MH12AB3"])
        self.assertEqual(self._order({"sort": "min", "dir": "desc"}), ["MH12AB2", "MH12AB4", "MH12AB10", "MH12AB3"])

    def test_an_unknown_sort_is_ignored_and_the_sort_reaches_the_links(self):
        self.assertEqual(self._order({"sort": "nope"}), self._order({}))
        ctx = self._get({"sort": "status", "dir": "desc"}, records=self._rows())
        self.assertIn("sort=status", ctx["extra_qs"])
        self.assertIn("dir=desc", ctx["extra_qs"])
        self.assertEqual(ctx["sort_state"], {"key": "status", "dir": "desc"})


class CsvDownloadTests(SimpleTestCase):
    def _filtered(self, params, rows):
        request = RequestFactory().get("/reports/high-temperature-events/download/",
                                       {"start_date": "2026-11-01", "end_date": "2026-11-30", **params})
        request.session = {"selected_project": "MBMT"}
        request.user = SimpleNamespace(is_authenticated=True)
        with mock.patch.object(v, "_fetch_all_records", return_value=v.FetchResult(rows, True)):
            return v.high_temperature_events_download_csv.__wrapped__(request)

    def _rows(self):
        return [_row("A", status="SEVERE", max_temperature=50.0), _row("B", status="NORMAL"),
                _row("C", status="WARNING", max_temperature=45.0), _row("A", status="WARNING", max_temperature=40.0, dt="2026-11-02")]

    def test_the_download_has_exactly_the_filtered_rows(self):
        body = self._filtered({"table_status": "WARNING"}, self._rows()).content.decode()
        regs = [line.split(",")[0] for line in body.splitlines()[1:]]
        self.assertEqual(sorted(regs), ["A", "C"])

    def test_the_download_honours_search_and_the_high_filter(self):
        response = self._filtered({"table_search": "B"}, self._rows())
        self.assertEqual(len(response.content.decode().splitlines()), 2)
        response = self._filtered({"temp_filter": "high"}, self._rows())
        self.assertEqual(len(response.content.decode().splitlines()), 4)  # header + A, C, A(2nd day); B is NORMAL
        self.assertIn("_filtered", response["Content-Disposition"])

    def test_the_download_follows_the_table_sort(self):
        body = self._filtered({"sort": "vehicle", "dir": "desc"}, self._rows()).content.decode()
        regs = [line.split(",")[0] for line in body.splitlines()[1:]]
        self.assertEqual(regs, ["C", "B", "A", "A"])

    def test_without_filters_the_download_is_everything(self):
        response = self._filtered({}, self._rows())
        self.assertEqual(len(response.content.decode().splitlines()), 5)
        self.assertNotIn("_filtered", response["Content-Disposition"])

    def test_filters_that_match_nothing_say_so(self):
        response = self._filtered({"table_search": "nothing-like-this"}, self._rows())
        self.assertEqual(response.status_code, 404)
        self.assertIn("current table filters", response.content.decode())

    def _call(self, side_effect=None, result=None):
        request = RequestFactory().get("/reports/high-temperature-events/download/", {"start_date": "2026-11-01", "end_date": "2026-11-30"})
        request.session = {"selected_project": "MBMT"}
        request.user = SimpleNamespace(is_authenticated=True)
        with mock.patch.object(v, "_fetch_all_records", side_effect=side_effect, return_value=result):
            return v.high_temperature_events_download_csv.__wrapped__(request)

    def test_an_incomplete_fetch_is_never_delivered_as_a_short_file(self):
        self.assertEqual(self._call(side_effect=v.ApiUnavailable()).status_code, 502)

    def test_no_records_is_a_clear_message(self):
        self.assertEqual(self._call(result=v.FetchResult([], True)).status_code, 404)

    def test_a_complete_result_is_a_csv(self):
        response = self._call(result=v.FetchResult([_row("A", status="SEVERE")], True))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv")
        self.assertIn("A", response.content.decode())
