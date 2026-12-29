from datetime import date, timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from dashboard.models import GroupAccess, Page, Project
from vehicle.models.batteryInterventionLogs import (
    BatteryInterventionAttachment, BatteryInterventionLog, InterventionStatusChange,
)
from vehicle.models.capa_action import CAPAAction  # noqa: F401  (registers reverse relations)
from vehicle.models.lesson_learned import LessonsLearned  # noqa: F401
from vehicle.models.resolver_name import ResolverName
from vehicle.models.risk_assesment import RiskAssessment
from vehicle.service.intervention_rules import (
    RISK_DEFAULTS_BY_ALARM, flag_failed_fixes, overdue_logs, recent_fixes, recurrence_count,
)


# The single-session middleware keys on user id in the shared cache, so a test user whose id
# matches a real logged-in user could be logged out mid-test. Use an isolated in-memory cache.
ISOLATED_CACHE = override_settings(
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
)


def make_log(**kwargs):
    defaults = dict(
        issue_reported_date=timezone.localdate(), vehicle_number='MH12AB1111',
        severity='high', depot='MBMT', alarm_type='temperature',
    )
    defaults.update(kwargs)
    return BatteryInterventionLog.objects.create(**defaults)


class ResolutionDatesTests(TestCase):
    """Moving a log to Resolved/Closed fills the resolved date and the 7 / 30 / 60-day reviews."""

    def test_new_log_defaults_to_open_with_no_review_dates(self):
        log = make_log()
        self.assertEqual(log.status, 'open')
        self.assertIsNone(log.issue_resolved_date)
        self.assertIsNone(log.effectiveness_review_date)
        self.assertIsNone(log.review_date_30)
        self.assertIsNone(log.review_date_60)

    def test_resolving_fills_dates_from_today(self):
        log = make_log()
        log.status = 'resolved'
        log.save()
        today = timezone.localdate()
        self.assertEqual(log.issue_resolved_date, today)
        self.assertEqual(log.effectiveness_review_date, today + timedelta(days=7))
        self.assertEqual(log.review_date_30, today + timedelta(days=30))
        self.assertEqual(log.review_date_60, today + timedelta(days=60))

    def test_an_existing_resolved_date_is_the_anchor(self):
        log = make_log(issue_resolved_date=date(2026, 3, 1))
        log.status = 'resolved'
        log.save()
        self.assertEqual(log.issue_resolved_date, date(2026, 3, 1))
        self.assertEqual(log.effectiveness_review_date, date(2026, 3, 8))
        self.assertEqual(log.review_date_30, date(2026, 3, 31))
        self.assertEqual(log.review_date_60, date(2026, 4, 30))

    def test_dates_the_user_already_entered_are_kept(self):
        log = make_log(effectiveness_review_date=date(2026, 5, 5), review_date_30=date(2026, 6, 6))
        log.status = 'resolved'
        log.save()
        self.assertEqual(log.effectiveness_review_date, date(2026, 5, 5))
        self.assertEqual(log.review_date_30, date(2026, 6, 6))
        self.assertEqual(log.review_date_60, timezone.localdate() + timedelta(days=60))

    def test_closing_directly_also_schedules_reviews(self):
        log = make_log()
        log.status = 'closed'
        log.save()
        self.assertEqual(log.effectiveness_review_date, timezone.localdate() + timedelta(days=7))

    def test_saving_an_already_resolved_log_does_not_move_the_dates(self):
        log = make_log()
        log.status = 'resolved'
        log.save()
        first = log.effectiveness_review_date
        log.remarks = 'edited later'
        log.save()
        self.assertEqual(log.effectiveness_review_date, first)

    def test_other_status_changes_leave_dates_blank(self):
        log = make_log()
        log.status = 'in_progress'
        log.save()
        self.assertIsNone(log.review_date_30)


@ISOLATED_CACHE
class SuggestionsApiTests(TestCase):
    """Repeat check and similar-past-issue suggestions for the intervention form."""

    URL = '/ultratech/vehicle/battery-intervention-logs/suggestions/'

    def setUp(self):
        project = Project.objects.create(name='ULTRATECH', is_active=True)
        page = Page.objects.create(code='207', name='Battery Intervention Logs')
        group = Group.objects.create(name='Intervention Editors')
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)
        self.user = User.objects.create_user(username='sugg-tester', password='x')
        self.user.profile.group = group
        self.user.profile.save()
        self.client = Client()
        self.client.force_login(self.user)
        session = self.client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()
        self.today = timezone.localdate()

    def get(self, **params):
        resp = self.client.get(self.URL, params)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def days_ago(self, n):
        return self.today - timedelta(days=n)

    # -- repeat check ----------------------------------------------------------------
    def test_history_is_the_last_three_months_and_recurrence_the_last_month(self):
        for n in (5, 40, 70, 120):  # 5 days = in the last month; 40 and 70 days = within 3 months; 120 = too old
            make_log(issue_reported_date=self.days_ago(n), status='closed')
        rep = self.get(vehicle='MH12AB1111', alarm_type='temperature')['repeat']
        self.assertEqual(rep['count_history'], 3)
        self.assertEqual(rep['count_recurrence'], 1)
        self.assertEqual(rep['recurrence_count'], 1)
        self.assertEqual((rep['history_months'], rep['recurrence_months']), (3, 1))
        self.assertEqual(rep['last']['reported_date'], self.days_ago(5).isoformat())
        self.assertNotIn(self.days_ago(120).isoformat(), [r['reported_date'] for r in rep['recent']])

    def test_a_different_alarm_is_not_a_repeat(self):
        make_log(issue_reported_date=self.days_ago(5), alarm_type='soc_jump_drop', status='closed')
        rep = self.get(vehicle='MH12AB1111', alarm_type='temperature')['repeat']
        self.assertEqual(rep['count_history'], 0)
        self.assertEqual(rep['other_alarms_recent'], 1)

    def test_alarm_names_from_the_manual_form_match_auto_generated_ones(self):
        make_log(issue_reported_date=self.days_ago(4), alarm_type='temperature', status='closed')
        rep = self.get(vehicle='MH12AB1111', alarm_type='temperature_overheating')['repeat']
        self.assertEqual(rep['count_history'], 1)
        self.assertTrue(rep['recent'][0]['same_alarm'])
        make_log(issue_reported_date=self.days_ago(6), alarm_type='voltage_imbalance', status='closed')
        rep = self.get(vehicle='MH12AB1111', alarm_type='cell_imbalance')['repeat']
        self.assertEqual(rep['count_history'], 1)

    def test_vehicle_match_ignores_case_and_spaces(self):
        make_log(vehicle_number='MH 18 BZ 3032', issue_reported_date=self.days_ago(3), status='closed')
        rep = self.get(vehicle='mh18bz3032', alarm_type='temperature')['repeat']
        self.assertEqual(rep['count_history'], 1)

    def test_open_issues_are_listed_and_resolved_ones_are_not(self):
        open_log = make_log(issue_reported_date=self.days_ago(2), status='open')
        make_log(issue_reported_date=self.days_ago(9), status='resolved')
        make_log(issue_reported_date=self.days_ago(10), status='closed')
        rep = self.get(vehicle='MH12AB1111', alarm_type='temperature')['repeat']
        self.assertEqual([i['issue_id'] for i in rep['open_issues']], [open_log.issue_id])

    def test_open_issues_older_than_three_months_are_not_shown(self):
        make_log(issue_reported_date=self.days_ago(130), status='open')
        rep = self.get(vehicle='MH12AB1111', alarm_type='temperature')['repeat']
        self.assertEqual(rep['open_issues'], [])

    def test_the_log_being_edited_is_excluded(self):
        current = make_log(issue_reported_date=self.days_ago(1))
        rep = self.get(vehicle='MH12AB1111', alarm_type='temperature', exclude=current.pk)['repeat']
        self.assertEqual(rep['count_history'], 0)
        self.assertEqual(rep['open_issues'], [])

    def test_other_vehicles_do_not_count(self):
        make_log(vehicle_number='MH99ZZ0000', issue_reported_date=self.days_ago(1))
        rep = self.get(vehicle='MH12AB1111', alarm_type='temperature')['repeat']
        self.assertEqual(rep['count_history'], 0)

    def test_blank_vehicle_returns_nothing(self):
        data = self.get(vehicle='', alarm_type='temperature')
        self.assertIsNone(data['repeat'])
        self.assertEqual(data['similar'], [])

    # -- similar past issues -----------------------------------------------------------
    def test_similar_only_lists_resolved_logs_with_a_write_up(self):
        good = make_log(depot='ULTRATECH', vehicle_number='MH00AA0001', status='closed', cause='Coolant low', solution='Topped up')
        make_log(depot='ULTRATECH', vehicle_number='MH00AA0002', status='open', cause='still open', solution='x')
        make_log(depot='ULTRATECH', vehicle_number='MH00AA0003', status='closed')  # resolved but nothing written up
        make_log(depot='ULTRATECH', vehicle_number='MH00AA0004', status='closed', alarm_type='soc_jump_drop', cause='other alarm')
        similar = self.get(vehicle='MH12AB1111', alarm_type='temperature')['similar']
        self.assertEqual([s['issue_id'] for s in similar], [good.issue_id])
        self.assertEqual(similar[0]['solution'], 'Topped up')

    def test_similar_ranks_same_vehicle_first_and_drops_duplicate_text(self):
        make_log(depot='ULTRATECH', vehicle_number='MH00AA0001', status='closed', cause='Fan fault', solution='Replaced fan',
                 issue_reported_date=self.days_ago(1))
        make_log(depot='ULTRATECH', vehicle_number='MH00AA0002', status='closed', cause='Fan fault', solution='Replaced fan',
                 issue_reported_date=self.days_ago(2))
        mine = make_log(depot='ULTRATECH', vehicle_number='MH 12 AB 1111', status='closed', cause='Low coolant', solution='Bleeding',
                        issue_reported_date=self.days_ago(60))
        similar = self.get(vehicle='MH12AB1111', alarm_type='temperature')['similar']
        self.assertEqual(similar[0]['issue_id'], mine.issue_id)
        self.assertTrue(similar[0]['same_vehicle'])
        self.assertEqual(len(similar), 2)  # the two identical "Fan fault" write-ups collapse into one

    def test_similar_issues_come_only_from_the_current_project(self):
        mine = make_log(depot='ULTRATECH', vehicle_number='MH00AA0001', status='closed',
                        cause='Fan fault', solution='Replaced fan')
        make_log(depot='NAGPUR', vehicle_number='MH00BB0002', status='closed',
                 cause='Low coolant', solution='Topped up')
        # even the very same vehicle's history in another project is not suggested
        make_log(depot='NAGPUR', vehicle_number='MH12AB1111', status='closed',
                 cause='Relay stuck', solution='Replaced relay')
        similar = self.get(vehicle='MH12AB1111', alarm_type='temperature')['similar']
        self.assertEqual([s['issue_id'] for s in similar], [mine.issue_id])
        self.assertTrue(all(s['project'] == 'ULTRATECH' for s in similar))

    def test_no_alarm_means_no_similar_issues(self):
        make_log(depot='ULTRATECH', status='closed', cause='x', solution='y', vehicle_number='MH00AA0001')
        self.assertEqual(self.get(vehicle='MH12AB1111', alarm_type='')['similar'], [])


