import io
import tempfile
from datetime import timedelta
from unittest import mock

import openpyxl
from django.contrib.auth.models import Group, User
from django.core.files.storage import default_storage
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import timezone

from dashboard.models import GroupAccess, Notification, Page, Project
from reports import tasks
from reports.models.report_export_job import ReportExportJob
from vehicle import dtc_alerts_export as export
from vehicle.views import vehicle_alerts_export as views_export

ISOLATED_CACHE = override_settings(
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'dtc-export-tests'}}
)


def event(vehicle, code, ts, severity='High', system='battery', **extra):
    return {'vehicle_number': vehicle, 'dtc_code': code, 'event_timestamp': ts, 'severity': severity,
            'system': system, 'description': f'Fault {code}', 'subsystem': 'cells',
            'symptoms': ['Derate'], 'causes': ['Loose wire'], **extra}


# 18:30 UTC is midnight IST: the day-wise counts have to follow the IST date.
EVENTS = [
    event('MH01', 'P1', '2026-10-10T08:00:00+00:00'),
    event('MH01', 'P1', '2026-10-10T08:00:30+00:00'),
    event('MH01', 'P1', '2026-10-10T18:29:59+00:00'),      # 23:59:59 IST, still 10 Oct
    event('MH01', 'P1', '2026-10-10T18:30:00+00:00'),      # 00:00:00 IST, 11 Oct
    event('MH01', 'P2', '2026-10-11T10:00:00+00:00', severity='Low'),
    event('MH02', 'P1', '2026-10-11T10:00:00+00:00', severity='Critical'),
]


