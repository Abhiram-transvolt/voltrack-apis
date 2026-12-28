from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from vehicle.forms import _get_resolver_choices
from vehicle.models.batteryInterventionLogs import InterventionWorkLog, work_hours_totals
from vehicle.models.resolver_name import ResolverName
from vehicle.test_intervention_acknowledge import make_log, signed_in_client

User = get_user_model()


def url(name, *args):
    return '/ultratech' + reverse(f'vehicle:{name}', args=args)


class ExternalTeamTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('tech', password='x', first_name='Ti', last_name='Tech')
        self.client = signed_in_client(self.user)
        self.log = make_log()

    def set_external(self, involved, name=''):
        return self.client.post(url('battery_intervention_external_team', self.log.pk),
                                {'involved': '1' if involved else '0', 'name': name})

    def test_a_new_ticket_has_no_external_team(self):
        self.assertFalse(self.log.external_team_involved)
        self.assertEqual(self.log.external_team_name, '')
        self.assertEqual(self.log.resolver_type, '')

    def test_turning_it_on_needs_a_name(self):
        self.assertEqual(self.set_external(True, '  ').status_code, 400)
        self.log.refresh_from_db()
        self.assertFalse(self.log.external_team_involved)

    def test_turning_it_on_saves_the_name(self):
        resp = self.set_external(True, 'Exide Service')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.log.refresh_from_db()
        self.assertTrue(self.log.external_team_involved)
        self.assertEqual(self.log.external_team_name, 'Exide Service')
        self.assertTrue(resp.json()['log']['external_team_involved'])

    def test_turning_it_off_clears_the_name_and_a_stale_external_resolver(self):
        self.set_external(True, 'Exide Service')
        self.log.resolver_type = 'external_team'
        self.log.save(user=self.user)
        self.assertEqual(self.set_external(False).status_code, 200)
        self.log.refresh_from_db()
        self.assertFalse(self.log.external_team_involved)
        self.assertEqual(self.log.external_team_name, '')
        self.assertEqual(self.log.resolver_type, 'field_team')

    def test_turning_it_off_is_refused_while_external_hours_exist(self):
        self.set_external(True, 'Exide Service')
        InterventionWorkLog.objects.create(log=self.log, team='external_team', hours=2,
                                           work_date=timezone.localdate())
        self.assertEqual(self.set_external(False).status_code, 400)
        self.log.refresh_from_db()
        self.assertTrue(self.log.external_team_involved)


class WorkLogTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('tech2', password='x', first_name='Ti', last_name='Tech')
        self.client = signed_in_client(self.user)
        self.log = make_log()

    def add(self, **fields):
        data = {'team': 'field_team', 'hours': '2.5', 'work_date': timezone.localdate().isoformat(), **fields}
        return self.client.post(url('battery_intervention_work_log_add', self.log.pk), data)

    def make_external(self):
        self.log.external_team_involved = True
        self.log.external_team_name = 'Vendor'
        self.log.save(user=self.user)

    def test_field_hours_are_recorded_with_who_added_them(self):
        resp = self.add(person='Ravi', note='Replaced fuse')
        self.assertEqual(resp.status_code, 200, resp.content)
        row = InterventionWorkLog.objects.get()
        self.assertEqual((row.team, row.hours, row.person, row.created_by), ('field_team', Decimal('2.50'), 'Ravi', self.user))
        body = resp.json()['log']
        self.assertEqual(body['hours_field_team'], 2.5)
        self.assertEqual(body['hours_external_team'], 0)
        self.assertEqual(body['work_logs'][0]['added_by'], 'Ti Tech')

    def test_each_entry_is_kept_separately_and_totalled_per_team(self):
        self.make_external()
        self.add(hours='2')
        self.add(hours='1.5')
        self.add(team='external_team', hours='4', person='Vendor engineer')
        self.assertEqual(InterventionWorkLog.objects.count(), 3)
        totals = work_hours_totals(self.log)
        self.assertEqual(totals['field_team'], Decimal('3.50'))
        self.assertEqual(totals['external_team'], Decimal('4.00'))
        self.assertEqual(totals['total'], Decimal('7.50'))

    def test_external_hours_are_refused_when_no_external_team_is_involved(self):
        resp = self.add(team='external_team')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('team', resp.json()['errors'])
        self.assertEqual(InterventionWorkLog.objects.count(), 0)

    def test_bad_hours_are_refused(self):
        for bad in ('', 'abc', '0', '-1', '501', 'NaN', 'Infinity'):
            resp = self.add(hours=bad)
            self.assertEqual(resp.status_code, 400, bad)
            self.assertIn('hours', resp.json()['errors'], bad)
        self.assertEqual(InterventionWorkLog.objects.count(), 0)

    def test_dates_must_be_sensible(self):
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        before = (self.log.issue_reported_date - timedelta(days=1)).isoformat()
        for bad in (tomorrow, before, 'not-a-date'):
            resp = self.add(work_date=bad)
            self.assertEqual(resp.status_code, 400, bad)
            self.assertIn('work_date', resp.json()['errors'], bad)

    def test_a_blank_date_means_today(self):
        self.assertEqual(self.add(work_date='').status_code, 200)
        self.assertEqual(InterventionWorkLog.objects.get().work_date, timezone.localdate())

    def test_long_text_is_refused(self):
        self.assertEqual(self.add(person='x' * 151).status_code, 400)
        self.assertEqual(self.add(note='x' * 301).status_code, 400)

    def test_an_entry_can_be_removed_but_not_through_another_ticket(self):
        self.add()
        entry = InterventionWorkLog.objects.get()
        other = make_log(vehicle_number='MH12AB2222')
        wrong = self.client.post(url('battery_intervention_work_log_delete', other.pk, entry.pk))
        self.assertEqual(wrong.status_code, 404)
        self.assertEqual(InterventionWorkLog.objects.count(), 1)
        ok = self.client.post(url('battery_intervention_work_log_delete', self.log.pk, entry.pk))
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(InterventionWorkLog.objects.count(), 0)

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(url('battery_intervention_work_log_add', self.log.pk)).status_code, 405)

    def test_details_include_hours_and_the_external_team(self):
        self.make_external()
        self.add(hours='3')
        self.add(team='external_team', hours='1')
        log = self.client.get(url('battery_intervention_log_details_api', self.log.pk)).json()['log']
        self.assertTrue(log['external_team_involved'])
        self.assertEqual(log['external_team_name'], 'Vendor')
        self.assertEqual((log['hours_field_team'], log['hours_external_team'], log['hours_total']), (3, 1, 4))
        self.assertEqual(len(log['work_logs']), 2)

    def test_deleting_a_ticket_deletes_its_hours(self):
        self.add()
        self.log.delete()
        self.assertEqual(InterventionWorkLog.objects.count(), 0)


class ResolveWithTeamTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('tech3', password='x')
        self.client = signed_in_client(self.user)
        self.log = make_log()

    def resolve(self, **extra):
        data = {'status': 'resolved', 'solution': 'Replaced module', 'resolved_by': 'Ravi', 'downtime_hours': '3', **extra}
        return self.client.post(url('battery_intervention_resolve', self.log.pk), data)

    def test_without_a_team_choice_it_is_the_field_team(self):
        resp = self.resolve()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.log.refresh_from_db()
        self.assertEqual(self.log.resolver_type, 'field_team')
        self.assertEqual(resp.json()['log']['resolver_type_display'], 'Field Team')

    def test_external_team_can_be_the_resolver_when_it_is_involved(self):
        self.log.external_team_involved = True
        self.log.external_team_name = 'Vendor'
        self.log.save(user=self.user)
        self.assertEqual(self.resolve(resolver_type='external_team').status_code, 200)
        self.log.refresh_from_db()
        self.assertEqual(self.log.resolver_type, 'external_team')

    def test_external_team_is_refused_when_none_is_involved(self):
        resp = self.resolve(resolver_type='external_team')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('resolver_type', resp.json()['errors'])
        self.log.refresh_from_db()
        self.assertEqual(self.log.status, 'open')

    def test_an_unknown_team_is_refused(self):
        self.assertEqual(self.resolve(resolver_type='aliens').status_code, 400)