@ISOLATED_CACHE
class FirstNoticeAutoDatesTests(TestCase):
    """The first-notice save returns the dates it filled so the open wizard can show them."""

    def setUp(self):
        project = Project.objects.create(name='ULTRATECH', is_active=True)
        page = Page.objects.create(code='207', name='Battery Intervention Logs')
        group = Group.objects.create(name='Intervention Editors 2')
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)
        self.user = User.objects.create_user(username='first-notice-tester', password='x')
        self.user.profile.group = group
        self.user.profile.save()
        self.client = Client()
        self.client.force_login(self.user)
        session = self.client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()

    def post(self, url, status):
        return self.client.post(url, {
            'first_notice-issue_reported_date': timezone.localdate().isoformat(),
            'first_notice-vehicle_number': 'MH12AB1111',
            'first_notice-alarm_type': 'bms_fault',
            'first_notice-severity': 'high',
            'first_notice-status': status,
            'first_notice-issue': 'Test issue',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def test_new_log_saved_as_open_has_no_dates(self):
        resp = self.post('/ultratech/vehicle/battery-intervention-logs/first-notice/', 'open')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['auto_dates']['effectiveness_review_date'], '')

    def test_resolving_an_existing_log_returns_the_filled_dates(self):
        log = make_log(depot='ULTRATECH', solution='Topped up coolant', resolved_by='Pratik', downtime_hours=2)
        resp = self.post(f'/ultratech/vehicle/battery-intervention-logs/{log.pk}/first-notice/', 'resolved')
        self.assertEqual(resp.status_code, 200, resp.content)
        dates = resp.json()['auto_dates']
        today = timezone.localdate()
        self.assertEqual(dates['issue_resolved_date'], today.isoformat())
        self.assertEqual(dates['effectiveness_review_date'], (today + timedelta(days=7)).isoformat())
        self.assertEqual(dates['review_date_30'], (today + timedelta(days=30)).isoformat())
        self.assertEqual(dates['review_date_60'], (today + timedelta(days=60)).isoformat())



class SeverityAndTargetDateTests(TestCase):
    """Severity defaults per alarm, and the target closure date by severity."""

    def test_default_severity_per_alarm_matches_the_agreed_table(self):
        self.assertEqual(BatteryInterventionLog.ALARM_DEFAULT_SEVERITY, {
            'thermal_runaway': 'critical', 'bms_fault': 'high', 'cell_imbalance': 'medium',
            'overcharge': 'high', 'over_discharge': 'high', 'capacity_degradation': 'medium',
            'leakage': 'critical', 'physical_damage': 'high', 'temperature_overheating': 'high',
            'insulation_failure': 'critical', 'voltage_imbalance': 'high', 'soc_imbalance': 'high',
            'soc_jump_drop': 'high', 'other': 'medium',
        })

    def test_every_alarm_on_the_form_has_a_default_severity(self):
        from vehicle.forms import FirstNoticeForm
        offered = {value for value, _ in FirstNoticeForm.ALARM_TYPE_OPTIONS}
        self.assertEqual(offered, set(BatteryInterventionLog.ALARM_DEFAULT_SEVERITY))

    def test_closure_days_by_severity(self):
        self.assertEqual(BatteryInterventionLog.TARGET_CLOSURE_DAYS,
                         {'critical': 2, 'high': 3, 'medium': 7, 'low': 10})

    def test_target_date_is_set_from_severity_on_creation(self):
        reported = date(2026, 3, 1)
        for severity, days in (('critical', 2), ('high', 3), ('medium', 7), ('low', 10)):
            log = make_log(issue_reported_date=reported, severity=severity)
            self.assertEqual(log.target_closure_date, reported + timedelta(days=days), severity)

    def test_a_chosen_target_date_is_kept(self):
        log = make_log(issue_reported_date=date(2026, 3, 1), target_closure_date=date(2026, 3, 30))
        self.assertEqual(log.target_closure_date, date(2026, 3, 30))
        log.severity = 'critical'
        log.save()
        self.assertEqual(log.target_closure_date, date(2026, 3, 30))

    def test_an_auto_target_follows_a_severity_change(self):
        log = make_log(issue_reported_date=date(2026, 3, 1), severity='high')
        self.assertEqual(log.target_closure_date, date(2026, 3, 4))
        log.severity = 'critical'
        log.save()
        self.assertEqual(log.target_closure_date, date(2026, 3, 3))

    def test_an_auto_target_follows_a_reported_date_change(self):
        log = make_log(issue_reported_date=date(2026, 3, 1), severity='medium')
        log.issue_reported_date = date(2026, 3, 10)
        log.save()
        self.assertEqual(log.target_closure_date, date(2026, 3, 17))


class RecurrenceCountTests(TestCase):
    """Recurrence = earlier occurrences of the same alarm on the vehicle in the last month."""

    def setUp(self):
        self.today = timezone.localdate()

    def test_counts_only_the_last_month_and_only_before_the_reported_date(self):
        make_log(issue_reported_date=self.today - timedelta(days=10))
        make_log(issue_reported_date=self.today - timedelta(days=25))
        make_log(issue_reported_date=self.today - timedelta(days=45))      # older than a month
        make_log(issue_reported_date=self.today + timedelta(days=3))       # after the reported date
        self.assertEqual(recurrence_count('MH12AB1111', 'temperature', self.today), 2)

    def test_same_problem_under_a_different_alarm_name_counts(self):
        make_log(issue_reported_date=self.today - timedelta(days=5), alarm_type='temperature')
        self.assertEqual(recurrence_count('MH12AB1111', 'thermal_runaway', self.today), 1)

    def test_a_different_vehicle_or_alarm_does_not_count(self):
        make_log(vehicle_number='MH99ZZ0000', issue_reported_date=self.today - timedelta(days=5))
        make_log(alarm_type='bms_fault', issue_reported_date=self.today - timedelta(days=5))
        self.assertEqual(recurrence_count('MH12AB1111', 'temperature', self.today), 0)

    def test_the_log_itself_is_excluded(self):
        me = make_log(issue_reported_date=self.today)
        self.assertEqual(recurrence_count('MH12AB1111', 'temperature', self.today, exclude_pk=me.pk), 0)


@ISOLATED_CACHE
class LessonsRecurrenceDefaultTests(TestCase):
    """Saving Lessons Learned for the first time fills the recurrence count when it was left at 0."""

    def setUp(self):
        project = Project.objects.create(name='ULTRATECH', is_active=True)
        page = Page.objects.create(code='207', name='Battery Intervention Logs')
        group = Group.objects.create(name='Lessons Editors')
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)
        self.user = User.objects.create_user(username='lessons-tester', password='x')
        self.user.profile.group = group
        self.user.profile.save()
        self.client = Client()
        self.client.force_login(self.user)
        session = self.client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()
        self.today = timezone.localdate()

    def save_lessons(self, log, count='0'):
        return self.client.post(f'/ultratech/vehicle/battery-intervention-logs/{log.pk}/lessons/', {
            'lessons-summary': 'Summary', 'lessons-recurrence_count': count,
        })

    def test_new_record_gets_the_last_month_count(self):
        make_log(issue_reported_date=self.today - timedelta(days=6), status='closed')
        make_log(issue_reported_date=self.today - timedelta(days=12), status='closed')
        log = make_log(issue_reported_date=self.today)
        self.assertEqual(self.save_lessons(log).status_code, 200)
        self.assertEqual(LessonsLearned.objects.get(intervention=log).recurrence_count, 2)

    def test_a_count_the_user_entered_is_kept(self):
        make_log(issue_reported_date=self.today - timedelta(days=6), status='closed')
        log = make_log(issue_reported_date=self.today)
        self.save_lessons(log, count='7')
        self.assertEqual(LessonsLearned.objects.get(intervention=log).recurrence_count, 7)