class BuildWorkbookTests(TestCase):
    def build(self, filters=None, events=EVENTS):
        filters = {'spv': 'ULTRATECH', 'start_date': '2026-10-10', 'end_date': '2026-10-11', **(filters or {})}
        content, total = export.build_workbook(events, 'iplt', filters)
        return openpyxl.load_workbook(io.BytesIO(content)), total

    @staticmethod
    def rows(ws):
        return [[c.value for c in row] for row in ws.iter_rows(min_row=2)]

    def test_three_sheets_and_the_event_total(self):
        wb, total = self.build()
        self.assertEqual(wb.sheetnames, ['Summary', 'Day-wise', 'Daily Totals', 'Events'])
        self.assertEqual(total, 6)

    def test_summary_has_one_row_per_vehicle_and_code_with_totals(self):
        wb, _ = self.build()
        header = [c.value for c in wb['Summary'][1]]
        rows = {(r[0], r[header.index('Description')]): r for r in self.rows(wb['Summary'])}
        self.assertEqual(set(rows), {('MH01', 'Fault P1'), ('MH01', 'Fault P2'), ('MH02', 'Fault P1')})
        self.assertEqual(rows[('MH01', 'Fault P1')][header.index('Total Sessions')], 4)
        self.assertEqual(rows[('MH01', 'Fault P1')][header.index('Days With Occurrences')], 2)
        # Critical first, then by how often it happened
        self.assertEqual([r[0] for r in self.rows(wb['Summary'])][0], 'MH02')

    def test_day_wise_counts_follow_the_ist_date(self):
        wb, _ = self.build()
        header = [c.value for c in wb['Day-wise'][1]]
        rows = [r for r in self.rows(wb['Day-wise']) if r[0] == 'MH01' and r[header.index('Description')] == 'Fault P1']
        by_day = {r[header.index('Date')]: r[header.index('Sessions')] for r in rows}
        self.assertEqual(by_day, {'10 Oct 2026': 3, '11 Oct 2026': 1})
        first = next(r for r in rows if r[header.index('Date')] == '10 Oct 2026')
        self.assertEqual(first[header.index('First Time (IST)')], '13:30:00')
        self.assertEqual(first[header.index('Last Time (IST)')], '23:59:59')

    def test_every_day_wise_row_adds_up_to_the_summary_total(self):
        wb, total = self.build()
        header = [c.value for c in wb['Day-wise'][1]]
        self.assertEqual(sum(r[header.index('Sessions')] for r in self.rows(wb['Day-wise'])), total)

    def test_daily_totals_across_the_fleet(self):
        wb, _ = self.build()
        self.assertEqual(self.rows(wb['Daily Totals']), [
            ['10 Oct 2026', 3, 1, 1],       # date, occurrences, vehicles, distinct codes
            ['11 Oct 2026', 3, 2, 2],
        ])

    def test_severity_and_system_filters_apply(self):
        wb, total = self.build({'severities': ['Critical', 'Low']})
        self.assertEqual(total, 2)
        wb, total = self.build({'system': 'motor'})
        self.assertEqual(total, 0)
        self.assertEqual(self.rows(wb['Summary']), [])

    def test_medium_filter_matches_the_med_spelling(self):
        events = [event('MH03', 'P9', '2026-10-10T08:00:00+00:00', severity='Med')]
        _, total = self.build({'severities': ['Medium']}, events=events)
        self.assertEqual(total, 1)

    def test_events_without_a_valid_time_are_still_counted(self):
        wb, total = self.build(events=[event('MH04', 'P5', None), event('MH04', 'P5', 'not-a-date')])
        self.assertEqual(total, 2)
        header = [c.value for c in wb['Day-wise'][1]]
        self.assertEqual(self.rows(wb['Day-wise'])[0][header.index('Date')], 'No time')

    def test_a_code_with_two_severities_is_counted_under_each(self):
        events = [
            event('MH05', 'P9', '2026-10-10T08:00:00+00:00', severity='High'),
            event('MH05', 'P9', '2026-10-10T09:00:00+00:00', severity='High'),
            event('MH05', 'P9', '2026-10-10T10:00:00+00:00', severity='Critical'),
        ]
        wb, total = self.build(events=events)
        self.assertEqual(total, 3)
        summary = [r for r in self.rows(wb['Summary']) if r[0] == 'MH05']
        header = [c.value for c in wb['Summary'][1]]
        by_severity = {r[header.index('Severity')]: r[header.index('Total Sessions')] for r in summary}
        self.assertEqual(by_severity, {'High': 2, 'Critical': 1})

    def test_only_recent_event_ids_are_remembered(self):
        agg = export.Aggregator('iplt', {'spv': 'ULTRATECH'})
        with mock.patch.object(export, 'DEDUPE_WINDOW', 3):
            for n in range(10):
                agg.add(event('MH08', 'P1', '2026-10-10T08:00:00+00:00', id=f'e{n}'))
        self.assertEqual(len(agg._seen), 3)               # memory does not follow the event count
        self.assertEqual(agg.total, 10)

    def test_the_same_event_id_is_counted_once(self):
        events = [event('MH06', 'P1', '2026-10-10T08:00:00+00:00', id='e1'),
                  event('MH06', 'P1', '2026-10-10T08:00:00+00:00', id='e1'),
                  event('MH06', 'P1', '2026-10-10T09:00:00+00:00', id='e2')]
        _wb, total = self.build(events=events)
        self.assertEqual(total, 2)

    def test_text_from_the_events_api_never_becomes_a_formula(self):
        events = [event('MH07', 'P1', '2026-10-10T08:00:00+00:00', description='=HYPERLINK("http://x","click")')]
        wb, _total = self.build(events=events)
        header = [c.value for c in wb['Summary'][1]]
        for sheet, column in (('Summary', 'Description'), ('Events', 'Description')):
            col = [c.value for c in wb[sheet][1]].index(column) + 1
            cell = wb[sheet].cell(row=2, column=col)
            self.assertEqual(cell.value, '=HYPERLINK("http://x","click")')
            self.assertNotEqual(cell.data_type, 'f')

    def test_the_unified_code_is_shown_but_the_vendors_own_code_never_is(self):
        events = [event('MH01', 'P1', '2026-10-10T08:00:00+00:00', unified_dtc_code='VCU-BMSA-CURLIM')]
        for spv in ('ULTRATECH', 'MBMT', 'NAGPUR'):
            wb, _ = self.build({'spv': spv}, events=events)
            for name in wb.sheetnames:
                header = [c.value for c in wb[name][1]]
                # the only header that mentions a DTC is the unified code (not on the totals-only sheets)
                self.assertEqual([h for h in header if 'dtc' in str(h).lower()],
                                 ['Unified DTC Code'] if name in ('Summary', 'Day-wise', 'Events') else [], (spv, name))
                cells = [str(c.value) for row in wb[name].iter_rows(min_row=2) for c in row]
                # the vendor code in the fixture is P1; descriptions ("Fault P1") are free text from the API
                self.assertNotIn('P1', cells)
            col = [c.value for c in wb['Summary'][1]].index('Unified DTC Code')
            self.assertEqual(self.rows(wb['Summary'])[0][col], 'VCU-BMSA-CURLIM')

    def test_only_nagpur_gets_a_subsystem_column(self):
        wb, _ = self.build({'spv': 'NAGPUR'})
        self.assertIn('Subsystem', [c.value for c in wb['Summary'][1]])
        wb, _ = self.build({'spv': 'ULTRATECH'})
        self.assertNotIn('Subsystem', [c.value for c in wb['Summary'][1]])