class ResolverNameKindTests(TestCase):
    def test_names_default_to_field_team_and_external_ones_are_labelled(self):
        ResolverName.objects.create(name='Ravi')
        ResolverName.objects.create(name='Vendor Eng', kind='external_team')
        labels = dict(_get_resolver_choices())
        self.assertEqual(labels['Ravi'], 'Ravi')
        self.assertEqual(labels['Vendor Eng'], 'Vendor Eng - External')


class ResolveDialogTeamTests(TestCase):
    """The resolve dialog sets the external team, who resolved it and any number of man-hour entries."""

    def setUp(self):
        self.user = User.objects.create_user('tech4', password='x')
        self.client = signed_in_client(self.user)
        self.log = make_log()

    def resolve(self, rows=(), **extra):
        data = {'status': 'resolved', 'solution': 'Replaced module', 'resolved_by': 'Ravi',
                'downtime_hours': '3', 'team_section': '1', **extra}
        data['wl_team'] = [r[0] for r in rows]
        data['wl_person'] = [r[1] for r in rows]
        data['wl_hours'] = [r[2] for r in rows]
        return self.client.post(url('battery_intervention_resolve', self.log.pk), data)

    def test_the_whole_team_story_is_saved_in_one_step(self):
        resp = self.resolve(
            rows=[('field_team', 'Ravi', '2'), ('field_team', 'Meera', '1.5'), ('external_team', 'Vendor Eng', '4.5')],
            external_team_involved='1', external_team_name='Exide Service', resolver_type='external_team')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.log.refresh_from_db()
        self.assertEqual((self.log.status, self.log.resolver_type), ('resolved', 'external_team'))
        self.assertTrue(self.log.external_team_involved)
        self.assertEqual(self.log.external_team_name, 'Exide Service')
        rows = list(self.log.work_logs.order_by('id').values_list('team', 'person', 'hours'))
        self.assertEqual(rows, [('field_team', 'Ravi', Decimal('2.00')), ('field_team', 'Meera', Decimal('1.50')),
                                ('external_team', 'Vendor Eng', Decimal('4.50'))])
        body = resp.json()['log']
        self.assertEqual((body['hours_field_team'], body['hours_external_team']), (3.5, 4.5))

    def test_hours_are_optional_and_empty_rows_are_ignored(self):
        self.assertEqual(self.resolve(rows=[('field_team', '', ''), ('external_team', '', '')]).status_code, 200)
        self.assertEqual(InterventionWorkLog.objects.count(), 0)
        self.log.refresh_from_db()
        self.assertFalse(self.log.external_team_involved)

    def test_a_row_needs_hours_when_a_name_is_given(self):
        resp = self.resolve(rows=[('field_team', 'Ravi', '')])
        self.assertEqual(resp.status_code, 400)
        self.assertIn('man_hours', resp.json()['errors'])
        self.assertIn('Entry 1', resp.json()['errors']['man_hours'][0])

    def test_a_ticked_external_team_needs_a_name(self):
        resp = self.resolve(external_team_involved='1', external_team_name='  ')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('external_team_name', resp.json()['errors'])
        self.log.refresh_from_db()
        self.assertEqual(self.log.status, 'open')

    def test_external_rows_without_an_external_team_are_refused(self):
        resp = self.resolve(rows=[('external_team', 'Vendor Eng', '2')])
        self.assertEqual(resp.status_code, 400)
        self.assertIn('man_hours', resp.json()['errors'])
        self.assertEqual(InterventionWorkLog.objects.count(), 0)

    def test_one_bad_row_refuses_the_whole_resolve(self):
        for bad in ('-3', '0', 'abc', '501'):
            resp = self.resolve(rows=[('field_team', 'Ravi', '2'), ('field_team', 'Meera', bad)])
            self.assertEqual(resp.status_code, 400, bad)
        self.log.refresh_from_db()
        self.assertEqual(self.log.status, 'open')
        self.assertEqual(InterventionWorkLog.objects.count(), 0)

    def test_too_many_rows_are_refused(self):
        resp = self.resolve(rows=[('field_team', 'P', '1')] * 21)
        self.assertEqual(resp.status_code, 400)

    def test_unticking_the_team_is_refused_while_external_hours_exist(self):
        self.log.external_team_involved = True
        self.log.external_team_name = 'V'
        self.log.save(user=self.user)
        InterventionWorkLog.objects.create(log=self.log, team='external_team', hours=1, work_date=timezone.localdate())
        resp = self.resolve()      # team box left unticked
        self.assertEqual(resp.status_code, 400)
        self.assertIn('external_team_involved', resp.json()['errors'])

    def test_without_the_team_section_the_tickets_own_team_is_kept(self):
        self.log.external_team_involved = True
        self.log.external_team_name = 'Vendor'
        self.log.save(user=self.user)
        data = {'status': 'resolved', 'solution': 's', 'resolved_by': 'Ravi', 'downtime_hours': '1'}
        self.assertEqual(self.client.post(url('battery_intervention_resolve', self.log.pk), data).status_code, 200)
        self.log.refresh_from_db()
        self.assertTrue(self.log.external_team_involved)
        self.assertEqual(self.log.external_team_name, 'Vendor')