class OverdueDigestTests(TestCase):
    """Morning digest: unresolved interventions past their target closure date."""

    def setUp(self):
        from email_service.models import EmailRecipientRule, EmailUseCase
        from email_service.constants import EMAIL_USE_CASES, USE_CASE_BATTERY_INTERVENTION_OVERDUE_DIGEST

        for code, name, module, description, order in EMAIL_USE_CASES:
            EmailUseCase.objects.get_or_create(
                code=code, defaults={'name': name, 'module': module, 'description': description,
                                     'sort_order': order, 'is_project_scoped': True})
        self.today = date(2026, 10, 14)
        self.mbmt = Project.objects.create(name='MBMT', is_active=True)
        self.umt = Project.objects.create(name='UMT', is_active=True)
        uc = EmailUseCase.objects.get(code=USE_CASE_BATTERY_INTERVENTION_OVERDUE_DIGEST)
        EmailRecipientRule.objects.create(project=self.mbmt, use_case=uc, to_list=['mbmt@x.com'], cc_list=['boss@x.com'])
        EmailRecipientRule.objects.create(project=self.umt, use_case=uc, to_list=['umt@x.com'])

    def overdue(self, **kw):
        kw.setdefault('status', 'open')
        kw.setdefault('target_closure_date', self.today - timedelta(days=3))
        kw.setdefault('issue_reported_date', self.today - timedelta(days=8))
        return make_log(**kw)

    def test_only_unresolved_logs_past_their_target_date_are_overdue(self):
        late = self.overdue()
        in_progress = self.overdue(status='in_progress')
        self.overdue(status='resolved')
        self.overdue(status='closed')
        self.overdue(target_closure_date=self.today)                          # due today is not overdue yet
        self.overdue(target_closure_date=self.today + timedelta(days=2))
        self.assertEqual({l.pk for l in overdue_logs(self.today)}, {late.pk, in_progress.pk})

    def send(self, logs):
        from email_service.services.emailservice import CNSEmailService
        service = CNSEmailService.__new__(CNSEmailService)
        service.access_key = 'k'
        with mock.patch.object(CNSEmailService, '_make_request', return_value={'success': True}) as m:
            result = service.send_battery_intervention_overdue_digest(logs, today=self.today)
        return result, m

    def test_one_cumulative_email_per_project_to_that_projects_recipients(self):
        a = self.overdue(depot='MBMT', project_depot='Pune', vehicle_number='MH01AA0001',
                         target_closure_date=self.today - timedelta(days=9), severity='critical')
        b = self.overdue(depot='MBMT', project_depot='Pune', vehicle_number='MH01AA0002')
        c = self.overdue(depot='UMT', project_depot='Thane', vehicle_number='MH02BB0003')
        result, m = self.send([a, b, c])
        self.assertTrue(result['success'])
        self.assertEqual(m.call_count, 2)
        payloads = {tuple(call.args[0]['recipients']): call.args[0] for call in m.call_args_list}
        mbmt = payloads[('mbmt@x.com',)]
        self.assertEqual(mbmt['cc_list'], ['boss@x.com'])
        self.assertIn('MH01AA0001', mbmt['content'])
        self.assertIn('MH01AA0002', mbmt['content'])
        self.assertNotIn('MH02BB0003', mbmt['content'])                 # another project's issue
        self.assertIn('2 issue(s)', mbmt['subject'])
        # most overdue first
        self.assertLess(mbmt['content'].index('MH01AA0001'), mbmt['content'].index('MH01AA0002'))
        self.assertIn('>9<', mbmt['content'])                            # days overdue column
        self.assertIn('MH02BB0003', payloads[('umt@x.com',)]['content'])

    def test_a_project_without_recipients_is_reported_not_silently_dropped(self):
        log = self.overdue(depot='NOCONFIG')
        result, m = self.send([log])
        self.assertFalse(result['success'])
        self.assertEqual(m.call_count, 0)

    def test_html_in_log_fields_is_escaped(self):
        log = self.overdue(depot='MBMT', owner='<script>alert(1)</script>')
        _, m = self.send([log])
        content = m.call_args.args[0]['content']
        self.assertNotIn('<script>', content)
        self.assertIn('&lt;script&gt;', content)

    def test_nothing_overdue_sends_nothing(self):
        result, m = self.send([])
        self.assertTrue(result['success'])
        self.assertEqual(m.call_count, 0)

    def test_command_dry_run_lists_groups_without_sending(self):
        self.overdue(depot='MBMT', project_depot='Pune')
        out = StringIO()
        with mock.patch('email_service.services.emailservice.CNSEmailService._make_request') as m:
            call_command('send_battery_intervention_overdue_digest', '--dry-run', stdout=out)
        self.assertEqual(m.call_count, 0)
        self.assertIn('MBMT / Pune', out.getvalue())

    def test_the_morning_job_is_scheduled_at_eight(self):
        from dashboard import scheduler
        jobs = {}

        class FakeScheduler:
            def add_job(self, func, trigger, **kwargs):
                jobs[kwargs.get('id')] = (trigger, kwargs)

            def start(self):
                pass

        with mock.patch.object(scheduler, 'BackgroundScheduler', FakeScheduler):
            scheduler.start()
        trigger, kwargs = jobs['battery_intervention_overdue_digest']
        self.assertEqual((trigger, kwargs['hour'], kwargs['minute']), ('cron', 8, 0))
        self.assertEqual(kwargs['timezone'], 'Asia/Kolkata')