class SessionTests(TestCase):
    """The events API returns sessions: one row per run of an alarm, first to last occurrence."""

    def build(self, events, filters=None, symptoms=None, mode=export.DETAILED):
        filters = {'spv': 'NAGPUR', 'start_date': '2026-10-10', 'end_date': '2026-10-11', **(filters or {})}
        content, total = export.build_workbook(events, 'eka', filters, mode, symptoms)
        return openpyxl.load_workbook(io.BytesIO(content)), total

    @staticmethod
    def rows(ws):
        return [[c.value for c in row] for row in ws.iter_rows(min_row=2)]

    def session(self, start, end, **extra):
        return event('MH10', 'P1', end, first_occurrence=start, last_occurrence=end, **extra)

    def test_first_and_last_occurrence_span_every_session(self):
        wb, total = self.build([
            self.session('2026-10-11T02:00:00+00:00', '2026-10-11T03:00:00+00:00'),     # newest first, as the API sends
            self.session('2026-10-10T07:00:00+00:00', '2026-10-10T08:00:00+00:00'),
        ])
        header = [c.value for c in wb['Summary'][1]]
        row = self.rows(wb['Summary'])[0]
        self.assertEqual(total, 2)
        self.assertEqual(row[header.index('Total Sessions')], 2)
        self.assertEqual(row[header.index('First Occurrence')], '10 Oct 2026 12:30:00')    # earliest start, IST
        self.assertEqual(row[header.index('Last Occurrence')], '11 Oct 2026 08:30:00')     # latest end, IST

    def test_a_session_is_counted_on_the_day_it_started(self):
        # 23:00 IST on the 10th to 01:00 IST on the 11th
        wb, _ = self.build([self.session('2026-10-10T17:30:00+00:00', '2026-10-10T19:30:00+00:00')])
        header = [c.value for c in wb['Day-wise'][1]]
        rows = self.rows(wb['Day-wise'])
        self.assertEqual([(r[header.index('Date')], r[header.index('Sessions')]) for r in rows], [('10 Oct 2026', 1)])
        self.assertEqual(rows[0][header.index('First Time (IST)')], '23:00:00')
        self.assertEqual(rows[0][header.index('Last Time (IST)')], '01:00:00')

    def test_vendors_without_sessions_fall_back_to_the_event_time(self):
        wb, _ = self.build([event('MH11', 'P1', '2026-10-10T08:00:00+00:00')])
        header = [c.value for c in wb['Summary'][1]]
        row = self.rows(wb['Summary'])[0]
        self.assertEqual(row[header.index('First Occurrence')], row[header.index('Last Occurrence')])

    def test_events_with_no_severity_are_kept_as_unknown(self):
        events = [self.session('2026-10-10T07:00:00+00:00', '2026-10-10T08:00:00+00:00', severity='Unknown'),
                  self.session('2026-10-10T09:00:00+00:00', '2026-10-10T10:00:00+00:00', severity='')]
        wb, total = self.build(events)
        self.assertEqual(total, 2)
        header = [c.value for c in wb['Summary'][1]]
        self.assertEqual([r[header.index('Severity')] for r in self.rows(wb['Summary'])], ['Unknown'])
        self.assertEqual(self.rows(wb['Summary'])[0][header.index('Total Sessions')], 2)
        self.assertEqual(self.build(events, {'severities': ['Unknown']})[1], 2)
        self.assertEqual(self.build(events, {'severities': ['High']})[1], 0)

    def test_the_summarised_report_splits_out_unknown_severity(self):
        events = [self.session('2026-10-10T07:00:00+00:00', '2026-10-10T08:00:00+00:00', severity='Unknown'),
                  self.session('2026-10-10T09:00:00+00:00', '2026-10-10T10:00:00+00:00', severity='High')]
        wb, total = self.build(events, mode=export.SUMMARISED)
        header = [c.value for c in wb['Vehicle Summary'][1]]
        row = self.rows(wb['Vehicle Summary'])[0]
        self.assertEqual(row[header.index('Unknown Sessions')], 1)
        self.assertEqual(row[header.index('High Sessions')], 1)
        severity_total = sum(row[header.index(f'{s} Sessions')] for s in export.SEVERITIES)
        self.assertEqual(severity_total, row[header.index('Total Sessions')])
        self.assertEqual(total, 2)

    def test_symptoms_and_causes_come_from_the_catalogue(self):
        ev = self.session('2026-10-10T07:00:00+00:00', '2026-10-10T08:00:00+00:00',
                          unified_dtc_code='vcu-bmsa-curlim', symptoms=[], causes=[])
        catalogue = {'VCU-BMSA-CURLIM': {'symptoms': ['Derate'], 'causes': ['Controller issue', 'No LV supply']}}
        wb, _ = self.build([ev], symptoms=catalogue)
        header = [c.value for c in wb['Summary'][1]]
        row = self.rows(wb['Summary'])[0]
        self.assertEqual(row[header.index('Symptoms')], 'Derate')
        self.assertEqual(row[header.index('Causes')], 'Controller issue; No LV supply')
        wb, _ = self.build([ev])                                  # no catalogue: just empty
        self.assertIn(self.rows(wb['Summary'])[0][header.index('Symptoms')], (None, ''))


