"""Tickets the system creates on its own go through the same flow as hand-made ones."""
import io
from datetime import timedelta
from decimal import Decimal
from unittest import mock

import openpyxl
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from reports.report_exports import build_full_detail_xlsx
from vehicle.models.batteryInterventionLogs import (
    BatteryInterventionLog, InterventionStatusChange, InterventionWorkLog,
)
from vehicle.test_intervention_acknowledge import signed_in_client

User = get_user_model()


def url(name, *args):
    return '/ultratech' + reverse(f'vehicle:{name}', args=args)


def auto_ticket():
    """Built the way generate_auto_battery_interventions builds it: source auto, no user, plain save()."""
    log = BatteryInterventionLog(
        issue_reported_date=timezone.localdate(), vehicle_number='MH12AB9999', alarm_type='bms_fault',
        severity='high', source='auto', depot='ULTRATECH', status='open', issue='Sustained alarm')
    log.save()
    return log


class AutoTicketFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('field1', password='x', first_name='Asha', last_name='Rao')
        self.client = signed_in_client(self.user)
        self.log = auto_ticket()

    def details(self):
        return self.client.get(url('battery_intervention_log_details_api', self.log.pk)).json()['log']

    def test_it_starts_with_a_timeline_stop_made_by_the_system(self):
        row = InterventionStatusChange.objects.get(log=self.log)
        self.assertEqual((row.from_status, row.to_status, row.changed_by), ('', 'open', None))
        stops = self.details()['status_history']
        self.assertEqual([(s['to_value'], s['by']) for s in stops], [('open', 'System')])

    def test_the_field_team_can_acknowledge_it(self):
        resp = self.client.post(url('battery_intervention_acknowledge', self.log.pk), {'note': 'On our list'})
        self.assertEqual(resp.status_code, 200, resp.content)
        log = self.details()
        self.assertEqual(log['acknowledged_by'], 'Asha Rao')
        self.assertEqual([(s['to_value'], s['by']) for s in log['status_history']],
                         [('open', 'System'), ('acknowledged', 'Asha Rao')])
        self.assertTrue(log['status_history'][1]['since_previous'] is not None)

    def test_it_can_be_resolved_with_an_external_team_and_hours(self):
        data = {'status': 'resolved', 'solution': 'Replaced module', 'resolved_by': 'Ravi', 'downtime_hours': '2',
                'team_section': '1', 'external_team_involved': '1', 'external_team_name': 'Exide Service',
                'resolver_type': 'external_team',
                'wl_team': ['field_team', 'external_team'], 'wl_person': ['Ravi', 'Vendor Eng'], 'wl_hours': ['1', '3']}
        resp = self.client.post(url('battery_intervention_resolve', self.log.pk), data)
        self.assertEqual(resp.status_code, 200, resp.content)
        log = self.details()
        self.assertEqual((log['hours_field_team'], log['hours_external_team'], log['hours_total']), (1, 3, 4))
        self.assertEqual(log['resolver_type_display'], 'External Team')
        self.assertEqual(log['status_history'][-1]['to_value'], 'resolved')

    def test_the_wizard_step_works_on_it_too(self):
        resp = self.client.post(url('battery_intervention_intervention_update', self.log.pk), {
            'intervention-external_team_involved': 'on', 'intervention-external_team_name': 'Vendor'})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.log.refresh_from_db()
        self.assertTrue(self.log.external_team_involved)

    def test_the_automatic_close_is_a_system_stop_on_the_timeline(self):
        self.client.post(url('battery_intervention_resolve', self.log.pk), {
            'status': 'resolved', 'solution': 's', 'resolved_by': 'Ravi', 'downtime_hours': '1'})
        self.log.refresh_from_db()
        self.log.status = 'closed'
        self.log.save()                       # what close_stale_resolved_interventions does: no user
        stops = self.details()['status_history']
        self.assertEqual([(s['to_value'], s['by']) for s in stops],
                         [('open', 'System'), ('resolved', 'Asha Rao'), ('closed', 'System')])

    def test_exports_cope_with_a_ticket_that_has_no_reporter(self):
        self.client.post(url('battery_intervention_acknowledge', self.log.pk))
        ws = openpyxl.load_workbook(io.BytesIO(build_full_detail_xlsx(BatteryInterventionLog.objects.all())))['Intervention Logs']
        rows = list(ws.iter_rows(values_only=True))
        row = dict(zip(rows[0], rows[1]))
        self.assertEqual(row['Acknowledged By'], 'Asha Rao')
        self.assertFalse(row['Reported By'])

    def test_a_still_acknowledged_ticket_is_not_raised_again_by_the_generator(self):
        from vehicle.service.intervention_rules import open_logs_for
        self.client.post(url('battery_intervention_acknowledge', self.log.pk))
        from vehicle.management.commands.generate_auto_battery_interventions import OPEN_STATUSES_EXCLUDED
        self.assertNotIn('acknowledged', OPEN_STATUSES_EXCLUDED)
        existing = open_logs_for('MH12AB9999', 'bms_fault', include_closed=True)
        self.assertTrue(existing.exclude(status__in=OPEN_STATUSES_EXCLUDED).exists())


class MergedTimelineTests(TestCase):
    """Status stops and the auto-scan's occurrence notes share one oldest-first route."""

    def test_notes_sit_between_stops_and_do_not_count_as_stops(self):
        from vehicle.views.battery_intervention_logs import HISTORY_NOTES_SHOWN, _status_history, _status_timeline
        log = auto_ticket()
        base = timezone.now()
        for day in range(HISTORY_NOTES_SHOWN + 3):
            InterventionStatusChange.objects.create(
                log=log, from_status='open', to_status='open', note=f'Recorded day {day}',
                changed_at=base + timedelta(hours=day + 1))
        names = dict(BatteryInterventionLog.STATUS_CHOICES)
        timeline = _status_timeline(log, names)
        kinds = [t['kind'] for t in timeline]
        self.assertEqual(kinds[0], 'stop')                                  # created as Open
        self.assertEqual(kinds.count('note'), HISTORY_NOTES_SHOWN)
        self.assertEqual(kinds[-1], 'hidden')
        self.assertIn('3 earlier auto-recorded', timeline[-1]['note'])
        self.assertEqual(sum(1 for t in timeline if t['kind'] == 'stop' and t['since_previous']), 0)
        # the older view keeps its newest-first shape and its marker row
        rows = _status_history(log, names)
        self.assertEqual(rows[-1]['note'], '3 earlier auto-recorded occurrence(s) not shown')
        self.assertTrue(rows[-2]['to'] == 'Open' and not rows[-2]['note'])
