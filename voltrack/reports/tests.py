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

    def test_project_filter_shows_only_that_projects_interventions(self):
        BatteryInterventionLog.objects.create(
            issue_reported_date=date(2026, 1, 5), vehicle_number="OD19AE0001", severity="low", depot="JINDAL_STEEL_CEMENT")
        captured = {}

        def on_render(sender, template, context, **kwargs):
            if "page_obj" in context and "page_obj" not in captured:
                captured.update(page_obj=list(context["page_obj"]), choices=context["project_choices"])

        template_rendered.connect(on_render)
        try:
            response = self.client.get("/ultratech/reports/battery-intervention/?project=jindal_steel_cement")
        finally:
            template_rendered.disconnect(on_render)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([log.vehicle_number for log in captured["page_obj"]], ["OD19AE0001"])
        self.assertEqual(captured["choices"], ["JINDAL_STEEL_CEMENT", "Pune Depot"])      # every project stays selectable
        self.assertContains(response, 'name="project"')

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


class ReportExportJobTests(TestCase):
    """Every Battery Intervention Report download is built in the background:
    the start call returns at once, the finished file is stored, the user gets a
    bell notification linking to the download, and only the owner can download it."""

    BASE = "/ultratech/reports/battery-intervention/exports/"

    def setUp(self):
        import tempfile
        from django.test import override_settings

        self._media = tempfile.TemporaryDirectory()
        self._override = override_settings(
            MEDIA_ROOT=self._media.name,
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
            },
        )
        self._override.enable()
        self.addCleanup(self._override.disable)
        self.addCleanup(self._media.cleanup)

        project = Project.objects.create(name="ULTRATECH", is_active=True)
        page = Page.objects.create(code="411", name="Battery Intervention Report")
        group = Group.objects.create(name="Tracker Viewers")
        ga = GroupAccess.objects.create(group=group)
        ga.projects.add(project)
        ga.pages.add(page)

        self.user = self._make_user("tracker-owner", group)
        self.other = self._make_user("tracker-other", group)
        self.client = self._client_for(self.user)

        BatteryInterventionLog.objects.create(
            issue_reported_date=date(2026, 1, 5), vehicle_number="MH12AB1111",
            severity="high", depot="MBMT", alarm_type="temperature",
        )

    def _make_user(self, name, group):
        user = User.objects.create_user(username=name, password="x")
        user.profile.group = group
        user.profile.save()
        return user

    def _client_for(self, user):
        client = Client()
        client.force_login(user)
        session = client.session
        session["selected_project"] = "ULTRATECH"
        session.save()
        return client

    def _start(self, report_type="incidence_tracker", **data):
        from unittest import mock
        from reports import tasks

        # Run the task inline instead of on a broker / background thread.
        def run_inline(job_id):
            tasks.run_report_export.run(job_id)
            return None

        with mock.patch(
            "reports.views.battery_intervention_report.enqueue_report_export", run_inline
        ):
            payload = {"report_type": report_type, "date_from": "2026-01-01", "date_to": "2026-12-31", **data}
            return self.client.post(self.BASE + "start/", payload)

    def test_every_report_type_builds_a_file_and_notifies_with_download_link(self):
        from dashboard.models import Notification
        from reports.models.report_export_job import ReportExportJob
        from reports.report_exports import REPORT_TYPES

        for report_type, spec in REPORT_TYPES.items():
            if 'build_job' in spec:      # not a Battery Intervention download (see vehicle.test_dtc_alerts_export)
                continue
            with self.subTest(report_type=report_type):
                resp = self._start(report_type, date_from="2026-01-01", date_to="2026-01-31")
                self.assertEqual(resp.status_code, 200, resp.content)
                job = ReportExportJob.objects.get(report_type=report_type)
                self.assertEqual(job.status, "succeeded")
                self.assertEqual(job.row_count, 1)
                self.assertEqual(job.filters, {"date_from": "2026-01-01", "date_to": "2026-01-31"})
                self.assertTrue(job.file_name.endswith("." + spec["ext"]))

                note = Notification.objects.filter(user=self.user).latest("id")
                self.assertEqual(note.notification_type, "success")
                self.assertIn(f"job={job.id}", note.link)
                self.assertIn(spec["label"], note.title)

                dl = self.client.get(note.link, follow=True)
                self.assertEqual(dl.status_code, 200)
                self.assertEqual(dl["Content-Type"], spec["content_type"])
                self.assertTrue(b"".join(dl.streaming_content).startswith(b"PK"))

    def test_summary_report_has_overall_depot_and_intervention_sheets(self):
        import io
        import openpyxl
        from django.core.files.storage import default_storage
        from reports.models.report_export_job import ReportExportJob

        BatteryInterventionLog.objects.create(
            issue_reported_date=date(2026, 1, 6), vehicle_number="MH12AB2222",
            severity="critical", depot="MBMT", project_depot="Mumbai Depot",
            alarm_type="soc_jump_drop", status="closed",
        )
        self._start("summary")
        job = ReportExportJob.objects.get()
        with default_storage.open(job.file_path, "rb") as fh:
            wb = openpyxl.load_workbook(io.BytesIO(fh.read()))
        self.assertEqual(wb.sheetnames, ["Overall Summary", "Summary - MBMT", "Interventions"])

        interventions = wb["Interventions"]
        self.assertEqual(interventions.max_row, 3)  # header + 2 logs
        self.assertEqual(interventions["E2"].value, "MH12AB2222")  # newest first

        project_sheet = wb["Summary - MBMT"]
        header = [c.value for c in project_sheet[4]]
        self.assertEqual(header[0], "Metric")
        self.assertIn("Mumbai Depot", header)  # depots side by side

    def test_unknown_report_type_is_rejected(self):
        resp = self._start("nope")
        self.assertEqual(resp.status_code, 400)

    def test_other_user_cannot_download_or_poll(self):
        from reports.models.report_export_job import ReportExportJob

        self._start()
        job = ReportExportJob.objects.get()
        intruder = self._client_for(self.other)
        self.assertEqual(intruder.get(f"{self.BASE}download/?job={job.id}").status_code, 404)
        self.assertEqual(intruder.get(f"{self.BASE}status/?job={job.id}").status_code, 404)

    def test_second_start_while_active_reuses_the_running_job(self):
        from reports.models.report_export_job import ReportExportJob

        period = {"date_from": "2026-01-01", "date_to": "2026-12-31"}
        job = ReportExportJob.objects.create(
            user=self.user, report_type="full_detail", status="running", filters=period)
        resp = self.client.post(self.BASE + "start/", {"report_type": "full_detail", **period})
        self.assertTrue(resp.json()["already_running"])
        self.assertEqual(resp.json()["job"]["job_id"], job.id)
        self.assertEqual(ReportExportJob.objects.count(), 1)

    def test_same_report_for_a_different_period_is_a_new_job(self):
        from reports.models.report_export_job import ReportExportJob

        ReportExportJob.objects.create(
            user=self.user, report_type="full_detail", status="running",
            filters={"date_from": "2026-01-01", "date_to": "2026-12-31"})
        resp = self._start("full_detail", date_from="2026-02-01", date_to="2026-02-28")
        self.assertFalse(resp.json()["already_running"])
        self.assertEqual(ReportExportJob.objects.count(), 2)

    def test_period_is_required_and_must_be_valid(self):
        from reports.models.report_export_job import ReportExportJob

        base = self.BASE + "start/"
        cases = [
            {"report_type": "full_detail"},                                              # no period at all
            {"report_type": "full_detail", "date_from": "2026-01-01"},                  # missing end
            {"report_type": "full_detail", "date_from": "nope", "date_to": "2026-01-31"},
            {"report_type": "full_detail", "date_from": "2026-02-01", "date_to": "2026-01-01"},  # reversed
        ]
        for data in cases:
            with self.subTest(data=data):
                resp = self.client.post(base, data)
                self.assertEqual(resp.status_code, 400)
                self.assertFalse(resp.json()["success"])
        self.assertEqual(ReportExportJob.objects.count(), 0)

    def test_period_limits_the_rows_in_the_file(self):
        from reports.models.report_export_job import ReportExportJob

        resp = self._start("summary", date_from="2026-03-01", date_to="2026-03-31")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(ReportExportJob.objects.get().row_count, 0)  # the only log is dated 2026-01-05

    def test_different_report_types_can_run_side_by_side(self):
        from reports.models.report_export_job import ReportExportJob

        ReportExportJob.objects.create(user=self.user, report_type="full_detail", status="running")
        resp = self._start("summary")
        self.assertFalse(resp.json()["already_running"])
        self.assertEqual(ReportExportJob.objects.count(), 2)

    def test_failed_build_marks_job_failed_and_notifies(self):
        from unittest import mock
        from dashboard.models import Notification
        from reports.models.report_export_job import ReportExportJob

        with mock.patch("reports.report_exports.build_incidence_tracker_xlsx", side_effect=RuntimeError("boom")):
            self._start()
        job = ReportExportJob.objects.get()
        self.assertEqual(job.status, "failed")
        self.assertNotIn("boom", job.error)
        self.assertEqual(Notification.objects.get(user=self.user).notification_type, "error")