class EventsSheetTests(TestCase):
    """The detailed report lists every session on its own row, with how long it lasted."""

    def session(self, start, end, **extra):
        return event('MH20', 'P7', end, first_occurrence=start, last_occurrence=end, unified_dtc_code='VCU-BMSA-CURLIM',
                     spv='NAGPUR', depot='Khapri', vendor='Eka', pack='A', system='BMS_PACK',
                     received_at='2026-10-10T09:00:00+00:00', **extra)

    def build(self, events, filters=None, mode=export.DETAILED):
        filters = {'spv': 'NAGPUR', 'start_date': '2026-10-10', 'end_date': '2026-10-11', **(filters or {})}
        content, total = export.build_workbook(events, 'eka', filters, mode)
        return openpyxl.load_workbook(io.BytesIO(content)), total

    @staticmethod
    def table(ws):
        header = [c.value for c in ws[1]]
        return header, [dict(zip(header, [c.value for c in row])) for row in ws.iter_rows(min_row=2)]

    def test_every_session_is_a_row_with_its_duration_and_details(self):
        wb, total = self.build([
            self.session('2026-10-10T07:00:00+00:00', '2026-10-10T08:20:05+00:00'),     # 1h 20m 5s
            self.session('2026-10-10T09:00:00+00:00', '2026-10-10T09:00:00+00:00', severity='Unknown'),
        ])
        header, rows = self.table(wb['Events'])
        self.assertEqual(total, 2)
        self.assertEqual(header[:4], ['Vehicle', 'SPV', 'Depot', 'Vendor'])
        self.assertEqual(len(rows), 2)
        first = rows[0]
        self.assertEqual((first['Vehicle'], first['SPV'], first['Depot'], first['Vendor']), ('MH20', 'NAGPUR', 'Khapri', 'Eka'))
        self.assertEqual((first['Unified DTC Code'], first['Severity'], first['System'], first['Pack']),
                         ('VCU-BMSA-CURLIM', 'High', 'BMS PACK', 'A'))
        self.assertEqual(first['Duration (hh:mm:ss)'], '01:20:05')
        self.assertEqual(first['Duration (min)'], 80.1)
        self.assertEqual(rows[1]['Duration (hh:mm:ss)'], '00:00:00')
        self.assertEqual(rows[1]['Severity'], 'Unknown')

    def test_times_are_real_excel_dates_in_ist(self):
        wb, _ = self.build([self.session('2026-10-10T07:00:00+00:00', '2026-10-10T08:20:05+00:00')])
        _, rows = self.table(wb['Events'])
        self.assertEqual(rows[0]['First Occurrence (IST)'].strftime('%Y-%m-%d %H:%M:%S'), '2026-10-10 12:30:00')
        self.assertEqual(rows[0]['Last Occurrence (IST)'].strftime('%H:%M:%S'), '13:50:05')
        self.assertEqual(rows[0]['Received (IST)'].strftime('%H:%M:%S'), '14:30:00')

    def test_hours_keep_counting_past_a_day(self):
        wb, _ = self.build([self.session('2026-10-10T00:00:00+00:00', '2026-10-11T02:30:00+00:00')])
        _, rows = self.table(wb['Events'])
        self.assertEqual(rows[0]['Duration (hh:mm:ss)'], '26:30:00')

    def test_summary_and_day_wise_carry_spv_code_and_time(self):
        wb, _ = self.build([self.session('2026-10-10T07:00:00+00:00', '2026-10-10T08:00:00+00:00'),
                            self.session('2026-10-10T09:00:00+00:00', '2026-10-10T09:30:00+00:00')])
        _, summary = self.table(wb['Summary'])
        row = summary[0]
        self.assertEqual((row['SPV'], row['Depot'], row['Unified DTC Code']), ('NAGPUR', 'Khapri', 'VCU-BMSA-CURLIM'))
        self.assertEqual((row['Total Duration (hh:mm:ss)'], row['Longest Session (hh:mm:ss)']), ('01:30:00', '01:00:00'))
        _, days = self.table(wb['Day-wise'])
        self.assertEqual((days[0]['Sessions'], days[0]['Total Duration (hh:mm:ss)']), (2, '01:30:00'))

    def test_only_the_detailed_report_has_an_events_sheet(self):
        wb, _ = self.build([self.session('2026-10-10T07:00:00+00:00', '2026-10-10T08:00:00+00:00')], mode=export.SUMMARISED)
        self.assertNotIn('Events', wb.sheetnames)

    def test_an_empty_period_still_gives_an_events_sheet(self):
        wb, total = self.build([])
        self.assertEqual(total, 0)
        header, rows = self.table(wb['Events'])
        self.assertEqual(rows, [])
        self.assertIn('Unified DTC Code', header)

    def test_sessions_over_the_sheet_limit_are_counted_in_a_note_not_dropped_silently(self):
        events = [self.session(f'2026-10-10T0{n}:00:00+00:00', f'2026-10-10T0{n}:30:00+00:00') for n in range(5)]
        with mock.patch.object(export, 'EVENTS_SHEET_MAX_ROWS', 3):
            wb, total = self.build(events)
        self.assertEqual(total, 5)                            # the other sheets still count all of them
        ws = wb['Events']
        values = [row[0].value for row in ws.iter_rows(min_row=2)]
        self.assertEqual(len([v for v in values if v == 'MH20']), 3)
        self.assertIn('2 more session(s) are not listed', str(values[-1]))
        _, summary = self.table(wb['Summary'])
        self.assertEqual(summary[0]['Total Sessions'], 5)

    def test_the_temporary_file_is_removed_after_the_build(self):
        agg = export.Aggregator('eka', {'spv': 'NAGPUR'}, keep_sessions=True)
        agg.add(self.session('2026-10-10T07:00:00+00:00', '2026-10-10T08:00:00+00:00'))
        self.assertEqual(len(list(agg.iter_sessions())), 1)
        agg.close()
        self.assertEqual(list(agg.iter_sessions()), [])


