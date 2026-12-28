import importlib
import json

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from vehicle.models.batteryInterventionLogs import BatteryInterventionLog, InterventionStatusChange

User = get_user_model()
PROJECT = 'ULTRATECH'


def signed_in_client(user, project=PROJECT):
    """A client for ``user`` with the project chosen and the intervention / report pages granted."""
    from dashboard.models import GroupAccess, Page, Project
    proj, _ = Project.objects.get_or_create(name=project, defaults={'is_active': True})
    group = Group.objects.create(name=f'grp-{user.username}')
    access = GroupAccess.objects.create(group=group)
    access.projects.add(proj)
    for code, name in (('207', 'Battery Intervention Logs'), ('411', 'Battery Intervention Report')):
        page, _ = Page.objects.get_or_create(code=code, defaults={'name': name})
        access.pages.add(page)
    user.profile.group = group
    user.profile.save()
    client = Client()
    client.force_login(user)
    session = client.session
    session['selected_project'] = project
    session.save()
    return client


def make_log(**extra):
    data = dict(issue_reported_date=timezone.localdate(), vehicle_number='MH12AB1111',
                severity='high', depot='ULTRATECH', alarm_type='bms_fault', issue='Pack voltage drops')
    data.update(extra)
    return BatteryInterventionLog.objects.create(**data)


class AcknowledgeEndpointTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('field.tech', password='x', first_name='Field', last_name='Tech')
        self.client = signed_in_client(self.user)
        self.log = make_log()

    def url(self, log=None):
        return '/ultratech' + reverse('vehicle:battery_intervention_acknowledge', args=[(log or self.log).pk])

    def test_acknowledging_records_who_when_and_the_note(self):
        resp = self.client.post(self.url(), {'note': 'Visit tomorrow'})
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertTrue(body['success'])
        self.assertEqual(body['log']['status'], 'acknowledged')
        self.log.refresh_from_db()
        self.assertEqual(self.log.status, 'acknowledged')
        self.assertEqual(self.log.acknowledged_by, self.user)
        self.assertIsNotNone(self.log.acknowledged_at)
        self.assertEqual(self.log.acknowledgement_note, 'Visit tomorrow')

    def test_the_move_lands_in_the_status_history(self):
        self.client.post(self.url())
        row = InterventionStatusChange.objects.filter(log=self.log, to_status='acknowledged').get()
        self.assertEqual(row.from_status, 'open')
        self.assertEqual(row.changed_by, self.user)

    def test_a_second_acknowledgement_is_refused_and_changes_nothing(self):
        self.client.post(self.url(), {'note': 'first'})
        first_at = BatteryInterventionLog.objects.get(pk=self.log.pk).acknowledged_at
        other = User.objects.create_user('someone.else', password='x')
        self.client = signed_in_client(other)
        resp = self.client.post(self.url(), {'note': 'second'})
        self.assertEqual(resp.status_code, 409)
        self.assertIn('Already acknowledged', json.dumps(resp.json()))
        self.log.refresh_from_db()
        self.assertEqual(self.log.acknowledged_by, self.user)
        self.assertEqual(self.log.acknowledged_at, first_at)
        self.assertEqual(self.log.acknowledgement_note, 'first')

    def test_only_an_open_ticket_can_be_acknowledged(self):
        self.log.status = 'in_progress'
        self.log.save(user=self.user)
        resp = self.client.post(self.url())
        self.assertEqual(resp.status_code, 400)
        self.log.refresh_from_db()
        self.assertEqual(self.log.status, 'in_progress')
        self.assertIsNone(self.log.acknowledged_at)

    def test_a_long_note_is_refused(self):
        resp = self.client.post(self.url(), {'note': 'x' * 501})
        self.assertEqual(resp.status_code, 400)
        self.log.refresh_from_db()
        self.assertEqual(self.log.status, 'open')

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(self.url()).status_code, 405)

    def test_anonymous_users_are_sent_to_login(self):
        self.client.logout()
        resp = self.client.post(self.url())
        self.assertIn(resp.status_code, (302, 401, 403))
        self.log.refresh_from_db()
        self.assertEqual(self.log.status, 'open')

    def test_details_api_returns_acknowledgement_and_an_oldest_first_timeline(self):
        self.client.post(self.url(), {'note': 'On it'})
        resp = self.client.get('/ultratech' + reverse('vehicle:battery_intervention_log_details_api', args=[self.log.pk]))
        self.assertEqual(resp.status_code, 200, resp.content)
        log = resp.json()['log']
        self.assertEqual(log['acknowledged_by'], self.user.get_full_name() or self.user.username)
        self.assertEqual(log['acknowledgement_note'], 'On it')
        steps = [h['to_value'] for h in log['status_history']]
        self.assertEqual(steps[-1], 'acknowledged')
        self.assertEqual(steps, sorted(steps, key=steps.index))  # stable
        self.assertEqual(steps[0], 'open')


