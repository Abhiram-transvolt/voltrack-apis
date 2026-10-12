from datetime import date

from django.contrib.auth.models import Group, User
from django.test import Client, TestCase
from django.test.signals import template_rendered

from dashboard.models import GroupAccess, Page, Project
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog
# vehicle/models/__init__.py doesn't re-export every model, so importing only
# BatteryInterventionLog leaves CAPAAction (etc.) unregistered with the app
# registry when this test module is the first thing Django loads -- the
# prefetch_related('capa_actions') in the view then hits a table that was
# never created for the test database. Force registration explicitly.
from vehicle.models.capa_action import CAPAAction  # noqa: F401
from vehicle.models.risk_assesment import RiskAssessment  # noqa: F401
from vehicle.models.lesson_learned import LessonsLearned  # noqa: F401


class BatteryInterventionReportOrderingTests(TestCase):
    """The Battery Intervention Reports table is sorted by reported date
    (newest first), and within the same date, by criticality (critical
    first). Severity is a free-text choice field ('low'/'high'/...), so a
    naive order_by('severity') would sort alphabetically -- this pins the
    intended rank-based ordering instead.
    """

    def setUp(self):
        project = Project.objects.create(name="ULTRATECH", is_active=True)
        page = Page.objects.create(code="411", name="Battery Intervention Report")
        group = Group.objects.create(name="Battery Intervention Report Viewers")
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)

        self.user = User.objects.create_user(username="bir-tester", password="x")
        self.user.profile.group = group
        self.user.profile.save()

        self.client = Client()
        self.client.force_login(self.user)
        session = self.client.session
        session["selected_project"] = "ULTRATECH"
        session.save()

        # Same day, mixed severities -- expect critical, high, medium, low.
        self.low = BatteryInterventionLog.objects.create(
            issue_reported_date=date(2026, 1, 5), vehicle_number="MH12AB1111",
            severity="low", depot="Pune Depot",
        )
        self.critical = BatteryInterventionLog.objects.create(
            issue_reported_date=date(2026, 1, 5), vehicle_number="MH12AB2222",
            severity="critical", depot="Pune Depot",
        )
        self.medium = BatteryInterventionLog.objects.create(
            issue_reported_date=date(2026, 1, 5), vehicle_number="MH12AB3333",
            severity="medium", depot="Pune Depot",
        )
        self.high = BatteryInterventionLog.objects.create(
            issue_reported_date=date(2026, 1, 5), vehicle_number="MH12AB4444",
            severity="high", depot="Pune Depot",
        )
        # A later date should always come first, regardless of severity.
        self.newer_low = BatteryInterventionLog.objects.create(
            issue_reported_date=date(2026, 1, 6), vehicle_number="MH12AB5555",
            severity="low", depot="Pune Depot",
        )

    def test_main_report_table_sorted_by_date_then_criticality(self):
        captured = {}

        def on_render(sender, template, context, **kwargs):
            if "page_obj" in context and "page_obj" not in captured:
                captured["page_obj"] = list(context["page_obj"])

        template_rendered.connect(on_render)
        try:
            response = self.client.get("/ultratech/reports/battery-intervention/")
        finally:
            template_rendered.disconnect(on_render)

        self.assertEqual(response.status_code, 200)
        ordered_ids = [log.issue_id for log in captured["page_obj"]]
        expected = [
            self.newer_low.issue_id,
            self.critical.issue_id,
            self.high.issue_id,
            self.medium.issue_id,
            self.low.issue_id,
        ]
        self.assertEqual(ordered_ids, expected)

    def test_logs_partial_sorted_by_date_then_criticality(self):
        response = self.client.get(
            "/ultratech/reports/battery-intervention/logs-partial/",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        html = response.json()["table_html"]

        # The critical issue's row must appear before the medium/low rows
        # for the same date in the rendered HTML.
        self.assertLess(html.index(self.critical.issue_id), html.index(self.high.issue_id))
        self.assertLess(html.index(self.high.issue_id), html.index(self.medium.issue_id))
        self.assertLess(html.index(self.medium.issue_id), html.index(self.low.issue_id))
        self.assertLess(html.index(self.newer_low.issue_id), html.index(self.critical.issue_id))
