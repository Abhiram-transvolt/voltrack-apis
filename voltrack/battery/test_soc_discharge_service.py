"""Shared, cached soc-discharge fetch behind the Energy Consumption / Fleet Mileage pages."""
import importlib
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from battery.services import soc_discharge_service as svc

# battery.views re-exports functions named like their modules, which shadow them.
energy = importlib.import_module('battery.views.battery_energy_consumption')
mileage = importlib.import_module('battery.views.battery_fleet_mileage')

LOCMEM = override_settings(
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'soc-discharge-tests'}},
    VOLTRACK_API_BASE_URL='http://api.test/api/v1', PROCESSED_API_TOKEN='secret',
)
OLD = (date(2026, 1, 5), date(2026, 1, 6))                    # long finished
yesterday = lambda: date.today() - timedelta(days=1)


def page(rows, cursor=None):
    resp = mock.Mock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {'data': rows, 'pagination': {'next_cursor': cursor}}
    return resp


class FakeHttp:
    """Stands in for requests.Session: hands out the queued responses (or raises the queued error)."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({'url': url, 'params': dict(params), 'headers': headers, 'timeout': timeout})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def with_http(http):
    session = mock.MagicMock()
    session.return_value.__enter__.return_value = http
    return mock.patch.object(svc.requests, 'Session', session)


@LOCMEM
class FetchTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_pages_are_followed_and_the_filters_sent(self):
        http = FakeHttp(page([{'a': 1}], cursor='c2'), page([{'a': 2}]))
        with with_http(http):
            rows, complete = svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD)
        self.assertEqual((rows, complete), ([{'a': 1}, {'a': 2}], True))
        first, second = http.calls
        self.assertEqual(first['url'], 'http://api.test/api/v1/analytics/soc-discharge')
        self.assertEqual(first['params'], {'start_date': '2026-01-05', 'end_date': '2026-01-06',
                                           'spv': 'ULTRATECH', 'vendor': 'intangles', 'limit': 1500})
        self.assertEqual(first['headers'], {'x-api-key': 'secret'})
        self.assertEqual(second['params']['cursor'], 'c2')

    def test_a_second_visit_for_the_same_range_does_not_call_the_api(self):
        http = FakeHttp(page([{'a': 1}]))
        with with_http(http):
            first = svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD)
            second = svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD)
        self.assertEqual(first, second)
        self.assertEqual(len(http.calls), 1)

    def test_other_projects_ranges_and_vendors_are_separate_entries(self):
        http = FakeHttp(page([{'p': 1}]), page([{'p': 2}]), page([{'p': 3}]), page([{'p': 4}]))
        with with_http(http):
            svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD)
            svc.fetch_soc_discharge_rows('NAGPUR', 'intangles', *OLD)
            svc.fetch_soc_discharge_rows('ULTRATECH', 'eka', *OLD)
            svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', OLD[0], OLD[0])
        self.assertEqual(len(http.calls), 4)

    def test_a_partial_result_is_returned_but_never_cached(self):
        http = FakeHttp(page([{'a': 1}], cursor='c2'), ConnectionError('boom'), page([{'a': 1}, {'a': 2}]))
        with with_http(http):
            rows, complete = svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD)
            self.assertEqual((rows, complete), ([{'a': 1}], False))
            rows, complete = svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD)    # tries again
        self.assertEqual((rows, complete), ([{'a': 1}, {'a': 2}], True))
        self.assertEqual(len(http.calls), 3)

    def test_a_failed_first_page_gives_no_rows_and_is_not_cached(self):
        http = FakeHttp(ConnectionError('down'), page([{'a': 1}]))
        with with_http(http):
            self.assertEqual(svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD), ([], False))
            self.assertEqual(svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD), ([{'a': 1}], True))

    def test_an_empty_range_is_not_cached_because_the_data_may_arrive_late(self):
        http = FakeHttp(page([]), page([{'a': 1}]))
        with with_http(http):
            self.assertEqual(svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD), ([], True))
            self.assertEqual(svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD), ([{'a': 1}], True))

    def test_a_cache_that_is_down_still_serves_the_data(self):
        http = FakeHttp(page([{'a': 1}]))
        with with_http(http), mock.patch.object(svc.cache, 'get', side_effect=ConnectionError('redis')), \
                mock.patch.object(svc.cache, 'set', side_effect=ConnectionError('redis')):
            rows, complete = svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD)
        self.assertEqual((rows, complete), ([{'a': 1}], True))

    def test_ranges_that_are_still_filling_in_are_kept_briefly(self):
        self.assertEqual(svc._ttl_for(yesterday()), svc.RECENT_TTL)
        self.assertEqual(svc._ttl_for(date.today()), svc.RECENT_TTL)
        self.assertEqual(svc._ttl_for(yesterday() - timedelta(days=1)), svc.FINAL_TTL)
        self.assertLess(svc.RECENT_TTL, svc.FINAL_TTL)

    def test_the_cache_entry_gets_that_lifetime(self):
        http = FakeHttp(page([{'a': 1}]), page([{'a': 1}]))
        with with_http(http), mock.patch.object(svc.cache, 'set', wraps=svc.cache.set) as put:
            svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', *OLD)
            svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', yesterday(), yesterday())
        self.assertEqual([c.args[2] for c in put.call_args_list], [svc.FINAL_TTL, svc.RECENT_TTL])

    def test_string_dates_work_too(self):
        http = FakeHttp(page([{'a': 1}]))
        with with_http(http):
            svc.fetch_soc_discharge_rows('ULTRATECH', 'intangles', '2026-01-05', '2026-01-06')
        self.assertEqual(http.calls[0]['params']['start_date'], '2026-01-05')


@LOCMEM
class PagesUseTheSharedFetchTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_energy_and_mileage_share_one_upstream_call(self):
        http = FakeHttp(page([{'registration_number': 'MH1', 'distance_km': 50}]))
        with with_http(http):
            e = energy._fetch_energy_efficiency_data('ULTRATECH', *OLD)
            m = mileage._fetch_fleet_mileage_data('ULTRATECH', *OLD)
        self.assertEqual(len(http.calls), 1)                  # same project, vendor and dates
        self.assertEqual(e['data'], m['data'])

    def test_energy_keeps_its_shape(self):
        with with_http(FakeHttp(page([{'a': 1}, {'a': 2}]))):
            out = energy._fetch_energy_efficiency_data('ULTRATECH', *OLD)
        self.assertEqual(out, {'data': [{'a': 1}, {'a': 2}], 'total': 2, 'vendors_fetched': ['intangles']})

    def test_mileage_keeps_its_shape(self):
        with with_http(FakeHttp(page([{'a': 1}]))):
            out = mileage._fetch_fleet_mileage_data('ULTRATECH', *OLD)
        self.assertEqual(out, {'data': [{'a': 1}], 'total': 1, 'vendor_fetched': 'intangles'})

    def test_an_unreachable_api_gives_none_for_the_page_to_report(self):
        with with_http(FakeHttp(ConnectionError('down'))):
            self.assertIsNone(energy._fetch_energy_efficiency_data('ULTRATECH', *OLD))


@LOCMEM
class OutageTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_an_outage_with_no_rows_is_an_error_not_empty_data(self):
        with with_http(FakeHttp(ConnectionError('down'))):
            self.assertIsNone(energy._fetch_energy_efficiency_data('ULTRATECH', *OLD))
        with with_http(FakeHttp(ConnectionError('down'))):
            self.assertIsNone(mileage._fetch_fleet_mileage_data('ULTRATECH', *OLD))

    def test_a_partial_result_is_flagged(self):
        with with_http(FakeHttp(page([{'a': 1}], cursor='c2'), ConnectionError('x'))):
            out = energy._fetch_energy_efficiency_data('ULTRATECH', *OLD)
        self.assertEqual(out['data'], [{'a': 1}])
        self.assertTrue(out['incomplete'])


class BackButtonTests(SimpleTestCase):
    """The loading overlay shown just before leaving must be hidden when the page is restored."""

    def test_both_pages_hide_the_overlay_on_pageshow(self):
        base = Path(__file__).parent / 'templates' / 'battery'
        for name in ('battery_energy_consumption.html', 'battery_fleet_mileage.html'):
            text = (base / name).read_text(encoding='utf-8')
            self.assertIn("window.addEventListener('pageshow'", text, name)
            handler = text[text.index("window.addEventListener('pageshow'"):]
            self.assertIn("getElementById('loadingOverlay')", handler[:400], name)
            self.assertIn("classList.add('hidden')", handler[:400], name)