class FileNameTests(TestCase):
    def name(self, mode, **filters):
        job = ReportExportJob(filters={'spv': 'NAGPUR', 'start_date': '2026-10-01', 'end_date': '2026-10-15', **filters})
        return export.file_name(job, mode)

    def test_named_after_project_kind_and_period(self):
        self.assertEqual(self.name(export.DETAILED), 'NAGPUR_DTC_Alerts_Detailed_DayWise_2026-10-01_to_2026-10-15.xlsx')
        self.assertEqual(self.name(export.SUMMARISED), 'NAGPUR_DTC_Alerts_Summary_DayWise_2026-10-01_to_2026-10-15.xlsx')

    def test_a_single_day_is_not_repeated(self):
        self.assertEqual(self.name(export.DETAILED, end_date='2026-10-01'),
                         'NAGPUR_DTC_Alerts_Detailed_DayWise_2026-10-01.xlsx')

    def test_a_vehicle_filter_is_part_of_the_name_but_the_code_filter_is_not(self):
        self.assertEqual(self.name(export.DETAILED, vehicle_number='MH12 AB/1234', dtc_code='P0A1F'),
                         'NAGPUR_DTC_Alerts_Detailed_DayWise_2026-10-01_to_2026-10-15_MH12_AB_1234.xlsx')


