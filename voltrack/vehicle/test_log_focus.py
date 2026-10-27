from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from dashboard.models import GroupAccess, Page, Project
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog

ISOLATED_CACHE = override_settings(
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'log-focus-tests'}}
)


@ISOLATED_CACHE
class LogFocusTests(TestCase):
    """A ticket logged for an earlier day must be findable on the list straight after saving."""

    URL = '/ultratech/vehicle/battery-intervention-logs/'

    def setUp(self):
        project = Project.objects.create(name='ULTRATECH', is_active=True)
        page, _ = Page.objects.get_or_create(code='207', defaults={'name': 'Battery Intervention Logs'})
        group = Group.objects.create(name='Focus Editors')
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)
        user = User.objects.create_user(username='focus-user', password='x')
        user.profile.group = group
        user.profile.save()
        self.client = Client()
        self.client.force_login(user)
        session = self.client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()
        self.today = timezone.localdate()

    def log(self, days_ago, n=0, **extra):
        return BatteryInterventionLog.objects.create(
            issue_reported_date=self.today - timedelta(days=days_ago), vehicle_number=f'MH50FC{n:04d}',
            severity='high', depot='ULTRATECH', alarm_type='bms_fault', issue='x', **extra)

    def crowded_list(self):
        for n in range(60):                    # more than one page of newer tickets
            self.log(0, n)
        # The one logged for an earlier day. Its target is in the future so it is not overdue (overdue
        # tickets are listed first and would never be left behind on a later page).
        return self.log(12, target_closure_date=self.today + timedelta(days=30))

    def load(self, query=''):
        resp = self.client.get(self.URL + query)
        self.assertEqual(resp.status_code, 200)
        return resp

    def test_without_focus_an_old_ticket_is_on_a_later_page(self):
        old = self.crowded_list()
        resp = self.load()
        self.assertNotIn(old.pk, [l.pk for l in resp.context['logs']])

    def test_focus_opens_the_page_that_holds_the_ticket(self):
        old = self.crowded_list()
        resp = self.load(f'?focus={old.issue_id}')
        self.assertEqual(resp.context['page_obj'].number, 2)
        self.assertIn(old.pk, [l.pk for l in resp.context['logs']])

    def test_an_explicit_page_wins_over_focus(self):
        old = self.crowded_list()
        resp = self.load(f'?focus={old.issue_id}&page=1')
        self.assertEqual(resp.context['page_obj'].number, 1)

    def test_focus_respects_the_date_filter_the_page_is_showing(self):
        old = self.crowded_list()
        start = (self.today - timedelta(days=14)).isoformat()
        resp = self.load(f'?date_from={start}&date_to={self.today.isoformat()}&focus={old.issue_id}')
        self.assertIn(old.pk, [l.pk for l in resp.context['logs']])

    def test_an_unknown_focus_is_ignored(self):
        self.crowded_list()
        self.assertEqual(self.load('?focus=NOPE00').context['page_obj'].number, 1)

    def test_focus_is_not_carried_into_the_page_links(self):
        old = self.crowded_list()
        self.assertNotIn('focus', self.load(f'?focus={old.issue_id}').context['query_string'])

    def test_tickets_on_the_same_day_keep_a_stable_order(self):
        first, second = self.log(0, 1), self.log(0, 2)
        ids = [l.pk for l in self.load().context['logs']]
        self.assertLess(ids.index(second.pk), ids.index(first.pk))      # newest id first within a day

    def test_overdue_tickets_are_listed_first(self):
        fresh = self.log(0, 1)
        overdue = self.log(12, 2, target_closure_date=self.today - timedelta(days=3))
        resp = self.load()
        ids = [l.pk for l in resp.context['logs']]
        self.assertLess(ids.index(overdue.pk), ids.index(fresh.pk))
        self.assertEqual(resp.context['overdue_count'], 1)

    def test_focus_finds_a_ticket_on_a_later_page_of_the_overdue_first_list(self):
        for n in range(60):
            self.log(5, n, target_closure_date=self.today - timedelta(days=1))   # 60 overdue tickets
        quiet = self.log(0, 99, target_closure_date=self.today + timedelta(days=30))
        resp = self.load(f'?focus={quiet.issue_id}')
        self.assertEqual(resp.context['page_obj'].number, 2)
        self.assertIn(quiet.pk, [l.pk for l in resp.context['logs']])
