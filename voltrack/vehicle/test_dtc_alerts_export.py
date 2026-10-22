import io
import tempfile
from unittest import mock

import openpyxl
from django.contrib.auth.models import Group, User
from django.core.files.storage import default_storage
from django.test import Client, TestCase, override_settings

from dashboard.models import GroupAccess, Notification, Page, Project
from reports import tasks
from reports.models.report_export_job import ReportExportJob
from vehicle import dtc_alerts_export as export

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
        self.assertEqual(wb.sheetnames, ['Summary', 'Day-wise', 'Daily Totals'])
        self.assertEqual(total, 6)

    def test_summary_has_one_row_per_vehicle_and_code_with_totals(self):
        wb, _ = self.build()
        header = [c.value for c in wb['Summary'][1]]
        rows = {(r[0], r[header.index('DTC Code')]): r for r in self.rows(wb['Summary'])}
        self.assertEqual(set(rows), {('MH01', 'P1'), ('MH01', 'P2'), ('MH02', 'P1')})
        self.assertEqual(rows[('MH01', 'P1')][header.index('Total Occurrences')], 4)
        self.assertEqual(rows[('MH01', 'P1')][header.index('Days With Occurrences')], 2)
        # Critical first, then by how often it happened
        self.assertEqual([r[0] for r in self.rows(wb['Summary'])][0], 'MH02')

    def test_day_wise_counts_follow_the_ist_date(self):
        wb, _ = self.build()
        header = [c.value for c in wb['Day-wise'][1]]
        rows = [r for r in self.rows(wb['Day-wise']) if r[0] == 'MH01' and r[header.index('DTC Code')] == 'P1']
        by_day = {r[header.index('Date')]: r[header.index('Occurrences')] for r in rows}
        self.assertEqual(by_day, {'10 Oct 2026': 3, '11 Oct 2026': 1})
        first = next(r for r in rows if r[header.index('Date')] == '10 Oct 2026')
        self.assertEqual(first[header.index('First Time (IST)')], '13:30:00')
        self.assertEqual(first[header.index('Last Time (IST)')], '23:59:59')

    def test_every_day_wise_row_adds_up_to_the_summary_total(self):
        wb, total = self.build()
        header = [c.value for c in wb['Day-wise'][1]]
        self.assertEqual(sum(r[header.index('Occurrences')] for r in self.rows(wb['Day-wise'])), total)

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
        self.assertEqual(self.rows(wb['Day-wise'])[0][-4:-3], ['No time'])

    def test_projects_that_hide_the_dtc_column_do_not_get_it(self):
        wb, _ = self.build({'spv': 'MBMT'})
        self.assertNotIn('DTC Code', [c.value for c in wb['Summary'][1]])
        wb, _ = self.build({'spv': 'NAGPUR'})
        self.assertIn('Subsystem', [c.value for c in wb['Summary'][1]])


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

    def test_a_vehicle_or_code_filter_is_part_of_the_name(self):
        self.assertEqual(self.name(export.DETAILED, vehicle_number='MH12 AB/1234', dtc_code='P0A1F'),
                         'NAGPUR_DTC_Alerts_Detailed_DayWise_2026-10-01_to_2026-10-15_MH12_AB_1234_P0A1F.xlsx')


class FetchEventsTests(TestCase):
    def test_follows_the_cursor_and_passes_the_filters(self):
        pages = [
            {'success': True, 'results': [{'a': 1}], 'has_next': True, 'next_cursor': 'c2', 'error': None},
            {'success': True, 'results': [{'a': 2}], 'has_next': False, 'next_cursor': None, 'error': None},
        ]
        with mock.patch.object(export, 'fetch_alerts_page', side_effect=pages) as fetch:
            events, vendor = export.fetch_events({'spv': 'ULTRATECH', 'start_date': '2026-10-01', 'end_date': '2026-10-02',
                                                  'vehicle_number': 'MH01', 'dtc_code': 'P1'})
        self.assertEqual(events, [{'a': 1}, {'a': 2}])
        self.assertEqual(vendor, 'iplt')
        first, second = fetch.call_args_list
        self.assertEqual(first.kwargs['vehicle_number'], 'MH01')
        self.assertEqual(first.kwargs['dtc_code'], 'P1')
        self.assertIsNone(first.kwargs['cursor'])
        self.assertEqual(second.kwargs['cursor'], 'c2')

    def test_a_failed_page_fails_the_report_instead_of_giving_a_partial_file(self):
        pages = [
            {'success': True, 'results': [{'a': 1}], 'has_next': True, 'next_cursor': 'c2', 'error': None},
            {'success': False, 'results': [], 'has_next': False, 'next_cursor': None, 'error': 'boom'},
        ]
        with mock.patch.object(export, 'fetch_alerts_page', side_effect=pages):
            with self.assertRaises(RuntimeError):
                export.fetch_events({'spv': 'ULTRATECH'})


@ISOLATED_CACHE
class DtcExportJobTests(TestCase):
    BASE = '/ultratech/vehicle/alerts/api/export/'

    def setUp(self):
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
        ga.projects.add(project)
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
        self.assertEqual(wb.sheetnames, ['Summary', 'Day-wise', 'Daily Totals'])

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
        self.assertNotIn('DTC Code', header)

        vehicles = {r[0]: r for r in rows('Vehicle Summary')}
        self.assertEqual(vehicles['MH01'][header.index('Total Occurrences')], 5)
        self.assertEqual(vehicles['MH01'][header.index('Days With Occurrences')], 2)
        self.assertEqual(vehicles['MH01'][header.index('Distinct DTC Codes')], 2)
        self.assertEqual(vehicles['MH01'][header.index('High Occurrences')], 4)
        self.assertEqual(vehicles['MH01'][header.index('Low Occurrences')], 1)
        self.assertEqual(vehicles['MH02'][header.index('Critical Occurrences')], 1)

        day_header = [c.value for c in wb['Vehicle Day-wise'][1]]
        by_day = {(r[0], r[1]): r[day_header.index('Total Occurrences')] for r in rows('Vehicle Day-wise')}
        self.assertEqual(by_day, {('MH01', '10 Oct 2026'): 3, ('MH01', '11 Oct 2026'): 2, ('MH02', '11 Oct 2026'): 1})
        self.assertEqual(sum(by_day.values()), job.row_count)

        total_header = [c.value for c in wb['Daily Totals'][1]]
        self.assertEqual(total_header[:4], ['Date', 'Total Occurrences', 'Vehicles Affected', 'Distinct DTC Codes'])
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

    def test_the_page_shows_the_button(self):
        resp = self.client.get('/ultratech/vehicle/alerts/')
        self.assertContains(resp, 'id="dtcDownloadMenu"')
        self.assertContains(resp, '/vehicle/alerts/api/export/start/')
        self.assertContains(resp, 'Day-wise detailed DTC codes report')
        self.assertContains(resp, 'Day-wise summarised report')
        self.assertNotContains(resp, 'Current table (CSV)')