class StatusHistoryAdminTests(TestCase):
    """The status history has its own read-only admin page."""

    def setUp(self):
        self.admin = User.objects.create_superuser('history-root', 'root@example.com', 'pw')
        self.client.force_login(self.admin)

    def test_the_history_is_listed_with_issue_vehicle_and_who_changed_it(self):
        log = make_log(vehicle_number='MH77HIST01')
        log.status = 'in_progress'
        log.save(user=self.admin)
        resp = self.client.get('/admin/vehicle/interventionstatuschange/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn(log.issue_id, html)
        self.assertIn('MH77HIST01', html)
        self.assertIn('history-root', html)
        self.assertIn('in_progress', html)

    def test_it_can_be_searched_and_filtered(self):
        a = make_log(vehicle_number='MH77HIST02')
        b = make_log(vehicle_number='MH77HIST03')
        resp = self.client.get('/admin/vehicle/interventionstatuschange/', {'q': a.issue_id})
        html = resp.content.decode()
        self.assertIn('MH77HIST02', html)
        self.assertNotIn('MH77HIST03', html)
        self.assertEqual(self.client.get('/admin/vehicle/interventionstatuschange/', {'to_status__exact': 'open'}).status_code, 200)

    def test_it_is_read_only(self):
        log = make_log()
        change = log.status_history.first()
        self.assertEqual(self.client.get('/admin/vehicle/interventionstatuschange/add/').status_code, 403)
        self.assertEqual(self.client.post(f'/admin/vehicle/interventionstatuschange/{change.pk}/delete/').status_code, 403)
        self.assertEqual(self.client.post(f'/admin/vehicle/interventionstatuschange/{change.pk}/change/', {'to_status': 'closed'}).status_code, 403)
        change.refresh_from_db()
        self.assertEqual(change.to_status, 'open')

    def test_the_ticket_page_still_shows_it_inline(self):
        log = make_log()
        resp = self.client.get(f'/admin/vehicle/batteryinterventionlog/{log.pk}/change/')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Status history', resp.content.decode())


class ResolutionRulesModelTests(TestCase):
    def test_missing_resolution_details_lists_what_is_blank(self):
        log = make_log()
        self.assertEqual(log.missing_resolution_details(), ['Solution', 'Resolved By', 'Downtime (hrs)'])
        log.solution, log.resolved_by, log.downtime_hours = 'Fixed', 'Pratik', 0
        self.assertEqual(log.missing_resolution_details(), [])        # 0 hours of downtime is a valid answer

    def test_overdue_flags_and_days(self):
        today = timezone.localdate()
        late = make_log(target_closure_date=today - timedelta(days=4))
        self.assertTrue(late.is_overdue)
        self.assertEqual(late.days_overdue, 4)
        late.status = 'resolved'
        self.assertFalse(late.is_overdue)
        self.assertEqual(late.days_overdue, 0)
        self.assertFalse(make_log(target_closure_date=today).is_overdue)

    def test_status_history_records_creation_and_every_change(self):
        user = User.objects.create_user(username='history-user', password='x')
        log = make_log()
        log.status = 'in_progress'
        log.save(user=user)
        log.status = 'in_progress'
        log.save(user=user)                                        # unchanged status adds nothing
        rows = list(log.status_history.order_by('id').values_list('from_status', 'to_status', 'changed_by'))
        self.assertEqual(rows, [('', 'open', None), ('open', 'in_progress', user.pk)])


@ISOLATED_CACHE
class WizardViewTests(TestCase):
    """Status rules, the resolve endpoint, overdue ordering and the details popup."""

    BASE = '/ultratech/vehicle/battery-intervention-logs/'

    def setUp(self):
        project = Project.objects.create(name='ULTRATECH', is_active=True)
        page = Page.objects.create(code='207', name='Battery Intervention Logs')
        group = Group.objects.create(name='Wizard Editors')
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)
        self.user = User.objects.create_user(username='wizard-tester', password='x', first_name='Wiz', last_name='Ard')
        self.user.profile.group = group
        self.user.profile.save()
        self.client = Client()
        self.client.force_login(self.user)
        session = self.client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()
        self.today = timezone.localdate()

    def log(self, **kw):
        kw.setdefault('depot', 'ULTRATECH')
        return make_log(**kw)

    def first_notice(self, log=None, status='open', **extra):
        data = {
            'first_notice-issue_reported_date': self.today.isoformat(),
            'first_notice-vehicle_number': 'MH12AB1111',
            'first_notice-alarm_type': 'bms_fault',
            'first_notice-severity': 'high',
            'first_notice-status': status,
            'first_notice-issue': 'Test issue',
            **extra,
        }
        url = f'{self.BASE}{log.pk}/first-notice/' if log else f'{self.BASE}first-notice/'
        return self.client.post(url, data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    # -- status rules --------------------------------------------------------------------
    def test_a_new_issue_cannot_start_resolved(self):
        for status in ('resolved', 'closed'):
            resp = self.first_notice(status=status)
            self.assertEqual(resp.status_code, 400)
            self.assertIn('status', resp.json()['errors'])
        self.assertEqual(BatteryInterventionLog.objects.count(), 0)

    def test_resolving_needs_the_details_first(self):
        log = self.log()
        resp = self.first_notice(log, 'resolved')
        self.assertEqual(resp.status_code, 400)
        message = ' '.join(resp.json()['errors']['status'])
        for label in ('Solution', 'Resolved By', 'Downtime'):
            self.assertIn(label, message)
        log.refresh_from_db()
        self.assertEqual(log.status, 'open')

    def test_resolving_works_once_the_details_are_on_record(self):
        log = self.log(solution='Fixed', resolved_by='Pratik', downtime_hours=1.5)
        self.assertEqual(self.first_notice(log, 'resolved').status_code, 200)
        log.refresh_from_db()
        self.assertEqual(log.status, 'resolved')

    def test_a_resolved_issue_can_be_closed_and_reopened_freely(self):
        log = self.log(solution='Fixed', resolved_by='Pratik', downtime_hours=1)
        log.status = 'resolved'
        log.save()
        self.assertEqual(self.first_notice(log, 'closed').status_code, 200)
        self.assertEqual(self.first_notice(log, 'in_progress').status_code, 200)

    def test_other_status_changes_are_unrestricted(self):
        log = self.log()
        for status in ('in_progress', 'under_review', 'open'):
            self.assertEqual(self.first_notice(log, status).status_code, 200, status)

    def test_a_resolved_issue_keeps_its_solution_resolver_and_downtime(self):
        log = self.log(solution='Fixed', resolved_by='Pratik', downtime_hours=1)
        log.status = 'resolved'
        log.save()
        resp = self.client.post(f'{self.BASE}{log.pk}/rca/', {'rca-solution': '', 'rca-cause': 'x'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('solution', resp.json()['errors'])
        resp = self.client.post(f'{self.BASE}{log.pk}/intervention/', {'intervention-effectiveness_check': 'pending'})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(set(resp.json()['errors']) & {'resolved_by', 'downtime_hours'}, {'resolved_by', 'downtime_hours'})

    # -- the resolve endpoint --------------------------------------------------------------
    def resolve(self, log, **fields):
        data = {'status': 'resolved', 'resolved_by': 'Pratik', 'downtime_hours': '2.5', 'solution': 'Replaced fan'}
        data.update(fields)
        return self.client.post(f'{self.BASE}{log.pk}/resolve/', data)

    def test_resolve_records_the_details_and_schedules_the_reviews(self):
        log = self.log()
        resp = self.resolve(log)
        self.assertEqual(resp.status_code, 200, resp.content)
        log.refresh_from_db()
        self.assertEqual((log.status, log.resolved_by, log.downtime_hours, log.solution),
                         ('resolved', 'Pratik', 2.5, 'Replaced fan'))
        self.assertEqual(log.issue_resolved_date, self.today)
        self.assertEqual(log.effectiveness_review_date, self.today + timedelta(days=7))
        self.assertEqual(log.review_date_30, self.today + timedelta(days=30))
        change = log.status_history.first()
        self.assertEqual((change.from_status, change.to_status, change.changed_by), ('open', 'resolved', self.user))
        self.assertEqual(resp.json()['auto_dates']['review_date_60'], (self.today + timedelta(days=60)).isoformat())

    def test_resolve_can_close_and_honours_a_chosen_date(self):
        log = self.log(issue_reported_date=self.today - timedelta(days=5))
        chosen = (self.today - timedelta(days=2)).isoformat()
        resp = self.resolve(log, status='closed', issue_resolved_date=chosen)
        self.assertEqual(resp.status_code, 200, resp.content)
        log.refresh_from_db()
        self.assertEqual((log.status, log.issue_resolved_date.isoformat()), ('closed', chosen))

    def test_resolve_requires_every_detail(self):
        log = self.log()
        for field in ('solution', 'resolved_by', 'downtime_hours'):
            resp = self.resolve(log, **{field: ''})
            self.assertEqual(resp.status_code, 400, field)
            self.assertIn(field, resp.json()['errors'])
        log.refresh_from_db()
        self.assertEqual(log.status, 'open')

    def test_resolve_rejects_bad_values(self):
        log = self.log(issue_reported_date=self.today - timedelta(days=3))
        self.assertIn('downtime_hours', self.resolve(log, downtime_hours='-1').json()['errors'])
        self.assertIn('downtime_hours', self.resolve(log, downtime_hours='lots').json()['errors'])
        self.assertIn('issue_resolved_date', self.resolve(log, issue_resolved_date='nope').json()['errors'])
        before = (self.today - timedelta(days=9)).isoformat()
        self.assertIn('issue_resolved_date', self.resolve(log, issue_resolved_date=before).json()['errors'])
        self.assertIn('status', self.resolve(log, status='open').json()['errors'])

    def test_zero_downtime_is_accepted(self):
        log = self.log()
        self.assertEqual(self.resolve(log, downtime_hours='0').status_code, 200)

    # -- overdue ordering + filter + badge ----------------------------------------------------
    def page(self, query=''):
        resp = self.client.get(f'{self.BASE}{query}')
        self.assertEqual(resp.status_code, 200)
        return resp

    def test_overdue_issues_come_first_most_overdue_at_the_top(self):
        newest = self.log(vehicle_number='MH00NEW001', issue_reported_date=self.today)
        a_bit_late = self.log(vehicle_number='MH00LATE02', issue_reported_date=self.today - timedelta(days=20),
                              target_closure_date=self.today - timedelta(days=2))
        very_late = self.log(vehicle_number='MH00LATE01', issue_reported_date=self.today - timedelta(days=40),
                             target_closure_date=self.today - timedelta(days=15))
        done = self.log(vehicle_number='MH00DONE01', status='resolved', issue_reported_date=self.today - timedelta(days=60),
                        target_closure_date=self.today - timedelta(days=30))
        order = [l.pk for l in self.page().context['logs']]
        self.assertEqual(order[:2], [very_late.pk, a_bit_late.pk])
        self.assertLess(order.index(newest.pk), order.index(done.pk))   # then newest reported first

    def test_overdue_only_filter_and_count(self):
        late = self.log(target_closure_date=self.today - timedelta(days=3), issue_reported_date=self.today - timedelta(days=9))
        self.log(vehicle_number='MH00FINE01', target_closure_date=self.today + timedelta(days=3))
        self.log(vehicle_number='MH00DONE02', status='closed', target_closure_date=self.today - timedelta(days=3))
        resp = self.page('?overdue=1')
        self.assertEqual([l.pk for l in resp.context['logs']], [late.pk])
        self.assertEqual(resp.context['overdue_count'], 1)
        self.assertTrue(resp.context['overdue_filter'])

    def test_the_row_shows_an_orange_overdue_clock_and_a_resolve_button(self):
        self.log(target_closure_date=self.today - timedelta(days=3), issue_reported_date=self.today - timedelta(days=9))
        html = self.page().content.decode()
        self.assertIn('aria-label="Overdue by 3 days"', html)
        self.assertIn('text-orange-500', html)
        self.assertIn('data-lucide="clock"', html)
        self.assertNotIn('Overdue 3d', html)                      # an icon now, not a text pill
        self.assertIn('Mark resolved', html)

    def table_body(self):
        html = self.page().content.decode()
        start = html.index('<tbody')
        return html[start:html.index('</tbody>', start)]

    def test_every_status_cell_reserves_the_clock_slot_so_it_never_shifts(self):
        for status in ('open', 'in_progress', 'under_review', 'resolved'):
            self.log(vehicle_number=f'MH00{status[:3].upper()}01', status=status)
        self.log(target_closure_date=self.today - timedelta(days=3), issue_reported_date=self.today - timedelta(days=9))
        body = self.table_body()
        self.assertEqual(body.count('data-overdue-slot'), 5)            # one slot per row, overdue or not
        self.assertEqual(body.count('data-overdue-clock'), 1)           # the clock only where overdue
        self.assertEqual(body.count('w-[5.5rem]'), 5)                   # a fixed-width slot for the status badge

    def test_the_table_uses_fixed_columns_and_hides_low_priority_ones_when_narrow(self):
        self.log()
        html = self.page().content.decode()
        self.assertIn('lg:table-fixed', html)
        body = self.table_body()
        self.assertIn('max-[1535px]:hidden', body)                      # the depot column (same as the project filter)
        self.assertIn('max-[1365px]:hidden', body)                      # the attachments column

    def test_row_actions_sit_in_a_three_dots_menu(self):
        self.log()
        html = self.page().content.decode()
        body = self.table_body()
        self.assertIn('row-menu-btn', body)                              # one three-dots button per row
        self.assertIn('role="menu"', body)
        for label in ('Mark resolved', 'Edit'):   # Delete is staff-only, so it is not in this user's menu
            self.assertIn(f'title="{label}"', body)                      # the actions are still there, inside the menu
        self.assertIn('function toggleRowMenu', html)
        self.assertNotIn('<col style="width:84px">', html)               # the actions column is narrower now

    def test_resolved_rows_have_no_resolve_button_or_badge(self):
        self.log(status='resolved', target_closure_date=self.today - timedelta(days=3), issue_reported_date=self.today - timedelta(days=9))
        html = self.page().content.decode()
        self.assertNotIn('Overdue by 3 days', html)
        self.assertNotIn('onclick="openResolveDialog', html)

    # -- details popup --------------------------------------------------------------------------
    def test_details_include_the_status_history(self):
        log = self.log()
        self.resolve(log)
        data = self.client.get(f'{self.BASE}{log.pk}/details/').json()['log']
        # Oldest first, so the popup reads as a timeline.
        self.assertEqual([h['to'] for h in data['status_history']], ['Open', 'Resolved'])
        self.assertEqual(data['status_history'][-1]['by'], 'Wiz Ard')
        self.assertEqual(data['status_history'][-1]['from'], 'Open')
        self.assertTrue(data['status_history'][-1]['since_previous'] is not None)


    # -- vehicle history in the details popup ---------------------------------------------------
    def details(self, log):
        resp = self.client.get(f'{self.BASE}{log.pk}/details/')
        self.assertEqual(resp.status_code, 200)
        return resp.json()['log']['vehicle_history']

    def test_details_summarise_the_vehicles_recent_tickets(self):
        today = self.today
        a = self.log(severity='critical', status='resolved', issue_reported_date=today - timedelta(days=20))
        b = self.log(severity='critical', status='closed', issue_reported_date=today - timedelta(days=10))
        current = self.log(severity='high', status='open', issue_reported_date=today - timedelta(days=2))
        self.log(severity='critical', status='open', issue_reported_date=today - timedelta(days=130))   # outside 3 months
        self.log(vehicle_number='MH99ZZ0000', severity='critical', issue_reported_date=today - timedelta(days=3))
        h = self.details(current)
        self.assertEqual((h['total'], h['critical'], h['resolved'], h['open']), (3, 2, 2, 1))
        self.assertEqual(h['recent_total'], 3)                                   # all within a month of this ticket
        self.assertIn('3 tickets in the last 3 months', h['summary'])
        self.assertIn('(3 in the last month)', h['summary'])
        self.assertIn('2 critical, 2 resolved, 1 open', h['summary'])
        self.assertEqual({t['issue_id'] for t in h['tickets']}, {a.issue_id, b.issue_id, current.issue_id})
        self.assertEqual([t['is_current'] for t in h['tickets']].count(True), 1)
        self.assertEqual([t for t in h['tickets'] if t['is_current']][0]['id'], current.pk)

    def test_a_lone_ticket_says_there_are_no_others(self):
        only = self.log()
        h = self.details(only)
        self.assertEqual(h['total'], 1)
        self.assertIn('No other tickets for this vehicle', h['summary'])

    def test_history_is_counted_around_the_ticket_being_read(self):
        old = self.log(issue_reported_date=self.today - timedelta(days=300), status='closed', severity='critical')
        self.log(issue_reported_date=self.today - timedelta(days=330), status='closed')
        self.log(issue_reported_date=self.today - timedelta(days=5))               # recent, but after this old ticket
        h = self.details(old)
        self.assertEqual(h['total'], 2)                                           # old ticket + the one just before it
        self.assertIn('the 3 months up to', h['summary'])                         # not "the last 3 months" for an old ticket

    def test_the_vehicle_is_matched_ignoring_spaces_and_case(self):
        self.log(vehicle_number='MH 12 AB 1111', issue_reported_date=self.today - timedelta(days=9))
        latest = self.log(vehicle_number='mh12ab1111', issue_reported_date=self.today - timedelta(days=4))
        self.assertEqual(self.details(latest)['total'], 2)

    def test_chips_cover_at_most_twelve_tickets(self):
        for n in range(15):
            self.log(issue_reported_date=self.today - timedelta(days=n))
        h = self.details(BatteryInterventionLog.objects.first())
        self.assertEqual(h['total'], 15)
        self.assertEqual(len(h['tickets']), 12)

    def test_the_page_has_the_history_block_back_button_and_sits_above_the_wizard(self):
        self.log()
        html = self.page().content.decode()
        self.assertIn('id="modalVehicleHistory"', html)
        self.assertIn('id="logModalBack"', html)
        modal_tag = html[html.index('<div id="logModal"'):]
        self.assertIn('z-[60]', modal_tag[:200])                                  # above the wizard (z-50)


@ISOLATED_CACHE
class FieldSuggestionTests(TestCase):
    """Wording the team reuses for the same alarm, and owner choices."""

    URL = '/ultratech/vehicle/battery-intervention-logs/field-suggestions/'

    def setUp(self):
        project = Project.objects.create(name='ULTRATECH', is_active=True)
        page = Page.objects.create(code='207', name='Battery Intervention Logs')
        group = Group.objects.create(name='Suggestion Editors')
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)
        self.user = User.objects.create_user(username='sugg-user', password='x', first_name='Sam', last_name='Suggest')
        self.user.profile.group = group
        self.user.profile.save()
        self.client = Client()
        self.client.force_login(self.user)
        session = self.client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()

    def log(self, **kw):
        kw.setdefault('depot', 'ULTRATECH')
        kw.setdefault('alarm_type', 'temperature_overheating')
        return make_log(**kw)

    def get(self, fields, alarm='temperature_overheating'):
        resp = self.client.get(self.URL, {'fields': fields, 'alarm_type': alarm})
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def texts(self, payload, field):
        return [(x['text'], x['count']) for x in payload['suggestions'][field]]

    def test_only_wording_used_more_than_once_is_suggested(self):
        for _ in range(3):
            self.log(solution='Topped up coolant and bled the system')
        for _ in range(2):
            self.log(solution='Replaced the cooling fan')
        self.log(solution='A one-off fix nobody repeated')
        got = self.texts(self.get('solution'), 'solution')
        self.assertEqual(got, [('Topped up coolant and bled the system', 3), ('Replaced the cooling fan', 2)])

    def test_the_same_wording_with_different_case_and_spacing_counts_together(self):
        self.log(cause='Low coolant level in the reservoir')
        self.log(cause='  low COOLANT level in the reservoir ')
        got = self.texts(self.get('cause'), 'cause')
        self.assertEqual([c for _t, c in got], [2])

    def test_wording_for_the_same_problem_is_shared_across_alarm_names(self):
        self.log(alarm_type='temperature', solution='Topped up coolant and bled the system')   # auto-generated name
        self.log(alarm_type='thermal_runaway', solution='Topped up coolant and bled the system')
        got = self.texts(self.get('solution', alarm='temperature_overheating'), 'solution')
        self.assertEqual(got, [('Topped up coolant and bled the system', 2)])

    def test_another_alarm_or_project_is_not_mixed_in(self):
        self.log(alarm_type='bms_fault', solution='Reset the BMS and re-flashed it')
        self.log(alarm_type='bms_fault', solution='Reset the BMS and re-flashed it')
        self.log(depot='NAGPUR', solution='Topped up coolant and bled the system')
        self.log(depot='NAGPUR', solution='Topped up coolant and bled the system')
        self.assertEqual(self.get('solution')['suggestions']['solution'], [])
        self.assertEqual(self.texts(self.get('solution', alarm='bms_fault'), 'solution'),
                         [('Reset the BMS and re-flashed it', 2)])

    def test_too_short_or_too_long_text_is_never_suggested(self):
        for _ in range(2):
            self.log(observation='ok')
            self.log(observation='x' * 401)
            self.log(observation='')
        self.assertEqual(self.get('observation')['suggestions']['observation'], [])

    def test_at_most_five_suggestions_most_used_first(self):
        for n in range(7):
            for _ in range(n + 2):
                self.log(preventive_measures=f'Inspect the clamps every {n + 1} weeks')
        got = self.texts(self.get('preventive_measures'), 'preventive_measures')
        self.assertEqual(len(got), 5)
        self.assertEqual([c for _t, c in got], [8, 7, 6, 5, 4])

    def test_risk_fields_come_from_risk_assessments_of_the_same_alarm_and_project(self):
        def assess(log, controls):
            RiskAssessment.objects.create(intervention=log, hazard_type='thermal_overheating', likelihood=3,
                                          severity=4, detectability=2, current_controls=controls,
                                          detection_gap='No alert below 40 litres')
        for _ in range(2):
            assess(self.log(), 'Weekly coolant level inspection')
        assess(self.log(depot='NAGPUR'), 'Weekly coolant level inspection')
        assess(self.log(alarm_type='bms_fault'), 'Weekly coolant level inspection')
        payload = self.get('current_controls,detection_gap')
        self.assertEqual(self.texts(payload, 'current_controls'), [('Weekly coolant level inspection', 2)])
        self.assertEqual(self.texts(payload, 'detection_gap'), [('No alert below 40 litres', 2)])

    def test_unknown_fields_are_ignored(self):
        payload = self.get('remarks,issue,solution,../etc')
        self.assertEqual(list(payload['suggestions']), ['solution'])
        self.assertEqual(self.get('')['suggestions'], {})

    def test_without_an_alarm_it_suggests_project_wide_wording(self):
        for alarm in ('bms_fault', 'leakage'):
            self.log(alarm_type=alarm, solution='Replaced the faulty connector')
        got = self.texts(self.get('solution', alarm=''), 'solution')
        self.assertEqual(got, [('Replaced the faulty connector', 2)])

    def test_owner_options_recent_then_resolvers_then_me_without_repeats(self):
        self.log(owner='Pratik', vehicle_number='MH00AA0001')
        self.log(owner='  pratik ', vehicle_number='MH00AA0002')
        self.log(owner='Devashish', vehicle_number='MH00AA0003')
        self.log(depot='NAGPUR', owner='Somebody Elsewhere', vehicle_number='MH00AA0004')
        ResolverName.objects.create(name='Ukey', project='ULTRATECH', is_active=True)
        ResolverName.objects.create(name='pratik', project='ULTRATECH', is_active=True)
        ResolverName.objects.create(name='Inactive Person', project='ULTRATECH', is_active=False)
        owners = self.get('owner')['owners']
        self.assertEqual(owners['me'], 'Sam Suggest')
        options = owners['options']
        self.assertEqual(len({o.lower().strip() for o in options}), len(options))        # no repeats
        self.assertIn('Ukey', options)
        self.assertIn('Sam Suggest', options)
        self.assertNotIn('Somebody Elsewhere', options)                                   # another project
        self.assertNotIn('Inactive Person', options)
        self.assertEqual(options[-1], 'Sam Suggest')                                      # you come last
        self.assertLess(options.index('Devashish'), options.index('Ukey'))                # recent before the resolver list

    def test_owners_are_only_returned_when_asked_for(self):
        self.assertNotIn('owners', self.get('solution'))

    def test_login_is_required(self):
        resp = Client().get(self.URL, {'fields': 'solution'})
        self.assertEqual(resp.status_code, 302)

    def test_the_page_has_the_template_bar_the_risk_defaults_and_a_per_user_store(self):
        html = self.client.get('/ultratech/vehicle/battery-intervention-logs/').content.decode()
        self.assertIn('id="templateBar"', html)
        self.assertIn("const USER_ID = '%s'" % self.user.pk, html)                # each user's suggestions are kept apart
        self.assertIn('"thermal_runaway"', html)                                  # the risk defaults are embedded
        self.assertIn('field-suggestions/', html)


class RiskDefaultsTests(TestCase):
    def test_every_manual_alarm_except_other_has_a_starting_assessment(self):
        from vehicle.forms import FirstNoticeForm
        offered = {value for value, _ in FirstNoticeForm.ALARM_TYPE_OPTIONS} - {'other'}
        self.assertTrue(offered <= set(RISK_DEFAULTS_BY_ALARM), offered - set(RISK_DEFAULTS_BY_ALARM))

    def test_defaults_only_use_values_the_form_accepts(self):
        from vehicle.forms import RiskAssessmentForm
        hazards = {v for v, _ in RiskAssessmentForm.HAZARD_TYPE_CHOICES if v}
        scopes = {v for v, _ in RiskAssessmentForm.HAZARD_SCOPE_CHOICES if v}
        for alarm, d in RISK_DEFAULTS_BY_ALARM.items():
            with self.subTest(alarm=alarm):
                self.assertIn(d['hazard_type'], hazards)
                self.assertIn(d['hazard_scope'], scopes)
                for rating in ('likelihood', 'severity', 'detectability'):
                    self.assertIn(d[rating], range(1, 6))

    def test_auto_generated_alarm_names_have_presets_too(self):
        for alarm in ('temperature', 'voltage_imbalance', 'soc_imbalance'):
            self.assertIn(alarm, RISK_DEFAULTS_BY_ALARM)


@ISOLATED_CACHE
class PagePerformanceTests(TestCase):
    """The logs page reads each list once, counts in one query, and a new ticket needs no reload."""

    URL = '/ultratech/vehicle/battery-intervention-logs/'

    def setUp(self):
        project = Project.objects.create(name='ULTRATECH', is_active=True)
        page = Page.objects.create(code='207', name='Battery Intervention Logs')
        group = Group.objects.create(name='Perf Editors')
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)
        self.user = User.objects.create_user(username='perf-user', password='x')
        self.user.profile.group = group
        self.user.profile.save()
        self.client = Client()
        self.client.force_login(self.user)
        session = self.client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()
        self.today = timezone.localdate()

    def make(self, n, **kw):
        return [
            make_log(depot='ULTRATECH', vehicle_number=f'MH50PF{i:04d}', severity=('critical', 'high', 'medium', 'low')[i % 4],
                     issue_reported_date=self.today - timedelta(days=i % 30), **kw)
            for i in range(n)
        ]

    def load(self, query=''):
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(self.URL + query)
        self.assertEqual(resp.status_code, 200)
        return resp, [q['sql'] for q in ctx.captured_queries]

    def test_the_query_count_does_not_grow_with_the_number_of_rows(self):
        self.make(5)
        self.load()                                       # the first request does one-off lookups (access rules)
        _, few = self.load()
        self.make(55)
        _, many = self.load()
        self.assertEqual(len(few), len(many))             # no query per row
        self.assertLessEqual(len(many), 23)               # it was 35 before the shared lists and merged counts

    def test_each_shared_list_is_read_once(self):
        self.make(3)
        _, queries = self.load()
        for table in ('vehicle_resolvername', 'dashboard_vehicletype', 'dashboard_depot'):
            with self.subTest(table=table):
                self.assertEqual(sum(1 for q in queries if f'FROM "{table}"' in q), 1)

    def test_counts_come_from_one_query_and_are_right(self):
        self.make(40)
        resp, queries = self.load()
        logs = BatteryInterventionLog.objects.filter(depot='ULTRATECH')
        self.assertEqual(resp.context['total'], logs.count())
        self.assertEqual(resp.context['critical_count'], logs.filter(severity='critical').count())
        self.assertEqual(resp.context['overdue_count'], sum(1 for l in logs if l.is_overdue))
        self.assertEqual(resp.context['page_obj'].paginator.count, resp.context['total'])
        self.assertLessEqual(sum(1 for q in queries if 'COUNT(' in q), 3)    # the aggregate + attachment counts + alarm filter

    def test_attachment_counts_are_right_for_the_rows_shown(self):
        a, b, c = self.make(3)
        BatteryInterventionAttachment.objects.bulk_create([
            BatteryInterventionAttachment(intervention=a, file='battery_intervention_attachments/x/1.txt'),
            BatteryInterventionAttachment(intervention=a, file='battery_intervention_attachments/x/2.txt'),
            BatteryInterventionAttachment(intervention=b, file='battery_intervention_attachments/x/3.txt'),
        ])
        resp, _ = self.load()
        counts = {l.pk: l.attachment_count for l in resp.context['logs']}
        self.assertEqual((counts[a.pk], counts[b.pk], counts[c.pk]), (2, 1, 0))

    def test_paging_still_works_with_the_known_count(self):
        self.make(70)
        resp, _ = self.load('?page=2')
        self.assertEqual(len(resp.context['logs']), 20)
        self.assertEqual(resp.context['page_obj'].number, 2)
        self.assertEqual(resp.context['total'], 70)

    def test_filters_still_narrow_the_counts(self):
        self.make(20)
        resp, _ = self.load('?severity=critical')
        self.assertEqual(resp.context['total'], 5)
        self.assertEqual(resp.context['critical_count'], 5)

    # -- a new ticket needs no page reload -----------------------------------------------------
    def create(self):
        return self.client.post(self.URL + 'first-notice/', {
            'first_notice-issue_reported_date': self.today.isoformat(),
            'first_notice-vehicle_number': 'MH50NEW001',
            'first_notice-alarm_type': 'bms_fault',
            'first_notice-severity': 'high',
            'first_notice-status': 'open',
            'first_notice-issue': 'Brand new',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def test_creating_a_ticket_returns_its_table_row(self):
        resp = self.create()
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()
        row = data['row_html']
        self.assertTrue(row.lstrip().startswith('<tr'))
        self.assertIn(data['issue_id'], row)
        self.assertIn('MH50NEW001', row)
        self.assertIn('data-overdue-slot', row)                               # the same status slots as every row
        self.assertIn(f'data-log-id="{data["log_id"]}"', row)                 # so the details popup can open it
        self.assertIn('Mark resolved', row)                                   # a new ticket can be resolved from the list

    def test_the_new_row_is_the_same_markup_as_the_list_row(self):
        import re
        data = self.create().json()
        resp, _ = self.load()
        html = resp.content.decode()
        start = html.index(f'data-log-id="{data["log_id"]}"')
        tr_start = html.rindex('<tr class="hover:bg-blue-50/50', 0, start)
        list_row = html[tr_start:html.index('</tr>', start) + 5]
        norm = lambda x: re.sub(r'<td([^>]*)>\s*[0-9\u2022]+\s*</td>', r'<td\1>#</td>', re.sub(r'\s+', ' ', x), count=1)
        self.assertEqual(norm(list_row).strip(), norm(data['row_html']).strip())

    def test_a_failed_create_returns_no_row(self):
        resp = self.client.post(self.URL + 'first-notice/', {'first_notice-vehicle_number': ''},
                                HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 400)
        self.assertNotIn('row_html', resp.json())


class SharedChoicesTests(TestCase):
    """The dropdown lists the page shares between forms."""

    def test_the_resolver_list_is_one_query_with_the_project_first_then_global(self):
        from vehicle.forms import _get_resolver_choices
        ResolverName.objects.create(name='Bravo', project='ULTRATECH', is_active=True)
        ResolverName.objects.create(name='Alpha', project='', is_active=True)
        ResolverName.objects.create(name='Charlie', project='NAGPUR', is_active=True)
        ResolverName.objects.create(name='Delta', project='ULTRATECH', is_active=False)
        with CaptureQueriesContext(connection) as ctx:
            choices = _get_resolver_choices(project_name='ultratech')
        self.assertEqual(len(ctx.captured_queries), 1)
        self.assertEqual([v for v, _ in choices], ['', 'Bravo', 'Alpha', '__other__'])

    def test_a_stored_resolver_missing_from_the_list_is_added_before_the_add_new_entry(self):
        from vehicle.forms import with_current_resolver
        base = [('', '-'), ('Alpha', 'Alpha'), ('__other__', 'Add')]
        self.assertEqual([v for v, _ in with_current_resolver(base, 'Gone Person')], ['', 'Alpha', 'Gone Person', '__other__'])
        self.assertEqual(with_current_resolver(base, 'Alpha'), base)
        self.assertEqual(with_current_resolver(base, ''), base)

    def test_forms_given_prebuilt_lists_make_no_queries(self):
        from vehicle.forms import FirstNoticeForm, InterventionOperationalForm
        with self.assertNumQueries(0):
            FirstNoticeForm(prefix='first_notice', project_name='ULTRATECH',
                            model_choices=[('', 'Select')], depot_choices=[('', 'Select')])
            InterventionOperationalForm(prefix='intervention', project_name='ULTRATECH',
                                        resolver_choices=[('', 'Select'), ('__other__', 'Add')])

    def test_forms_still_build_their_own_lists_when_none_are_given(self):
        from vehicle.forms import FirstNoticeForm
        form = FirstNoticeForm(prefix='first_notice', project_name='ULTRATECH')
        self.assertEqual(form.fields['vehicle_model'].choices[0][0], '')
        self.assertEqual(form.fields['project_depot'].choices[0][0], '')


@ISOLATED_CACHE
class FailedFixTests(TestCase):
    """An issue that returns within 7 days of being resolved means the fix did not hold."""

    BASE = '/ultratech/vehicle/battery-intervention-logs/'

    def setUp(self):
        project = Project.objects.create(name='ULTRATECH', is_active=True)
        page = Page.objects.create(code='207', name='Battery Intervention Logs')
        group = Group.objects.create(name='Fix Editors')
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)
        self.actor = User.objects.create_user(username='fix-actor', password='x')
        self.actor.profile.group = group
        self.actor.profile.save()
        self.fixer = User.objects.create_user(username='fix-owner', password='x')
        self.today = timezone.localdate()
        self.client = Client()
        self.client.force_login(self.actor)
        session = self.client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()

    def fixed(self, days_ago, **kw):
        log = make_log(depot='ULTRATECH', issue_reported_date=self.today - timedelta(days=days_ago + 5), **kw)
        log.status = 'resolved'
        log.issue_resolved_date = self.today - timedelta(days=days_ago)
        log.last_updated_by = self.fixer
        log.save()
        BatteryInterventionLog.objects.filter(pk=log.pk).update(last_updated_by=self.fixer)
        log.refresh_from_db()
        return log

    def test_only_fixes_inside_the_window_count(self):
        inside = self.fixed(3)
        self.fixed(9)                                   # resolved too long ago
        self.fixed(2, vehicle_number='MH99ZZ0000')      # another vehicle
        self.fixed(1, alarm_type='bms_fault')           # another problem
        found = recent_fixes('MH12AB1111', 'temperature_overheating', self.today)
        self.assertEqual([f.pk for f in found], [inside.pk])

    def test_flagging_marks_it_ineffective_notes_it_and_notifies_the_handlers(self):
        from dashboard.models import Notification
        fix = self.fixed(3)
        again = make_log(depot='ULTRATECH', issue_reported_date=self.today)
        self.assertEqual(flag_failed_fixes(again, actor=self.actor), [fix.issue_id])
        fix.refresh_from_db()
        self.assertEqual(fix.effectiveness_check, 'ineffective')
        self.assertIn(again.issue_id, fix.remarks)
        note = Notification.objects.get(user=self.fixer)
        self.assertIn(fix.issue_id, note.title)
        self.assertFalse(Notification.objects.filter(user=self.actor).exists())   # the person logging it already knows

    def test_flagging_twice_does_nothing_more(self):
        from dashboard.models import Notification
        self.fixed(3)
        again = make_log(depot='ULTRATECH', issue_reported_date=self.today)
        flag_failed_fixes(again, actor=self.actor)
        self.assertEqual(flag_failed_fixes(again, actor=self.actor), [])
        self.assertEqual(Notification.objects.filter(user=self.fixer).count(), 1)

    def test_suggestions_warn_before_the_new_issue_is_saved(self):
        fix = self.fixed(3)
        data = self.client.get(f'{self.BASE}suggestions/', {'vehicle': 'MH12AB1111', 'alarm_type': 'temperature_overheating'}).json()
        failed = data['repeat']['failed_fixes']
        self.assertEqual([f['issue_id'] for f in failed], [fix.issue_id])
        self.assertEqual(failed[0]['days_since'], 3)

    def test_saving_a_new_issue_flags_the_earlier_fix(self):
        fix = self.fixed(3)
        resp = self.client.post(f'{self.BASE}first-notice/', {
            'first_notice-issue_reported_date': self.today.isoformat(),
            'first_notice-vehicle_number': 'MH12AB1111',
            'first_notice-alarm_type': 'temperature_overheating',
            'first_notice-severity': 'high',
            'first_notice-status': 'open',
            'first_notice-issue': 'It is back',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['failed_fixes'], [fix.issue_id])
        fix.refresh_from_db()
        self.assertEqual(fix.effectiveness_check, 'ineffective')


class ReviewReminderTests(TestCase):
    """The daily due-date reminder also covers the 30 and 60-day reviews."""

    def test_email_lists_the_30_and_60_day_reviews(self):
        from email_service.services.emailservice import CNSEmailService
        today = timezone.localdate()
        a = make_log(review_date_30=today)
        b = make_log(vehicle_number='MH99ZZ0000', review_date_60=today)
        service = CNSEmailService.__new__(CNSEmailService)
        service.access_key = 'k'
        with mock.patch.object(CNSEmailService, '_make_request', return_value={'success': True}) as m:
            service.send_battery_intervention_due_date_alert([a, b], recipients=['x@x.com'])
        content = m.call_args.args[0]['content']
        self.assertIn('30-Day Review', content)
        self.assertIn('60-Day Review', content)

    def test_command_picks_up_logs_whose_review_is_today(self):
        today = timezone.localdate()
        thirty = make_log(review_date_30=today)
        sixty = make_log(vehicle_number='MH99ZZ0000', review_date_60=today)
        make_log(vehicle_number='MH88YY0000', review_date_30=today + timedelta(days=1))
        sent = {}

        def capture(logs, *args, **kwargs):
            sent['ids'] = {l.pk for l in logs}
            return {'success': True}

        with mock.patch('email_service.services.emailservice.CNSEmailService.send_battery_intervention_due_date_alert',
                        side_effect=capture):
            call_command('send_battery_intervention_due_date_reminder', stdout=StringIO())
        self.assertEqual(sent['ids'], {thirty.pk, sixty.pk})
