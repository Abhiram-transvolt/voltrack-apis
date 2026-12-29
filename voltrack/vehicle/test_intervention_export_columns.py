import csv
import io
from types import SimpleNamespace
from unittest import mock

import openpyxl
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from email_service.services.emailservice import CNSEmailService
from reports.report_exports import build_full_detail_xlsx
from reports.summary_report import build_summary_xlsx
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog, InterventionWorkLog
from vehicle.service import intervention_export
from vehicle.test_intervention_acknowledge import make_log, signed_in_client

User = get_user_model()


def rich_ticket(user):
    """An acknowledged ticket resolved by the external team, with hours from both teams."""
    log = make_log()
    log.external_team_involved = True
    log.external_team_name = 'Exide Service'
    log.status = 'acknowledged'
    log.acknowledgement_note = 'Visit tomorrow'
    log.save(user=user)
    log.resolver_type = 'external_team'
    log.save(user=user)
    today = timezone.localdate()
    InterventionWorkLog.objects.create(log=log, team='field_team', hours='2.50', work_date=today)
    InterventionWorkLog.objects.create(log=log, team='field_team', hours='1', work_date=today)
    InterventionWorkLog.objects.create(log=log, team='external_team', hours='4', work_date=today, person='Eng')
    return BatteryInterventionLog.objects.get(pk=log.pk)


class ColumnHelperTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('ack-user', password='x', first_name='Asha', last_name='Rao')

    def test_a_plain_ticket_has_blank_columns_not_zeros(self):
        values = dict(zip(intervention_export.HEADERS, intervention_export.columns(make_log())))
        self.assertEqual(set(values.values()), {''})

    def test_a_full_ticket_fills_every_column(self):
        values = dict(zip(intervention_export.HEADERS, intervention_export.columns(rich_ticket(self.user))))
        self.assertEqual(values['Acknowledged By'], 'Asha Rao')
        self.assertRegex(values['Acknowledged At'], r'^\d{4}-\d\d-\d\d \d\d:\d\d$')
        self.assertEqual(values['Acknowledgement Note'], 'Visit tomorrow')
        self.assertIsInstance(values['Time to Acknowledge (hrs)'], float)
        self.assertEqual(values['Resolved By Team'], 'External Team')
        self.assertEqual(values['External Team'], 'Exide Service')
        self.assertEqual((values['Field Team Hours'], values['External Team Hours'], values['Total Man-hours']),
                         (3.5, 4.0, 7.5))

    def test_prefetched_tickets_do_not_query_per_ticket(self):
        rich_ticket(self.user)
        make_log(vehicle_number='MH12AB7777')
        logs = list(BatteryInterventionLog.objects.select_related('acknowledged_by').prefetch_related('work_logs'))
        with self.assertNumQueries(0):
            for log in logs:
                intervention_export.columns(log)


class ExportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('exp-user', password='x', first_name='Asha', last_name='Rao')
        self.log = rich_ticket(self.user)

    def sheet_rows(self, data, name):
        ws = openpyxl.load_workbook(io.BytesIO(data))[name]
        rows = list(ws.iter_rows(values_only=True))
        return dict(zip(rows[0], rows[1]))

    def test_full_detail_workbook_has_the_new_columns(self):
        row = self.sheet_rows(build_full_detail_xlsx(BatteryInterventionLog.objects.all()), 'Intervention Logs')
        self.assertEqual(row['Acknowledged By'], 'Asha Rao')
        self.assertEqual(row['Resolved By Team'], 'External Team')
        self.assertEqual(row['Total Man-hours'], 7.5)

    def test_summary_workbook_has_the_new_columns_and_the_status_totals_line_up(self):
        data = build_summary_xlsx(BatteryInterventionLog.objects.all())
        row = self.sheet_rows(data, 'Interventions')
        self.assertEqual(row['Acknowledged By'], 'Asha Rao')
        self.assertEqual(row['External Team Hours'], 4.0)
        ws = openpyxl.load_workbook(io.BytesIO(data))['Overall Summary']
        headers = [c.value for c in ws[5]]
        self.assertEqual(headers[:4], ['Project', 'Total', 'Open', 'Acknowledged'])
        project_row = [c.value for c in ws[6]]
        self.assertEqual(project_row[headers.index('Acknowledged')], 1)

    def test_csv_download_has_the_new_columns(self):
        client = signed_in_client(self.user)
        resp = client.get('/ultratech' + reverse('vehicle:battery_intervention_logs_download_csv'))
        self.assertEqual(resp.status_code, 200)
        rows = list(csv.reader(io.StringIO(resp.content.decode('utf-8-sig'))))
        row = dict(zip(rows[0], rows[1]))
        self.assertEqual(row['Acknowledged By'], 'Asha Rao')
        self.assertEqual(row['External Team'], 'Exide Service')
        self.assertEqual(row['Total Man-hours'], '7.5')


class ClosedEmailTests(TestCase):
    def rows(self, log):
        return CNSEmailService._intervention_team_rows_html(log)

    def test_the_email_rows_show_acknowledgement_team_and_hours(self):
        user = User.objects.create_user('mail-user', password='x', first_name='Asha', last_name='Rao')
        html = self.rows(rich_ticket(user))
        for text in ('Acknowledged', 'Asha Rao', 'Resolved By Team', 'External Team', 'Exide Service',
                     'Field team 3.5 h', 'External team 4.0 h', 'Total 7.5 h'):
            self.assertIn(text, html)

    def test_a_plain_ticket_adds_no_rows(self):
        self.assertEqual(self.rows(make_log()), '')

    def test_user_typed_text_is_escaped(self):
        user = User.objects.create_user('mail-user2', password='x')
        log = rich_ticket(user)
        log.external_team_name = '<script>alert(1)</script>'
        log.save(user=user)
        html = self.rows(BatteryInterventionLog.objects.get(pk=log.pk))
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)

    def test_a_broken_ticket_never_stops_the_email(self):
        with mock.patch('vehicle.service.intervention_export.columns', side_effect=RuntimeError('boom')):
            self.assertEqual(self.rows(make_log()), '')