class FetchEventsTests(TestCase):
    def setUp(self):
        patcher = mock.patch.object(export, 'PAGE_RETRY_SECONDS', 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_follows_the_cursor_and_passes_the_filters(self):
        pages = [
            {'success': True, 'results': [{'a': 1}], 'has_next': True, 'next_cursor': 'c2', 'error': None},
            {'success': True, 'results': [{'a': 2}], 'has_next': False, 'next_cursor': None, 'error': None},
        ]
        with mock.patch.object(export, 'fetch_alerts_page', side_effect=pages) as fetch:
            events, vendor = export.fetch_events({'spv': 'ULTRATECH', 'start_date': '2026-10-01', 'end_date': '2026-10-02',
                                                  'vehicle_number': 'MH01'})
        self.assertEqual(events, [{'a': 1}, {'a': 2}])
        self.assertEqual(vendor, 'iplt')
        first, second = fetch.call_args_list
        self.assertEqual(first.kwargs['vehicle_number'], 'MH01')
        self.assertNotIn('dtc_code', first.kwargs)               # the vendor-code filter is never sent upstream
        self.assertIsNone(first.kwargs['cursor'])
        self.assertEqual(second.kwargs['cursor'], 'c2')

    def test_a_failed_page_fails_the_report_instead_of_giving_a_partial_file(self):
        bad = {'success': False, 'results': [], 'has_next': False, 'next_cursor': None, 'error': 'boom'}
        pages = [
            {'success': True, 'results': [{'a': 1}], 'has_next': True, 'next_cursor': 'c2', 'error': None},
            *([bad] * export.PAGE_ATTEMPTS),
        ]
        with mock.patch.object(export, 'fetch_alerts_page', side_effect=pages):
            with self.assertRaises(RuntimeError):
                export.fetch_events({'spv': 'ULTRATECH'})

    def test_a_period_with_too_many_pages_fails_instead_of_giving_a_partial_file(self):
        page = {'success': True, 'results': [{'a': 1}], 'has_next': True, 'next_cursor': 'more', 'error': None}
        with mock.patch.object(export, 'MAX_PAGES', 3),                 mock.patch.object(export, 'fetch_alerts_page', return_value=page) as fetch:
            with self.assertRaises(RuntimeError) as ctx:
                list(export.iter_events({'spv': 'ULTRATECH'}))
        self.assertEqual(fetch.call_count, 3)
        self.assertIn('shorter period', str(ctx.exception))

    def test_on_page_is_called_once_per_page(self):
        pages = [
            {'success': True, 'results': [{'a': 1}], 'has_next': True, 'next_cursor': 'c2', 'error': None},
            {'success': True, 'results': [{'a': 2}], 'has_next': False, 'next_cursor': None, 'error': None},
        ]
        seen = []
        with mock.patch.object(export, 'fetch_alerts_page', side_effect=pages):
            list(export.iter_events({'spv': 'ULTRATECH'}, on_page=lambda: seen.append(1)))
        self.assertEqual(len(seen), 2)

    def test_a_page_that_fails_once_is_retried(self):
        bad = {'success': False, 'results': [], 'has_next': False, 'next_cursor': None, 'error': 'blip'}
        good = {'success': True, 'results': [{'a': 1}], 'has_next': False, 'next_cursor': None, 'error': None}
        with mock.patch.object(export, 'fetch_alerts_page', side_effect=[bad, good]) as fetch:
            events, _vendor = export.fetch_events({'spv': 'ULTRATECH'})
        self.assertEqual(events, [{'a': 1}])
        self.assertEqual(fetch.call_count, 2)

    def test_events_are_yielded_page_by_page_not_collected(self):
        pages = [
            {'success': True, 'results': [{'a': 1}], 'has_next': True, 'next_cursor': 'c2', 'error': None},
            {'success': True, 'results': [{'a': 2}], 'has_next': False, 'next_cursor': None, 'error': None},
        ]
        with mock.patch.object(export, 'fetch_alerts_page', side_effect=pages) as fetch:
            stream = export.iter_events({'spv': 'ULTRATECH'})
            self.assertEqual(next(stream), {'a': 1})
            self.assertEqual(fetch.call_count, 1)          # the second page is not fetched until it is needed
            self.assertEqual(list(stream), [{'a': 2}])


@ISOLATED_CACHE
class DtcExportJobTests(TestCase):
    BASE = '/ultratech/vehicle/alerts/api/export/'

    def setUp(self):
        retry = mock.patch.object(export, 'PAGE_RETRY_SECONDS', 0)
        retry.start()
        self.addCleanup(retry.stop)
        symptoms = mock.patch.object(export, 'fetch_dtc_symptoms', return_value={})
        symptoms.start()
        self.addCleanup(symptoms.stop)
        self._media = tempfile.TemporaryDirectory()
        override = override_settings(
            MEDIA_ROOT=self._media.name,
            STORAGES={
                'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
            },
        )
        override.enable()
        self.addCleanup(override.disable)
        self.addCleanup(self._media.cleanup)

        project = Project.objects.create(name='ULTRATECH', is_active=True)
        page = Page.objects.create(code='301', name='DTC Alerts')      # not the Battery Intervention Report page
        group = Group.objects.create(name='DTC Viewers')
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project, Project.objects.create(name='NAGPUR', is_active=True))
        ga.pages.add(page, Page.objects.create(code='411', name='Battery Intervention Report'))
        self.user = self._user('dtc-owner', group)
        self.other = self._user('dtc-other', group)
        self.client = self._client(self.user)

    def _user(self, name, group):
        user = User.objects.create_user(username=name, password='x')
        user.profile.group = group
        user.profile.save()
        return user

    def _client(self, user):
        client = Client()
        client.force_login(user)
        session = client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()
        return client

    def _start(self, run=True, **data):
        def run_inline(job_id):
            if run:
                tasks.run_report_export.run(job_id)

        page = {'success': True, 'results': EVENTS, 'has_next': False, 'next_cursor': None, 'error': None}
        payload = {'start_date': '2026-10-10', 'end_date': '2026-10-11', **data}
        with mock.patch('vehicle.views.vehicle_alerts_export.enqueue_report_export', run_inline), \
                mock.patch.object(export, 'fetch_alerts_page', return_value=page):
            return self.client.post(self.BASE + 'start/', payload)

    def test_start_returns_at_once_and_the_job_builds_a_file_and_notifies(self):
        resp = self._start()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.json()['success'])

        job = ReportExportJob.objects.get()
        self.assertEqual(job.report_type, 'dtc_daywise')
        self.assertEqual(job.status, 'succeeded')
        self.assertEqual(job.row_count, 6)
        self.assertEqual(job.filters, {'spv': 'ULTRATECH', 'start_date': '2026-10-10', 'end_date': '2026-10-11'})
        self.assertEqual(job.file_name, 'ULTRATECH_DTC_Alerts_Detailed_DayWise_2026-10-10_to_2026-10-11.xlsx')

        note = Notification.objects.get(user=self.user)
        self.assertEqual(note.notification_type, 'success')
        self.assertIn('DTC alerts day-wise detailed report', note.title)
        self.assertIn('6 alert event(s)', note.message)
        self.assertEqual(note.link, f'/vehicle/alerts/api/export/download/?job={job.id}')   # the project prefix is added by the middleware

        dl = self.client.get(note.link, follow=True)     # the middleware adds the project prefix
        self.assertEqual(dl.status_code, 200)
        body = b''.join(dl.streaming_content)
        self.assertTrue(body.startswith(b'PK'))
        wb = openpyxl.load_workbook(io.BytesIO(body))
        self.assertEqual(wb.sheetnames, ['Summary', 'Day-wise', 'Daily Totals', 'Events'])

    def test_the_pages_filters_are_kept_on_the_job(self):
        self._start(vehicle_number='MH01', dtc_code='P1', severities='critical, High,nonsense', system='battery')
        job = ReportExportJob.objects.get()
        self.assertEqual(job.filters, {
            'spv': 'ULTRATECH', 'start_date': '2026-10-10', 'end_date': '2026-10-11',
            'vehicle_number': 'MH01', 'dtc_code': 'P1', 'system': 'battery', 'severities': ['Critical', 'High'],
        })

    def test_all_systems_is_no_filter(self):
        self._start(system='all')
        self.assertNotIn('system', ReportExportJob.objects.get().filters)

    def test_bad_periods_are_refused(self):
        for data, text in [
            ({'start_date': '', 'end_date': ''}, 'Choose a start and end date'),
            ({'start_date': '2026-10-12', 'end_date': '2026-10-11'}, 'on or before'),
            ({'start_date': '2025-01-01', 'end_date': '2026-10-11'}, 'at most'),
        ]:
            with self.subTest(data=data):
                resp = self._start(**data)
                self.assertEqual(resp.status_code, 400)
                self.assertIn(text, resp.json()['error'])
        self.assertFalse(ReportExportJob.objects.exists())

    def test_the_same_report_already_building_is_reused(self):
        self._start(run=False)
        second = self._start(run=False)
        self.assertTrue(second.json()['already_running'])
        self.assertEqual(ReportExportJob.objects.count(), 1)

    def test_a_failing_events_api_gives_a_failed_job_and_an_error_notification(self):
        def run_inline(job_id):
            tasks.run_report_export.run(job_id)

        with mock.patch('vehicle.views.vehicle_alerts_export.enqueue_report_export', run_inline), \
                mock.patch.object(export, 'fetch_alerts_page',
                                  return_value={'success': False, 'results': [], 'has_next': False,
                                                'next_cursor': None, 'error': 'down'}):
            self.client.post(self.BASE + 'start/', {'start_date': '2026-10-10', 'end_date': '2026-10-11'})
        job = ReportExportJob.objects.get()
        self.assertEqual(job.status, 'failed')
        self.assertEqual(job.error, tasks.JOB_FRIENDLY_ERROR)
        note = Notification.objects.get(user=self.user)
        self.assertEqual(note.notification_type, 'error')
        self.assertIn('Open DTC Alerts', note.message)
        self.assertEqual(note.link, '/vehicle/alerts/')

    def test_a_project_has_to_be_selected(self):
        request = RequestFactory().post('/', {'start_date': '2026-10-10', 'end_date': '2026-10-11'})
        request.user = self.user
        request.session = {}                                   # no selected_project
        resp = views_export.vehicle_alerts_export_start(request)
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(ReportExportJob.objects.exists())

    def test_a_user_cannot_have_more_than_the_allowed_downloads_building(self):
        for n in range(views_export.MAX_ACTIVE_JOBS):
            self._start(run=False, start_date=f'2026-10-0{n + 1}', end_date='2026-10-09')
        self.assertEqual(ReportExportJob.objects.count(), views_export.MAX_ACTIVE_JOBS)
        resp = self._start(run=False, start_date='2026-09-01', end_date='2026-09-02')
        self.assertEqual(resp.status_code, 429)
        self.assertTrue(resp.json()['limit_reached'])
        self.assertEqual(ReportExportJob.objects.count(), views_export.MAX_ACTIVE_JOBS)

    def test_the_cap_is_per_user(self):
        for n in range(views_export.MAX_ACTIVE_JOBS):
            self._start(run=False, start_date=f'2026-10-0{n + 1}', end_date='2026-10-09')
        ReportExportJob.objects.create(user=self.other, report_type='dtc_daywise', status='running')
        resp = self._start(run=False, start_date='2026-09-01', end_date='2026-09-02')
        self.assertEqual(resp.status_code, 429)             # own jobs count, the other user's do not
        self.assertEqual(ReportExportJob.objects.filter(user=self.other).count(), 1)

    def test_a_job_whose_worker_died_does_not_block_a_new_request(self):
        self._start(run=False)
        stuck = ReportExportJob.objects.get()
        ReportExportJob.objects.filter(pk=stuck.pk).update(
            status='running', updated_at=timezone.now() - timedelta(hours=2))
        resp = self._start(run=False)
        self.assertFalse(resp.json()['already_running'])
        stuck.refresh_from_db()
        self.assertEqual(stuck.status, 'failed')
        self.assertEqual(ReportExportJob.objects.filter(status='pending').count(), 1)

    def test_a_long_job_that_keeps_reporting_in_is_not_treated_as_dead(self):
        job = ReportExportJob.objects.create(
            user=self.user, report_type='dtc_daywise', filters={'spv': 'ULTRATECH'}, status='running')
        ReportExportJob.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(hours=2))
        pages = [{'success': True, 'results': EVENTS, 'has_next': False, 'next_cursor': None, 'error': None}]
        with mock.patch.object(export, 'fetch_alerts_page', side_effect=pages):
            export.build_dtc_daywise(job)                  # the heartbeat after the page refreshes the job
        self.assertEqual(ReportExportJob.expire_stale(user=self.user), 0)
        job.refresh_from_db()
        self.assertEqual(job.status, 'running')

    def test_a_recent_running_job_is_still_reused(self):
        self._start(run=False)
        ReportExportJob.objects.update(status='running')
        self.assertTrue(self._start(run=False).json()['already_running'])

    def test_the_battery_intervention_report_urls_do_not_serve_dtc_files(self):
        self._start()
        job = ReportExportJob.objects.get()
        self.assertTrue(job.ready)
        for name in ('status', 'download'):
            with self.subTest(view=name):
                resp = self.client.get(f'/ultratech/reports/battery-intervention/exports/{name}/?job={job.id}')
                self.assertEqual(resp.status_code, 404)

    def test_only_the_owner_can_check_or_download(self):
        self._start()
        job = ReportExportJob.objects.get()
        intruder = self._client(self.other)
        for name in ('status', 'download'):
            with self.subTest(view=name):
                self.assertEqual(intruder.get(self.BASE + f'{name}/?job={job.id}').status_code, 404)
        self.assertEqual(self.client.get(self.BASE + f'status/?job={job.id}').json()['job']['ready'], True)

    def test_a_battery_intervention_job_is_not_reachable_from_the_dtc_urls(self):
        other = ReportExportJob.objects.create(user=self.user, report_type='summary')
        self.assertEqual(self.client.get(self.BASE + f'status/?job={other.id}').status_code, 404)

    def test_the_battery_intervention_report_cannot_start_a_dtc_job(self):
        resp = self.client.post('/ultratech/reports/battery-intervention/exports/start/', {
            'report_type': 'dtc_daywise', 'date_from': '2026-10-01', 'date_to': '2026-10-02'})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(ReportExportJob.objects.exists())

    def test_summarised_report_has_vehicle_and_daily_totals_without_dtc_code_rows(self):
        resp = self._start(report='summarised')
        self.assertEqual(resp.status_code, 200, resp.content)
        job = ReportExportJob.objects.get()
        self.assertEqual(job.report_type, 'dtc_daywise_summary')
        self.assertEqual(job.row_count, 6)
        self.assertEqual(job.file_name, 'ULTRATECH_DTC_Alerts_Summary_DayWise_2026-10-10_to_2026-10-11.xlsx')
        self.assertIn('day-wise summarised report', Notification.objects.get(user=self.user).title)

        with default_storage.open(job.file_path, 'rb') as fh:
            wb = openpyxl.load_workbook(io.BytesIO(fh.read()))
        self.assertEqual(wb.sheetnames, ['Vehicle Summary', 'Vehicle Day-wise', 'Daily Totals'])
        rows = lambda name: [[c.value for c in row] for row in wb[name].iter_rows(min_row=2)]
        header = [c.value for c in wb['Vehicle Summary'][1]]
        self.assertFalse([h for h in header if 'dtc' in str(h).lower()])

        vehicles = {r[0]: r for r in rows('Vehicle Summary')}
        self.assertEqual(vehicles['MH01'][header.index('Total Sessions')], 5)
        self.assertEqual(vehicles['MH01'][header.index('Days With Occurrences')], 2)
        self.assertEqual(vehicles['MH01'][header.index('Distinct Alarms')], 2)
        self.assertEqual(vehicles['MH01'][header.index('High Sessions')], 4)
        self.assertEqual(vehicles['MH01'][header.index('Low Sessions')], 1)
        self.assertEqual(vehicles['MH02'][header.index('Critical Sessions')], 1)

        day_header = [c.value for c in wb['Vehicle Day-wise'][1]]
        by_day = {(r[0], r[1]): r[day_header.index('Total Sessions')] for r in rows('Vehicle Day-wise')}
        self.assertEqual(by_day, {('MH01', '10 Oct 2026'): 3, ('MH01', '11 Oct 2026'): 2, ('MH02', '11 Oct 2026'): 1})
        self.assertEqual(sum(by_day.values()), job.row_count)

        total_header = [c.value for c in wb['Daily Totals'][1]]
        self.assertEqual(total_header[:4], ['Date', 'Total Sessions', 'Vehicles Affected', 'Distinct Alarms'])
        self.assertEqual([r[:3] for r in rows('Daily Totals')], [['10 Oct 2026', 3, 1], ['11 Oct 2026', 3, 2]])

    def test_the_two_reports_for_the_same_filters_are_separate_jobs(self):
        self._start(run=False, report='detailed')
        self._start(run=False, report='summarised')
        self.assertEqual(sorted(ReportExportJob.objects.values_list('report_type', flat=True)),
                         ['dtc_daywise', 'dtc_daywise_summary'])

    def test_an_unknown_report_kind_is_refused(self):
        resp = self._start(report='everything')
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(ReportExportJob.objects.exists())

    def test_either_report_can_be_checked_and_downloaded_by_its_owner(self):
        for kind in ('detailed', 'summarised'):
            with self.subTest(kind=kind):
                self._start(report=kind)
                job = ReportExportJob.objects.filter(report_type__startswith='dtc_').latest('id')
                self.assertTrue(self.client.get(self.BASE + f'status/?job={job.id}').json()['job']['ready'])
                dl = self.client.get(self.BASE + f'download/?job={job.id}')
                self.assertIn(f'filename="{job.file_name}"', dl['Content-Disposition'])
                b''.join(dl.streaming_content)      # read it through so the stored file is released (Windows keeps it locked)

    def test_a_download_started_from_the_nagpur_page_is_a_nagpur_file_even_if_the_session_moved_on(self):
        # Another tab on ULTRATECH has switched the shared session; the Nagpur page must not follow it.
        page = self.client.get('/nagpur/vehicle/alerts/')
        self.assertContains(page, 'data-start-url="/nagpur/vehicle/alerts/api/export/start/"')
        self.assertContains(page, 'const PROJECT_PREFIX     = "/nagpur";')
        session = self.client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()

        pages = [{'success': True, 'results': EVENTS, 'has_next': False, 'next_cursor': None, 'error': None}]
        def run_inline(job_id):
            tasks.run_report_export.run(job_id)       # returns nothing, like the real enqueue without a broker

        with mock.patch('vehicle.views.vehicle_alerts_export.enqueue_report_export', run_inline), \
                mock.patch.object(export, 'fetch_alerts_page', side_effect=pages):
            resp = self.client.post('/nagpur/vehicle/alerts/api/export/start/',
                                    {'start_date': '2026-10-10', 'end_date': '2026-10-11'})
        self.assertEqual(resp.status_code, 200, resp.content)
        job = ReportExportJob.objects.get()
        self.assertEqual(job.filters['spv'], 'NAGPUR')
        self.assertEqual(job.file_name, 'NAGPUR_DTC_Alerts_Detailed_DayWise_2026-10-10_to_2026-10-11.xlsx')

    def test_the_page_shows_the_button(self):
        resp = self.client.get('/ultratech/vehicle/alerts/')
        self.assertContains(resp, 'id="dtcDownloadMenu"')
        self.assertContains(resp, '/vehicle/alerts/api/export/start/')
        self.assertContains(resp, 'Day-wise detailed DTC codes report')
        self.assertContains(resp, 'Day-wise summarised report')
        self.assertNotContains(resp, 'Current table (CSV)')
