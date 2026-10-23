from django.test import TestCase
from django.utils import timezone

from vehicle.forms import FirstNoticeForm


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