class WizardInterventionStepTeamTests(TestCase):
    """The Intervention step of the wizard sets the external team too."""

    def setUp(self):
        self.user = User.objects.create_user('tech5', password='x')
        self.client = signed_in_client(self.user)
        self.log = make_log()

    def save(self, **extra):
        data = {'intervention-affected_quantity': '', **extra}
        return self.client.post(url('battery_intervention_intervention_update', self.log.pk), data)

    def test_the_external_team_is_saved_from_the_step(self):
        resp = self.save(**{'intervention-external_team_involved': 'on',
                            'intervention-external_team_name': 'Exide Service'})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.log.refresh_from_db()
        self.assertTrue(self.log.external_team_involved)
        self.assertEqual(self.log.external_team_name, 'Exide Service')

    def test_a_ticked_team_without_a_name_is_refused(self):
        resp = self.save(**{'intervention-external_team_involved': 'on'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('external_team_name', resp.json()['errors'])

    def test_an_external_resolver_needs_the_team_ticked(self):
        resp = self.save(**{'intervention-resolver_type': 'external_team'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('resolver_type', resp.json()['errors'])

    def test_unticking_clears_the_name(self):
        self.save(**{'intervention-external_team_involved': 'on', 'intervention-external_team_name': 'V'})
        self.assertEqual(self.save().status_code, 200)
        self.log.refresh_from_db()
        self.assertFalse(self.log.external_team_involved)
        self.assertEqual(self.log.external_team_name, '')

    def test_unticking_is_refused_while_external_hours_exist(self):
        self.save(**{'intervention-external_team_involved': 'on', 'intervention-external_team_name': 'V'})
        InterventionWorkLog.objects.create(log=self.log, team='external_team', hours=1, work_date=timezone.localdate())
        resp = self.save()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('external_team_involved', resp.json()['errors'])

    def test_wizard_data_returns_the_team_fields(self):
        self.save(**{'intervention-external_team_involved': 'on', 'intervention-external_team_name': 'V'})
        log = self.client.get(url('battery_intervention_wizard_data', self.log.pk)).json()['log']
        self.assertTrue(log['external_team_involved'])
        self.assertEqual(log['external_team_name'], 'V')
