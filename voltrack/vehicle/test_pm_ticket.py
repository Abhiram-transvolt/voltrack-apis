import csv
import io
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from vehicle.forms import FirstNoticeForm
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog
from vehicle.test_intervention_acknowledge import make_log, signed_in_client

User = get_user_model()
PM = BatteryInterventionLog.TICKET_PM


def url(name, *args):
    return '/ultratech' + reverse(f'vehicle:{name}', args=args)


def notice(**extra):
    data = {
        'first_notice-issue_reported_date': timezone.localdate().isoformat(),
        'first_notice-vehicle_number': 'MH12AB5555',
        'first_notice-severity': 'low',
        'first_notice-status': 'open',
        'first_notice-issue': 'Routine coolant and fuse check',
    }
    data.update({f'first_notice-{k}': v for k, v in extra.items()})
    return data


def form(**extra):
    return FirstNoticeForm(notice(**extra), prefix='first_notice', project_name='ULTRATECH',
                           model_choices=[('', 'Select')], depot_choices=[('', 'Select')])


class PmFormTests(TestCase):
    def test_a_pm_ticket_needs_a_category(self):
        f = form(ticket_type=PM)
        self.assertFalse(f.is_valid())
        self.assertIn('pm_category', f.errors)

    def test_the_two_categories_are_accepted_and_the_alarm_is_dropped(self):
        for category in ('bcs', 'hv_lv'):
            f = form(ticket_type=PM, pm_category=category, alarm_type='bms_fault')   # alarm sent by mistake
            self.assertTrue(f.is_valid(), f.errors)
            self.assertEqual(f.cleaned_data['alarm_type'], '')
            self.assertEqual(f.cleaned_data['pm_category'], category)

    def test_an_unknown_category_is_refused(self):
        self.assertIn('pm_category', form(ticket_type=PM, pm_category='engine').errors)

    def test_a_fault_ticket_ignores_the_category(self):
        f = form(ticket_type='fault', pm_category='bcs', alarm_type='bms_fault')
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual((f.cleaned_data['pm_category'], f.cleaned_data['alarm_type']), ('', 'bms_fault'))

    def test_a_form_that_does_not_send_the_type_is_a_fault(self):
        f = form(alarm_type='bms_fault')
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.cleaned_data['ticket_type'], 'fault')

    def test_a_client_that_omits_the_type_does_not_turn_a_pm_ticket_into_a_fault(self):
        log = make_log(ticket_type=PM, pm_category='bcs', alarm_type='')
        f = FirstNoticeForm(notice(), instance=log, prefix='first_notice', project_name='ULTRATECH',
                            model_choices=[('', 'Select')], depot_choices=[('', 'Select')])
        self.assertFalse(f.is_valid())          # still PM, so the missing category is asked for
        self.assertIn('pm_category', f.errors)


class PmModelTests(TestCase):
    def test_saving_clears_the_alarm_on_pm_and_the_category_on_a_fault(self):
        pm = make_log(ticket_type=PM, pm_category='hv_lv', alarm_type='bms_fault')
        self.assertEqual((pm.alarm_type, pm.pm_category), ('', 'hv_lv'))
        fault = make_log(ticket_type='fault', pm_category='bcs', alarm_type='bms_fault')
        self.assertEqual((fault.alarm_type, fault.pm_category), ('bms_fault', ''))

    def test_alarm_display(self):
        self.assertEqual(make_log(ticket_type=PM, pm_category='bcs').alarm_display, 'Preventive Maintenance - BCS')
        self.assertEqual(make_log(ticket_type=PM, pm_category='hv_lv').alarm_display, 'Preventive Maintenance - HV / LV')
        self.assertEqual(make_log(alarm_type='bms_fault').alarm_display, 'BMS Fault')


class PmEndpointTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('pm-user', password='x')
        self.client = signed_in_client(self.user)
        patcher = mock.patch('vehicle.views.battery_intervention_logs.cns_email_service')
        patcher.start()
        self.addCleanup(patcher.stop)

    def create(self, **extra):
        return self.client.post(url('battery_intervention_first_notice_create'), notice(**extra),
                                HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def test_a_pm_ticket_is_created_without_an_alarm(self):
        resp = self.create(ticket_type=PM, pm_category='bcs')
        self.assertEqual(resp.status_code, 200, resp.content)
        log = BatteryInterventionLog.objects.get()
        self.assertEqual((log.ticket_type, log.pm_category, log.alarm_type), (PM, 'bcs', ''))

    def test_a_pm_ticket_without_a_category_is_refused(self):
        resp = self.create(ticket_type=PM)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('pm_category', resp.json()['errors'])
        self.assertEqual(BatteryInterventionLog.objects.count(), 0)

    def test_the_same_pm_category_on_the_same_day_is_a_duplicate_but_another_category_is_not(self):
        self.create(ticket_type=PM, pm_category='bcs')
        again = self.create(ticket_type=PM, pm_category='bcs')
        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.json()['existing']['alarm_type_label'], 'Preventive Maintenance - BCS')
        self.assertEqual(self.create(ticket_type=PM, pm_category='hv_lv').status_code, 200)

    def test_pm_and_a_fault_without_an_alarm_do_not_clash(self):
        self.create(ticket_type=PM, pm_category='bcs')
        self.assertEqual(self.create(ticket_type='fault').status_code, 200)

    def test_a_pm_ticket_is_not_treated_as_the_fix_of_an_earlier_fault_failing(self):
        earlier = make_log(vehicle_number='MH12AB5555', alarm_type='bms_fault', status='resolved',
                           issue_resolved_date=timezone.localdate(), effectiveness_check='pending')
        self.create(ticket_type=PM, pm_category='bcs')
        earlier.refresh_from_db()
        self.assertEqual(earlier.effectiveness_check, 'pending')

    def test_details_wizard_and_csv_show_the_pm_label(self):
        self.create(ticket_type=PM, pm_category='hv_lv')
        log = BatteryInterventionLog.objects.get()
        details = self.client.get(url('battery_intervention_log_details_api', log.pk)).json()['log']
        self.assertEqual(details['alarm_type'], 'Preventive Maintenance - HV / LV')
        wizard = self.client.get(url('battery_intervention_wizard_data', log.pk)).json()['log']
        self.assertEqual((wizard['ticket_type'], wizard['pm_category'], wizard['alarm_type']), (PM, 'hv_lv', ''))
        resp = self.client.get(url('battery_intervention_logs_download_csv'))
        rows = list(csv.reader(io.StringIO(resp.content.decode('utf-8-sig'))))
        self.assertEqual(dict(zip(rows[0], rows[1]))['Alarm Type'], 'Preventive Maintenance - HV / LV')

    def test_the_list_page_shows_it(self):
        self.create(ticket_type=PM, pm_category='bcs')
        page = self.client.get(url('battery_intervention_logs'))
        self.assertContains(page, 'Preventive Maintenance - BCS')
        self.assertContains(page, 'id="pmCategoryWrap"')
