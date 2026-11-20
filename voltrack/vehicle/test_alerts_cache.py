"""Server cache in front of the DTC Alarms data endpoints (and the browser-side saved copy)."""
import importlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, override_settings

from vehicle.service import alerts_cache as ac

va = importlib.import_module('vehicle.views.vehicle_alerts')

LOCMEM = override_settings(
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'alerts-cache-tests'}}
)


class _User:
    is_authenticated = True
    is_active = True
    pk = 1


def call(view, query=None, project='NAGPUR'):
    request = RequestFactory().get('/x/', query or {})
    request.user = _User()
    request.session = {'selected_project': project}
    return view(request)


def body(response):
    return json.loads(response.content)


# ── the generic cache ─────────────────────────────────────────────────────────

@LOCMEM
class CachedJsonTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.key = ac.make_key('summary', 'eka', 'NAGPUR', '2026-11-01', '2026-11-02')

    def builder(self, text='{"a": 1}', cacheable=True):
        return mock.Mock(side_effect=lambda: (text, cacheable))

    def test_a_second_request_is_served_from_the_cache_without_building(self):
        build = self.builder()
        self.assertEqual(ac.cached_json(self.key, 60, build), ('{"a": 1}', 'miss'))
        self.assertEqual(ac.cached_json(self.key, 60, build), ('{"a": 1}', 'hit'))
        self.assertEqual(build.call_count, 1)

    def test_a_result_that_is_not_complete_is_returned_but_never_stored(self):
        build = self.builder(cacheable=False)
        self.assertEqual(ac.cached_json(self.key, 60, build)[1], 'miss')
        self.assertEqual(ac.cached_json(self.key, 60, build)[1], 'miss')
        self.assertEqual(build.call_count, 2)

    def test_the_stored_copy_is_compressed_and_lives_for_the_given_time(self):
        with mock.patch.object(ac.cache, 'set', wraps=ac.cache.set) as put:
            ac.cached_json(self.key, 123, self.builder('x' * 50_000))
        stored = put.call_args_list[0]
        self.assertEqual(stored.args[2], 123)
        self.assertLess(len(stored.args[1]), 5_000)            # 50 KB of repeats shrinks to almost nothing

    def test_an_oversized_response_is_not_stored(self):
        build = self.builder()
        with mock.patch.object(ac, 'MAX_STORED_BYTES', 5):
            ac.cached_json(self.key, 60, build)
            ac.cached_json(self.key, 60, build)
        self.assertEqual(build.call_count, 2)

    def test_a_cache_that_is_down_still_builds_the_response(self):
        build = self.builder()
        with mock.patch.object(ac.cache, 'get', side_effect=ConnectionError('redis')), \
                mock.patch.object(ac.cache, 'add', side_effect=ConnectionError('redis')), \
                mock.patch.object(ac.cache, 'set', side_effect=ConnectionError('redis')):
            self.assertEqual(ac.cached_json(self.key, 60, build), ('{"a": 1}', 'bypass'))

    def test_a_corrupt_entry_is_ignored_and_rebuilt(self):
        cache.set(self.key, b'not zlib', 60)
        self.assertEqual(ac.cached_json(self.key, 60, self.builder())[1], 'miss')

    def test_refresh_skips_the_stored_copy_but_not_one_that_was_just_built(self):
        build = self.builder()
        ac.cached_json(self.key, 60, build)
        self.assertEqual(ac.cached_json(self.key, 60, build, refresh=True)[1], 'hit')      # built a moment ago
        cache.delete(self.key + ':recent')                                                   # ...now it is older
        self.assertEqual(ac.cached_json(self.key, 60, build, refresh=True)[1], 'miss')
        self.assertEqual(build.call_count, 2)

    def test_keys_differ_by_every_part_and_are_safe_for_any_text(self):
        a = ac.make_key('search', 'eka', 'NAGPUR', 'MH 40 DC 0120', None, '2026-11-01', None)
        self.assertNotEqual(a, ac.make_key('search', 'eka', 'NAGPUR', 'MH40DC0120', None, '2026-11-01', None))
        self.assertNotEqual(a, ac.make_key('events', 'eka', 'NAGPUR', 'MH 40 DC 0120', None, '2026-11-01', None))
        self.assertNotIn(' ', a)
        self.assertLess(len(a), 80)

    def test_ranges_that_are_still_filling_in_are_kept_briefly(self):
        today = datetime.now(ac.IST).date()
        self.assertEqual(ac.ttl_for(today.isoformat()), ac.RECENT_TTL)
        self.assertEqual(ac.ttl_for((today - timedelta(days=1)).isoformat()), ac.RECENT_TTL)
        self.assertEqual(ac.ttl_for((today - timedelta(days=2)).isoformat()), ac.FINAL_TTL)
        self.assertEqual(ac.ttl_for(None), ac.RECENT_TTL)
        self.assertEqual(ac.ttl_for('garbage'), ac.RECENT_TTL)
        self.assertLess(ac.RECENT_TTL, ac.FINAL_TTL)


