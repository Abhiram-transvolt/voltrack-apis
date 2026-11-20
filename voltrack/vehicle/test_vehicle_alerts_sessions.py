"""DTC Alerts page against the sessions-based events API (Webhooks service)."""
import importlib
from unittest import mock

from django.test import SimpleTestCase, override_settings

from vehicle.service import webhook_Service as ws

# vehicle.views re-exports a function named vehicle_alerts, which shadows the module of the same name.
va = importlib.import_module('vehicle.views.vehicle_alerts')

WEBHOOK_SETTINGS = override_settings(WEBHOOK_URL_ALERT='http://webhooks.test/api', WEBHOOK_URL_ALERT_KEY='k')
LOCMEM = override_settings(
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'dtc-sessions-tests'}}
)


def _response(payload):
    resp = mock.Mock()
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


class DateConversionTests(SimpleTestCase):
    def test_an_ist_day_becomes_its_utc_edges(self):
        self.assertEqual(ws._ist_day_to_utc('2026-10-10'), '2026-10-09T18:30:00')
        self.assertEqual(ws._ist_day_to_utc('2026-10-10', end=True), '2026-10-10T18:30:00')

    def test_values_that_are_not_plain_dates_pass_through(self):
        self.assertEqual(ws._ist_day_to_utc('2026-10-10T05:00:00'), '2026-10-10T05:00:00')
        self.assertIsNone(ws._ist_day_to_utc(None))

    @WEBHOOK_SETTINGS
    def test_the_events_call_sends_utc_edges_and_a_page_size_the_api_accepts(self):
        with mock.patch.object(ws.requests, 'get', return_value=_response({'results': [], 'has_next': False})) as get:
            ws.fetch_alerts_page(vendor='eka', spv='NAGPUR', start_date='2026-10-10', end_date='2026-10-11',
                                 page_size=5000)
        params = get.call_args.kwargs['params']
        self.assertEqual(params['start_date'], '2026-10-09T18:30:00')
        self.assertEqual(params['end_date'], '2026-10-11T18:30:00')
        self.assertEqual(params['page_size'], ws.EVENTS_MAX_PAGE_SIZE)

    @WEBHOOK_SETTINGS
    def test_the_summary_call_keeps_plain_ist_days(self):
        with mock.patch.object(ws.requests, 'get', return_value=_response({'results': [], 'has_next': False})) as get:
            ws.fetch_events_summary(vendor='eka', spv='NAGPUR', start_date='2026-10-10', end_date='2026-10-11')
        params = get.call_args.kwargs['params']
        self.assertEqual((params['start_date'], params['end_date']), ('2026-10-10', '2026-10-11'))


class SessionFieldTests(SimpleTestCase):
    def alert(self, **extra):
        return {'vehicle_number': 'MH12AB1234', 'dtc_code': '90.59', 'severity': 'high',
                'event_timestamp': '2026-11-16T12:26:04.273000+05:30',
                'first_occurrence': '2026-11-16T07:05:59.982000+05:30',
                'last_occurrence': '2026-11-16T12:26:04.273000+05:30',
                'received_at': '2026-11-16T07:10:48.045982+05:30', **extra}

    def test_a_session_gets_ist_bounds_and_a_length(self):
        out = va._normalise_alert(self.alert(), 'eka', {})
        self.assertEqual(out['first_occurrence_dt'], '2026-11-16T07:05:59.982000+05:30')
        self.assertEqual(out['last_occurrence_dt'], '2026-11-16T12:26:04.273000+05:30')
        self.assertEqual(out['duration_seconds'], 19204)            # 5h 20m 4s
        self.assertEqual(out['severity'], 'High')

    def test_utc_timestamps_are_shown_in_ist(self):
        out = va._normalise_alert(self.alert(first_occurrence='2026-11-16T01:30:00+00:00',
                                             last_occurrence='2026-11-16T02:30:00+00:00'), 'eka', {})
        self.assertEqual(out['first_occurrence_dt'], '2026-11-16T07:00:00+05:30')
        self.assertEqual(out['duration_seconds'], 3600)

    def test_a_vendor_without_sessions_is_a_zero_length_one(self):
        alert = self.alert()
        del alert['first_occurrence'], alert['last_occurrence']
        out = va._normalise_alert(alert, 'iplt', {})
        self.assertEqual(out['first_occurrence_dt'], out['last_occurrence_dt'])
        self.assertEqual(out['duration_seconds'], 0)

    def test_a_row_with_no_time_at_all_has_no_length(self):
        out = va._normalise_alert({'vehicle_number': 'MH1', 'dtc_code': 'x', 'severity': ''}, 'eka', {})
        self.assertIsNone(out['first_occurrence_dt'])
        self.assertIsNone(out['duration_seconds'])

    def test_symptoms_and_causes_come_from_the_catalogue_by_unified_code(self):
        catalogue = {'VCU-X': {'symptoms': ['Derate'], 'causes': ['Loose wire'], 'precautions': 'Reset'}}
        out = va._normalise_alert(self.alert(unified_dtc_code='vcu-x'), 'eka', {}, catalogue)
        self.assertEqual((out['symptoms'], out['causes'], out['precautions']), (['Derate'], ['Loose wire'], 'Reset'))

    def test_an_unmapped_code_has_empty_lists(self):
        out = va._normalise_alert(self.alert(unified_dtc_code=''), 'eka', {}, {'VCU-X': {'symptoms': ['Derate']}})
        self.assertEqual((out['symptoms'], out['causes']), ([], []))

    def test_summary_rows_carry_their_first_occurrence_too(self):
        row = {'severity': 'Unknown', 'first_occurrence': '2026-11-15T07:22:03+05:30',
               'last_occurrence': '2026-11-16T11:48:01+05:30'}
        out = va._normalise_summary_row(row, 'eka')
        self.assertEqual(out['first_occurrence_dt'], '2026-11-15T07:22:03+05:30')
        self.assertEqual(out['last_occurrence_dt'], '2026-11-16T11:48:01+05:30')


