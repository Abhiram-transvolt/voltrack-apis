from django.test import TestCase
from django.utils import timezone

from vehicle.forms import FirstNoticeForm
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog


class FirstNoticeIssueRequiredTests(TestCase):
    def data(self, **extra):
        return {
            'first_notice-issue_reported_date': timezone.localdate().isoformat(),
            'first_notice-vehicle_number': 'MH12AB1111',
            'first_notice-alarm_type': 'bms_fault',
            'first_notice-severity': 'high',
            'first_notice-status': 'open',
            'first_notice-issue': 'Pack voltage drops under load',
            **extra,
        }

    def form(self, **extra):
        return FirstNoticeForm(self.data(**extra), prefix='first_notice', project_name='ULTRATECH',
                               model_choices=[('', 'Select')], depot_choices=[('', 'Select')])

    def test_an_issue_description_is_accepted(self):
        form = self.form()
        self.assertTrue(form.is_valid(), form.errors)

    def test_a_missing_issue_is_refused_with_a_clear_message(self):
        form = self.form(**{'first_notice-issue': ''})
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors['issue'], ['Describe the issue.'])

    def test_spaces_only_do_not_count_as_a_description(self):
        form = self.form(**{'first_notice-issue': '   \n  '})
        self.assertFalse(form.is_valid())
        self.assertIn('issue', form.errors)

    def test_the_field_is_marked_required_for_the_page(self):
        form = self.form()
        self.assertTrue(form.fields['issue'].required)
        self.assertIn('required', form['issue'].as_widget())      # the browser blocks an empty save too

    def edit_form(self, log, **extra):
        return FirstNoticeForm(self.data(**extra), instance=log, prefix='first_notice', project_name='ULTRATECH',
                               model_choices=[('', 'Select')], depot_choices=[('', 'Select')])

    def make_log(self, issue):
        return BatteryInterventionLog.objects.create(
            issue_reported_date=timezone.localdate(), vehicle_number='MH12AB1111',
            severity='high', depot='ULTRATECH', alarm_type='bms_fault', issue=issue)

    def test_editing_an_existing_ticket_without_an_issue_text_is_not_blocked(self):
        log = self.make_log(issue='')
        form = self.edit_form(log, **{'first_notice-issue': ''})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.fields['issue'].required)

    def test_a_ticket_that_has_an_issue_text_cannot_have_it_cleared(self):
        log = self.make_log(issue='Pack voltage drops under load')
        form = self.edit_form(log, **{'first_notice-issue': ''})
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors['issue'], ['Describe the issue.'])