@LOCMEM
class SingleFlightTests(SimpleTestCase):
    """While one request builds a range, others wait for it instead of calling the upstream API too."""

    def setUp(self):
        cache.clear()
        self.key = ac.make_key('summary', 'eka', 'NAGPUR', 'a', 'b')

    def test_a_waiting_request_gets_the_result_the_other_one_built(self):
        cache.add(self.key + ':lock', '1', 60)                       # another request is building it
        build = mock.Mock(side_effect=AssertionError('must not build'))

        def other_request_finishes(_seconds):
            ac._write(self.key, '{"from": "other"}', 60)
            cache.delete(self.key + ':lock')

        with mock.patch.object(ac.time, 'sleep', side_effect=other_request_finishes):
            self.assertEqual(ac.cached_json(self.key, 60, build), ('{"from": "other"}', 'wait'))
        build.assert_not_called()

    def test_if_the_other_request_gave_up_without_storing_we_build_our_own(self):
        cache.add(self.key + ':lock', '1', 60)
        build = mock.Mock(side_effect=lambda: ('{"own": 1}', True))
        with mock.patch.object(ac.time, 'sleep', side_effect=lambda _s: cache.delete(self.key + ':lock')):
            self.assertEqual(ac.cached_json(self.key, 60, build), ('{"own": 1}', 'bypass'))
        self.assertEqual(build.call_count, 1)

    def test_the_lock_is_released_even_when_building_fails(self):
        with self.assertRaises(RuntimeError):
            ac.cached_json(self.key, 60, mock.Mock(side_effect=RuntimeError('boom')))
        self.assertIsNone(cache.get(self.key + ':lock'))
        self.assertEqual(ac.cached_json(self.key, 60, lambda: ('{"ok": 1}', True))[1], 'miss')


# ── the endpoints ─────────────────────────────────────────────────────────────

SUMMARY_ROW = {'vendor': 'Eka', 'vehicle_number': 'MH40A1', 'dtc_code': '40.91', 'unified_dtc_code': 'MCU-MACH-OH',
               'description': 'Overheat', 'severity': 'High', 'system': 'MCU',
               'first_occurrence': '2026-11-17T09:00:00+05:30', 'last_occurrence': '2026-11-17T10:00:00+05:30'}
COUNTS_OK = {'success': True, 'data': {'results': [{'unified_dtc_code': 'MCU-MACH-OH', 'dtc_code': '40.91',
                                                     'description': 'Overheat', 'severity': 'High', 'count': 1}],
                                       'summary': {'total_events': 1, 'unique_alarms': 1}}, 'error': None}
COUNTS_DOWN = {'success': False, 'data': [], 'error': 'down'}


def summary_page(rows=None, has_next=False, cursor=None, success=True):
    return {'success': success, 'results': [dict(r) for r in (rows if rows is not None else [SUMMARY_ROW])],
            'has_next': has_next, 'next_cursor': cursor, 'error': None if success else 'boom'}