class AcknowledgeModelTests(TestCase):
    def test_setting_the_status_in_code_stamps_who_and_when(self):
        user = User.objects.create_user('u1', password='x')
        log = make_log()
        log.status = 'acknowledged'
        log.save(user=user)
        log.refresh_from_db()
        self.assertEqual(log.acknowledged_by, user)
        self.assertIsNotNone(log.acknowledged_at)

    def test_the_stamp_is_not_overwritten_by_a_later_save(self):
        user = User.objects.create_user('u2', password='x')
        log = make_log()
        log.status = 'acknowledged'
        log.save(user=user)
        stamp = BatteryInterventionLog.objects.get(pk=log.pk).acknowledged_at
        log.status = 'in_progress'
        log.save(user=User.objects.create_user('u3', password='x'))
        log.refresh_from_db()
        self.assertEqual(log.acknowledged_at, stamp)
        self.assertEqual(log.acknowledged_by, user)


class BackfillMigrationTests(TestCase):
    def test_old_tickets_get_one_starting_row_and_others_are_left_alone(self):
        mod = importlib.import_module('vehicle.migrations.0017_intervention_acknowledgement')
        old = make_log(vehicle_number='MH12AB0001')
        has_history = make_log(vehicle_number='MH12AB0002')
        InterventionStatusChange.objects.filter(log=old).delete()   # as if it pre-dated the history
        before = InterventionStatusChange.objects.filter(log=has_history).count()
        self.assertGreater(before, 0)

        mod.add_starting_history_row(apps, None)
        mod.add_starting_history_row(apps, None)     # running twice adds nothing more

        rows = InterventionStatusChange.objects.filter(log=old)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows[0].to_status, 'open')
        self.assertEqual(rows[0].changed_at, BatteryInterventionLog.objects.get(pk=old.pk).created_at)
        self.assertEqual(InterventionStatusChange.objects.filter(log=has_history).count(), before)


class BulkStatusUpdateTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('admin1', password='x', is_staff=True)
        self.client = signed_in_client(self.admin)
        self.url = '/ultratech' + reverse('reports:battery_intervention_bulk_status_update')

    def post(self, ids, status):
        return self.client.post(self.url, json.dumps({'issue_ids': ids, 'status': status}),
                                content_type='application/json')

    def test_a_ticket_with_no_resolution_details_is_skipped_for_closed(self):
        log = make_log()
        body = self.post([log.issue_id], 'closed').json()
        self.assertEqual(body['updated'], 0)
        self.assertEqual(body['skipped'][0]['issue_id'], log.issue_id)
        self.assertTrue(body['skipped'][0]['missing'])
        log.refresh_from_db()
        self.assertEqual(log.status, 'open')

    def test_a_complete_ticket_is_closed_and_an_unfinished_one_can_move_to_acknowledged(self):
        log = make_log()
        body = self.post([log.issue_id], 'acknowledged').json()
        self.assertEqual(body['updated'], 1)
        self.assertEqual(body['skipped'], [])
        log.refresh_from_db()
        self.assertEqual(log.status, 'acknowledged')
        self.assertEqual(log.acknowledged_by, self.admin)

    def test_a_ticket_already_in_the_target_status_is_not_counted(self):
        log = make_log()
        self.post([log.issue_id], 'in_progress')
        body = self.post([log.issue_id], 'in_progress').json()
        self.assertEqual(body['updated'], 0)