class CountsTests(SimpleTestCase):
    def test_alarms_are_named_from_description(self):
        result = {'success': True, 'data': {'results': [
            {'dtc_code': '87.91', 'unified_dtc_code': 'VCU-ECMP-CMDRSP', 'description': 'Ecompressor CMD Response Fault',
             'severity': 'Unknown', 'count': 265}],
            'summary': {'total_events': 265, 'unique_alarms': 1}}}
        by_code, listing, summary = va._parse_counts(result, 'eka')
        self.assertEqual(listing[0]['name'], 'Ecompressor CMD Response Fault')
        self.assertEqual(listing[0]['severity'], 'Unknown')
        self.assertEqual(summary['unique_alarms'], 1)
        self.assertEqual(by_code, {'VCU-ECMP-CMDRSP': 265})          # keyed by the unified code, not 87.91
        self.assertEqual(listing[0]['code'], 'VCU-ECMP-CMDRSP')
        self.assertNotIn('dtc_code', listing[0])

    def test_a_code_returned_twice_is_not_added_together(self):
        # each count is distinct vehicles, so the same vehicles would be counted twice
        result = {'success': True, 'data': {'results': [
            {'unified_dtc_code': 'X-Y-Z', 'description': 'A', 'severity': 'High', 'count': 7},
            {'unified_dtc_code': 'X-Y-Z', 'description': 'B', 'severity': 'Low', 'count': 9}]}}
        by_code, _, _ = va._parse_counts(result, 'eka')
        self.assertEqual(by_code, {'X-Y-Z': 9})

    def test_severity_counts_keep_unknown(self):
        counts = va._new_severity_counts()
        for sev in ('Critical', 'High', 'Med', 'Medium', 'Low', 'Unknown', '', 'Odd'):
            va._count_severity(counts, sev)
        self.assertEqual(counts, {'critical': 1, 'high': 1, 'medium': 2, 'low': 1, 'unknown': 3})


@WEBHOOK_SETTINGS
@LOCMEM
class SymptomsCatalogueTests(SimpleTestCase):
    def setUp(self):
        ws.cache.clear()

    def payload(self):
        return {'count': 2, 'results': [
            {'unified_dtc_code': 'VCU-BMSA-CURLIM', 'precautions': 'Reset', 'symptoms': [], 'causes': ['Controller issue']},
            {'unified_dtc_code': '', 'symptoms': ['ignored']},
        ]}

    def test_indexed_by_upper_case_unified_code_and_cached(self):
        with mock.patch.object(ws.requests, 'get', return_value=_response(self.payload())) as get:
            first = ws.fetch_dtc_symptoms()
            second = ws.fetch_dtc_symptoms()
        self.assertEqual(first, {'VCU-BMSA-CURLIM': {'symptoms': [], 'causes': ['Controller issue'], 'precautions': 'Reset'}})
        self.assertEqual(second, first)
        self.assertEqual(get.call_count, 1)

    def test_a_failure_gives_an_empty_lookup_remembered_only_briefly(self):
        with mock.patch.object(ws.requests, 'get', side_effect=ws.requests.exceptions.ConnectionError('down')) as get:
            self.assertEqual(ws.fetch_dtc_symptoms(), {})
            self.assertEqual(ws.fetch_dtc_symptoms(), {})        # no second wait on a dead service
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.kwargs['timeout'], ws.SYMPTOMS_TIMEOUT)
        self.assertLessEqual(ws.SYMPTOMS_FAILURE_CACHE_SECONDS, 60)
        ws.cache.delete(ws.SYMPTOMS_CACHE_KEY)                    # the short memory expires
        with mock.patch.object(ws.requests, 'get', return_value=_response(self.payload())):
            self.assertIn('VCU-BMSA-CURLIM', ws.fetch_dtc_symptoms())