@LOCMEM
class SummaryEndpointTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        for name, value in (('fetch_dtc_symptoms', {}),):
            patcher = mock.patch.object(va, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_view(self, pages, counts=COUNTS_OK, query=None, project='NAGPUR'):
        query = {'start_date': '2026-11-10', 'end_date': '2026-11-12', **(query or {})}
        with mock.patch.object(va, 'fetch_events_summary', side_effect=pages) as events, \
                mock.patch.object(va, 'fetch_dtc_alarm_counts', return_value=counts) as counted:
            response = call(va.vehicle_alerts_summary_data, query, project)
        return response, events, counted

    def test_the_second_visit_is_a_cache_hit_and_does_not_call_the_upstream_api(self):
        first, events, counted = self.run_view([summary_page()])
        second, events2, counted2 = self.run_view([AssertionError('must not be called')])
        self.assertEqual(body(first)['alerts'], body(second)['alerts'])
        self.assertEqual((events2.call_count, counted2.call_count), (0, 0))
        self.assertIn('cache;desc="miss"', first['Server-Timing'])
        self.assertIn('cache;desc="hit"', second['Server-Timing'])

    def test_the_payload_says_when_it_was_built_and_is_the_same_on_a_hit(self):
        first, *_ = self.run_view([summary_page()])
        second, *_ = self.run_view([])
        self.assertTrue(body(first)['generated_at'])
        self.assertEqual(body(first)['generated_at'], body(second)['generated_at'])      # the build time, not the request time

    def test_every_page_is_fetched_and_the_whole_result_is_cached(self):
        pages = [summary_page(has_next=True, cursor='c2'), summary_page([{**SUMMARY_ROW, 'vehicle_number': 'MH40A2'}])]
        response, events, _ = self.run_view(pages)
        self.assertEqual(len(body(response)['alerts']), 2)
        self.assertEqual(events.call_count, 2)
        again, events2, _ = self.run_view([])
        self.assertEqual(len(body(again)['alerts']), 2)
        self.assertEqual(events2.call_count, 0)

    def test_a_page_that_fails_midway_gives_partial_data_that_is_never_cached(self):
        pages = [summary_page(has_next=True, cursor='c2'), summary_page(success=False)]
        response, *_ = self.run_view(pages)
        self.assertEqual(len(body(response)['alerts']), 1)
        self.assertTrue(body(response)['error'])
        retry, events, _ = self.run_view([summary_page()])
        self.assertEqual(events.call_count, 1)                                    # asked again, not served the partial copy
        self.assertIsNone(body(retry)['error'])

    def test_a_counts_outage_is_not_cached(self):
        self.run_view([summary_page()], counts=COUNTS_DOWN)
        _, events, counted = self.run_view([summary_page()])
        self.assertEqual((events.call_count, counted.call_count), (1, 1))

    def test_an_empty_range_is_not_cached_because_data_can_arrive_late(self):
        self.run_view([summary_page([])])
        _, events, _ = self.run_view([summary_page()])
        self.assertEqual(events.call_count, 1)

    def test_ranges_projects_and_vendors_do_not_share_entries(self):
        self.run_view([summary_page()])
        _, other_dates, _ = self.run_view([summary_page()], query={'end_date': '2026-11-13'})
        _, other_project, _ = self.run_view([summary_page()], project='ULTRATECH')
        self.assertEqual((other_dates.call_count, other_project.call_count), (1, 1))
        self.assertEqual(other_project.call_args.kwargs['vendor'], 'iplt')

    def test_refresh_fetches_again_unless_the_copy_was_only_just_built(self):
        self.run_view([summary_page()])
        _, events, _ = self.run_view([], query={'refresh': '1'})
        self.assertEqual(events.call_count, 0)                                    # built seconds ago: not hammered
        with mock.patch.object(ac, 'REFRESH_COOLDOWN', 0):
            cache.clear()
            self.run_view([summary_page()])
            response, events, _ = self.run_view([summary_page()], query={'refresh': '1'})
        self.assertEqual(events.call_count, 1)
        self.assertIn('cache;desc="miss"', response['Server-Timing'])

    def test_a_project_with_no_dtc_data_makes_no_call_and_stores_nothing(self):
        response, events, counted = self.run_view([], project='VECV')
        self.assertEqual((events.call_count, counted.call_count), (0, 0))
        self.assertTrue(body(response)['success'])


@LOCMEM
class VehicleEndpointTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        patcher = mock.patch.object(va, 'fetch_dtc_symptoms', return_value={})
        patcher.start()
        self.addCleanup(patcher.stop)

    def event_page(self, success=True, has_next=False, cursor=None):
        row = {'vehicle_number': 'MH40A1', 'dtc_code': '40.91', 'unified_dtc_code': 'MCU-MACH-OH', 'severity': 'High',
               'event_timestamp': '2026-11-17T10:00:00+05:30', 'first_occurrence': '2026-11-17T09:00:00+05:30',
               'last_occurrence': '2026-11-17T10:00:00+05:30'}
        return {'success': success, 'results': [dict(row)] if success else [], 'has_next': has_next,
                'next_cursor': cursor, 'error': None if success else 'boom'}

    def search(self, pages, vehicle='MH40A1', counts=COUNTS_OK):
        with mock.patch.object(va, 'fetch_alerts_page', side_effect=pages) as events, \
                mock.patch.object(va, 'fetch_dtc_alarm_counts', return_value=counts):
            response = call(va.vehicle_alerts_search, {'vehicle_number': vehicle, 'start_date': '2026-11-10', 'end_date': '2026-11-12'})
        return response, events

    def test_a_vehicle_search_is_cached_per_vehicle(self):
        self.search([self.event_page()])
        again, events = self.search([])
        self.assertEqual(events.call_count, 0)
        self.assertEqual(len(body(again)['alerts']), 1)
        _, other = self.search([self.event_page()], vehicle='MH40A2')
        self.assertEqual(other.call_count, 1)

    def test_a_search_with_a_failed_page_is_not_cached(self):
        self.search([self.event_page(has_next=True, cursor='c'), self.event_page(success=False)])
        _, events = self.search([self.event_page()])
        self.assertEqual(events.call_count, 1)

    def test_the_expand_events_are_fetched_once_per_vehicle_and_cached_for_every_code(self):
        def expand(code, pages, vehicle='MH40A1'):
            with mock.patch.object(va, 'fetch_alerts_page', side_effect=pages) as events:
                response = call(va.vehicle_alerts_events, {'vehicle_number': vehicle, 'code': code,
                                                           'start_date': '2026-11-10', 'end_date': '2026-11-12'})
            return response, events
        first, upstream = expand('MCU-MACH-OH', [self.event_page()])
        self.assertEqual(upstream.call_count, 1)
        self.assertEqual(len(body(first)['alerts']), 1)
        again, events = expand('MCU-MACH-OH', [])
        self.assertEqual(events.call_count, 0)
        self.assertEqual(len(body(again)['alerts']), 1)
        other_code, events = expand('VCU-OTHER-CODE', [])          # another code of the same vehicle: no new fetch
        self.assertEqual(events.call_count, 0)
        self.assertEqual(body(other_code)['alerts'], [])
        _, other_vehicle = expand('MCU-MACH-OH', [self.event_page()], vehicle='MH40A2')
        self.assertEqual(other_vehicle.call_count, 1)

    def test_missing_vehicle_is_still_a_400(self):
        self.assertEqual(call(va.vehicle_alerts_search, {}).status_code, 400)
        self.assertEqual(call(va.vehicle_alerts_events, {}).status_code, 400)


# ── the page keeps its own saved copy too ─────────────────────────────────────

class BrowserCopyTests(SimpleTestCase):
    def test_the_page_saves_only_complete_results_for_this_tab_and_offers_a_refresh(self):
        text = (Path(__file__).parent / 'templates' / 'vehicle' / 'vehicle_alerts.html').read_text(encoding='utf-8')
        self.assertIn('sessionStorage', text)                       # per tab: never shared between people
        self.assertNotIn('localStorage.setItem(FLEET', text)
        self.assertIn('if(data.complete === true) await saveFleet(text)', text)
        self.assertIn("new CompressionStream('gzip')", text)           # a multi-MB fleet is compressed to fit the tab's storage
        self.assertIn('id="refreshDataBtn"', text)
        self.assertIn("params.set('refresh', '1')", text)


# ── the vendor ("master") code never reaches the browser ──────────────────────

VENDOR_ONLY = ('40.91', '87.91', 'VCU-104', 'MCU-007')


def no_vendor_codes(testcase, response):
    """Nothing in the response, as the Network tab would show it, carries a vendor code or id."""
    text = response.content.decode()
    for secret in VENDOR_ONLY:
        testcase.assertNotIn(secret, text)
    testcase.assertNotIn('"dtc_code"', text)
    testcase.assertNotIn('"dtc_id"', text)


def with_ids(row, **extra):
    return {**row, 'dtc_id': 'MCU-007', **extra}


@LOCMEM
class NoVendorCodesTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        patcher = mock.patch.object(va, 'fetch_dtc_symptoms', return_value={})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_fleet_summary_has_no_vendor_codes_and_is_keyed_by_the_unified_code(self):
        counts = {'success': True, 'data': {'results': [
            {'unified_dtc_code': 'MCU-MACH-OH', 'dtc_code': '40.91', 'dtc_id': 'MCU-007', 'description': 'Overheat',
             'severity': 'High', 'count': 3}], 'summary': {}}, 'error': None}
        page = {'success': True, 'results': [with_ids(SUMMARY_ROW)], 'has_next': False, 'next_cursor': None, 'error': None}
        with mock.patch.object(va, 'fetch_events_summary', return_value=page),                 mock.patch.object(va, 'fetch_dtc_alarm_counts', return_value=counts):
            response = call(va.vehicle_alerts_summary_data, {'start_date': '2026-11-10', 'end_date': '2026-11-12'})
        no_vendor_codes(self, response)
        data = body(response)
        self.assertEqual(data['alerts'][0]['code'], 'MCU-MACH-OH')
        self.assertEqual(data['counts_by_code'], {'MCU-MACH-OH': 3})
        self.assertEqual(data['counts_list'][0]['code'], 'MCU-MACH-OH')

    def test_a_vehicle_search_has_no_vendor_codes(self):
        row = with_ids({'vehicle_number': 'MH40A1', 'dtc_code': '40.91', 'unified_dtc_code': 'MCU-MACH-OH', 'severity': 'High',
                        'event_timestamp': '2026-11-17T10:00:00+05:30'})
        page = {'success': True, 'results': [row], 'has_next': False, 'next_cursor': None, 'error': None}
        counts = {'success': True, 'data': {'results': [{'unified_dtc_code': 'MCU-MACH-OH', 'dtc_code': '40.91',
                                                          'description': 'Overheat', 'count': 1}]}, 'error': None}
        with mock.patch.object(va, 'fetch_alerts_page', return_value=page),                 mock.patch.object(va, 'fetch_dtc_alarm_counts', return_value=counts):
            response = call(va.vehicle_alerts_search, {'vehicle_number': 'MH40A1'})
        no_vendor_codes(self, response)
        self.assertEqual(body(response)['alerts'][0]['alarm_count'], 1)

    def test_expanding_a_row_filters_by_the_unified_code_and_never_asks_for_the_vendor_code(self):
        def event(unified, vendor):
            return with_ids({'vehicle_number': 'MH40A1', 'dtc_code': vendor, 'unified_dtc_code': unified, 'severity': 'High',
                             'event_timestamp': '2026-11-17T10:00:00+05:30'})
        page = {'success': True, 'results': [event('MCU-MACH-OH', '40.91'), event('VCU-ECMP-CMDRSP', '87.91')],
                'has_next': False, 'next_cursor': None, 'error': None}
        with mock.patch.object(va, 'fetch_alerts_page', return_value=page) as upstream:
            response = call(va.vehicle_alerts_events, {'vehicle_number': 'MH40A1', 'code': 'mcu-mach-oh'})
            other = call(va.vehicle_alerts_events, {'vehicle_number': 'MH40A1', 'code': 'VCU-ECMP-CMDRSP'})
        no_vendor_codes(self, response)
        no_vendor_codes(self, other)
        self.assertEqual([a['code'] for a in body(response)['alerts']], ['MCU-MACH-OH'])
        self.assertEqual([a['code'] for a in body(other)['alerts']], ['VCU-ECMP-CMDRSP'])
        self.assertEqual(upstream.call_count, 1)                   # one fetch of the vehicle serves every code
        self.assertNotIn('dtc_code', upstream.call_args.kwargs)

    def test_a_row_without_a_unified_code_gets_a_stable_stand_in_not_the_vendor_code(self):
        from vehicle.service.dtc_codes import public_code
        a = public_code({'dtc_code': '95.61', 'dtc_id': 'VCU-104'})
        self.assertTrue(a.startswith('UNMAPPED-'))
        self.assertNotIn('95.61', a)
        self.assertEqual(a, public_code({'dtc_code': '95.61', 'dtc_id': 'VCU-104'}))              # stable
        self.assertNotEqual(a, public_code({'dtc_code': '95.62', 'dtc_id': 'VCU-105'}))           # distinct faults stay distinct
        self.assertEqual(public_code({}), 'UNMAPPED')
        self.assertEqual(public_code({'unified_dtc_code': ' mcu-x '}), 'MCU-X')


class PaginationMarkupTests(SimpleTestCase):
    """The alarms table draws one page at a time; filters, search and the CSV cover every page."""

    def setUp(self):
        self.text = (Path(__file__).parent / 'templates' / 'vehicle' / 'vehicle_alerts.html').read_text(encoding='utf-8')

    def test_the_page_has_a_pager_with_rows_per_page(self):
        for marker in ('id="tablePager"', 'id="pagerInfo"', 'id="pagerPages"', 'id="pageSizeSel"'):
            self.assertIn(marker, self.text)

    def test_filtering_works_on_the_data_so_it_covers_every_page(self):
        self.assertIn('FILTERED = all.filter(g=>_groupVisible(g, sysF, q))', self.text)
        self.assertIn('function applyFilters(){ rebuildTable(true); }', self.text)      # a filter goes back to page 1

    def test_the_csv_download_is_every_filtered_row_not_just_the_drawn_page(self):
        csv = self.text[self.text.index('function downloadTableCSV()'):]
        csv = csv[:csv.index('const blob')]
        self.assertIn('FILTERED.forEach(grp=>', csv)
        self.assertNotIn("querySelectorAll('#alertsTbody tr.group-row')", csv)


# ── review hardening ──────────────────────────────────────────────────────────

@LOCMEM
class RequestValidationTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_bad_dates_and_vehicles_are_refused_before_any_cache_key_or_upstream_call(self):
        with mock.patch.object(va, 'fetch_events_summary') as up:
            for q in ({'start_date': 'x', 'end_date': 'y'},
                      {'start_date': '2026-11-05', 'end_date': '2026-11-01'},
                      {'start_date': '2026-01-01', 'end_date': '2026-11-01'},
                      {'start_date': '2026-11-01'}):
                self.assertEqual(call(va.vehicle_alerts_summary_data, q).status_code, 400, q)
            up.assert_not_called()
        for v in ('a' * 80, 'MH 40;DROP', '../x'):
            r = call(va.vehicle_alerts_search, {'vehicle_number': v, 'start_date': '2026-11-01', 'end_date': '2026-11-02'})
            self.assertEqual(r.status_code, 400, v)

    def test_clean_range_normalises_empty_values(self):
        self.assertEqual(ac.clean_range('', None), (None, None))
        self.assertEqual(ac.clean_range(' 2026-11-01 ', '2026-11-02'), ('2026-11-01', '2026-11-02'))

    def test_refresh_is_limited_per_user(self):
        request = RequestFactory().get('/x/')
        request.user = _User()
        self.assertTrue(ac.may_refresh(request))
        self.assertFalse(ac.may_refresh(request))


@LOCMEM
class StaleAndNegativeCacheTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.key = ac.make_key('summary', 'eka', 'NAGPUR', '2026-11-01', '2026-11-02')

    def test_a_failed_refresh_serves_the_good_stored_copy(self):
        ac.cached_json(self.key, 60, lambda: ('{"good": 1}', True))
        cache.delete(self.key + ':recent')
        text, how = ac.cached_json(self.key, 60, lambda: ('{"error": "x"}', False), refresh=True)
        self.assertEqual((text, how), ('{"good": 1}', 'stale'))
        self.assertEqual(ac.cached_json(self.key, 60, lambda: ('{}', True))[0], '{"good": 1}')

    def test_waiters_reuse_a_builders_partial_result_instead_of_building_their_own(self):
        cache.set(self.key + ':lock', '1', 30)                   # someone else is building
        ac._write_negative(self.key, '{"partial": 1}')
        build = mock.Mock(return_value=('{"mine": 1}', True))
        with mock.patch.object(ac.time, 'sleep'):
            text, how = ac.cached_json(self.key, 60, build)
        self.assertEqual((text, how), ('{"partial": 1}', 'wait'))
        build.assert_not_called()
        self.assertIsNone(ac._read(self.key))                    # and it was never stored as the real copy


class StandInCodeTests(SimpleTestCase):
    def test_the_stand_in_is_keyed_so_a_vendor_code_cannot_be_brute_forced(self):
        import hashlib
        from vehicle.service.dtc_codes import public_code
        row = {'dtc_code': '87.91', 'dtc_id': ''}
        code = public_code(row)
        self.assertTrue(code.startswith('UNMAPPED-'))
        plain = hashlib.sha1('87.91|'.encode()).hexdigest()[:8].upper()
        self.assertNotIn(plain, code)
        self.assertEqual(code, public_code(dict(row)))           # stable
        self.assertNotEqual(code, public_code({'dtc_code': '87.92', 'dtc_id': ''}))


class FleetScopeTests(SimpleTestCase):
    def test_the_saved_copy_is_scoped_to_user_session_and_project(self):
        def scope(user, session, spv):
            request = RequestFactory().get('/x/')
            request.user = type('U', (), {'pk': user})()
            request.session = type('S', (), {'session_key': session})()
            return va._fleet_scope(request, spv)
        a = scope(1, 'sess-a', 'NAGPUR')
        self.assertEqual(a, scope(1, 'sess-a', 'NAGPUR'))
        self.assertNotEqual(a, scope(2, 'sess-a', 'NAGPUR'))     # another user
        self.assertNotEqual(a, scope(1, 'sess-b', 'NAGPUR'))     # the same user after a new login
        self.assertNotEqual(a, scope(1, 'sess-a', 'ULTRATECH'))  # another project
        text = (Path(__file__).parent / 'templates' / 'vehicle' / 'vehicle_alerts.html').read_text(encoding='utf-8')
        self.assertIn('FLEET_SCOPE', text)
        self.assertIn('purgeOtherScopes', text)
        self.assertIn('data.complete === false', text)


@LOCMEM
class SecondReviewTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.key = ac.make_key('summary', 'eka', 'NAGPUR', '2026-11-01', '2026-11-02')

    def test_a_new_build_does_not_hand_waiters_an_older_failure(self):
        ac._write_negative(self.key, '{"old": "failure"}')
        seen = {}

        def build():
            seen['nc'] = ac._read(self.key + ':nc')
            return '{"fresh": 1}', True
        ac.cached_json(self.key, 60, build)
        self.assertIsNone(seen['nc'])

    def test_a_stale_answer_is_flagged_in_a_header_the_page_can_read(self):
        resp = ac.json_response('{}', 'stale', 0)
        self.assertEqual(resp['X-Data-Stale'], '1')
        self.assertNotIn('X-Data-Stale', ac.json_response('{}', 'hit', 0))

    def test_the_cache_version_was_bumped_past_the_unkeyed_stand_in_copies(self):
        self.assertNotIn(':v2', ac.KEY_PREFIX)

    def test_the_page_explains_a_refused_range_and_checks_the_limit_before_fetching(self):
        text = (Path(__file__).parent / 'templates' / 'vehicle' / 'vehicle_alerts.html').read_text(encoding='utf-8')
        self.assertIn('resp.status === 400', text)
        self.assertIn('MAX_RANGE_DAYS = 93', text)
        self.assertIn('X-Data-Stale', text)

    def test_real_registration_formats_pass_the_vehicle_check(self):
        for v in ('MH40BG1234', 'MH 40 BG 1234', 'MH-40-BG-1234', 'mh40bg1234', 'MH40_1234', 'UP32.1'):
            self.assertEqual(ac.clean_vehicle(v), v)

    def test_a_dtc_export_says_so_when_the_symptoms_catalogue_stayed_down(self):
        from vehicle import dtc_alerts_export as ex
        for mode in (ex.DETAILED, ex.SUMMARISED):
            data, _ = ex.build_workbook_from_counts({}, {}, 0, {'spv': 'NAGPUR', 'symptoms_unavailable': True}, mode)
            from io import BytesIO
            from openpyxl import load_workbook
            wb = load_workbook(BytesIO(data))
            self.assertIn('Notes', wb.sheetnames)
            self.assertIn('catalogue could not be reached', wb['Notes']['A2'].value)
