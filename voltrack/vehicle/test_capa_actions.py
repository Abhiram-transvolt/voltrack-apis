from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from vehicle.forms import CAPAActionForm
from vehicle.models.capa_action import CAPAAction
from vehicle.test_intervention_acknowledge import make_log, signed_in_client

User = get_user_model()


def url(name, *args):
    return '/ultratech' + reverse(f'vehicle:{name}', args=args)


def capa_data(**extra):
    data = {
        'capa-action_type': 'corrective',
        'capa-action_description': 'Replace the faulty module',
        'capa-owner': 'Ravi',
        'capa-due_date': (timezone.localdate() + timedelta(days=7)).isoformat(),
        'capa-status': 'open',
        'capa-verification_30_day': 'pending',
        'capa-verification_60_day': 'pending',
        'capa-verification_90_day': 'pending',
    }
    data.update(extra)
    return data


class CapaFormTests(TestCase):
    def test_the_three_action_types_are_offered(self):
        values = [v for v, _ in CAPAAction.ACTION_TYPE_CHOICES]
        self.assertEqual(values, ['corrective', 'preventive', 'preventive_maintenance'])

    def test_preventive_maintenance_is_accepted_and_its_checks_stay_pending(self):
        form = CAPAActionForm(capa_data(**{'capa-action_type': 'preventive_maintenance',
                                           'capa-verification_30_day': 'effective',
                                           'capa-verification_90_day': 'ineffective'}), prefix='capa')
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['verification_30_day'], 'pending')
        self.assertEqual(form.cleaned_data['verification_60_day'], 'pending')
        self.assertEqual(form.cleaned_data['verification_90_day'], 'pending')

    def test_corrective_keeps_the_checks_it_was_given(self):
        form = CAPAActionForm(capa_data(**{'capa-verification_30_day': 'effective'}), prefix='capa')
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['verification_30_day'], 'effective')

    def test_an_unknown_type_is_refused(self):
        form = CAPAActionForm(capa_data(**{'capa-action_type': 'wishful'}), prefix='capa')
        self.assertFalse(form.is_valid())
        self.assertIn('action_type', form.errors)

    def test_type_owner_and_due_date_are_required(self):
        form = CAPAActionForm({'capa-action_description': 'x'}, prefix='capa')
        self.assertFalse(form.is_valid())
        for field in ('action_type', 'owner', 'due_date'):
            self.assertIn(field, form.errors)

    def test_only_preventive_maintenance_skips_the_checks(self):
        self.assertFalse(CAPAAction(action_type='preventive_maintenance').needs_effectiveness_checks)
        self.assertTrue(CAPAAction(action_type='corrective').needs_effectiveness_checks)
        self.assertTrue(CAPAAction(action_type='preventive').needs_effectiveness_checks)


class CapaViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('capa-user', password='x')
        self.client = signed_in_client(self.user)
        self.log = make_log()

    def save(self, log=None, **extra):
        return self.client.post(url('battery_intervention_capa_save', (log or self.log).pk), capa_data(**extra))

    def test_a_ticket_can_hold_all_three_kinds_and_each_save_adds_one(self):
        for kind in ('corrective', 'preventive', 'preventive_maintenance'):
            resp = self.save(**{'capa-action_type': kind})
            self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.log.capa_actions.count(), 3)
        self.assertEqual([c['action_type'] for c in resp.json()['capa_actions']],
                         ['corrective', 'preventive', 'preventive_maintenance'])

    def test_saving_with_an_id_edits_that_action_instead_of_adding(self):
        first = self.save().json()['capa_id']
        resp = self.client.post(url('battery_intervention_capa_save', self.log.pk),
                                {**capa_data(**{'capa-owner': 'Meera'}), 'capa_id': first})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.log.capa_actions.count(), 1)
        self.assertEqual(CAPAAction.objects.get(pk=first).owner, 'Meera')

    def test_an_action_of_another_ticket_cannot_be_edited_through_this_one(self):
        other = make_log(vehicle_number='MH12AB3333')
        theirs = self.save(log=other).json()['capa_id']
        resp = self.client.post(url('battery_intervention_capa_save', self.log.pk),
                                {**capa_data(), 'capa_id': theirs})
        self.assertEqual(resp.status_code, 404)

    def test_a_bad_save_creates_nothing(self):
        resp = self.save(**{'capa-owner': ''})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.log.capa_actions.count(), 0)

    def test_an_action_can_be_removed_but_only_through_its_own_ticket(self):
        mine = self.save().json()['capa_id']
        other = make_log(vehicle_number='MH12AB4444')
        self.assertEqual(self.client.post(url('battery_intervention_capa_delete', other.pk, mine)).status_code, 404)
        resp = self.client.post(url('battery_intervention_capa_delete', self.log.pk, mine))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['capa_actions'], [])
        self.assertEqual(CAPAAction.objects.count(), 0)

    def test_delete_needs_post(self):
        mine = self.save().json()['capa_id']
        self.assertEqual(self.client.get(url('battery_intervention_capa_delete', self.log.pk, mine)).status_code, 405)

    def test_wizard_data_lists_every_action_and_the_latest_one_opens_first(self):
        self.save(**{'capa-action_type': 'corrective'})
        newest = self.save(**{'capa-action_type': 'preventive_maintenance'}).json()['capa_id']
        data = self.client.get(url('battery_intervention_wizard_data', self.log.pk)).json()
        self.assertEqual(len(data['capa_actions']), 2)
        self.assertEqual(data['capa']['id'], newest)
        self.assertEqual(data['capa']['action_type_display'], 'Preventive Maintenance')
        self.assertFalse(data['capa']['needs_effectiveness_checks'])
