from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from dashboard.models import Project
from dashboard.views.administration.email_recipients import parse_emails
from email_service.constants import (
    EMAIL_USE_CASES,
    GENERAL_EMAIL_USE_CASES,
    USE_CASE_FEEDBACK_SUBMITTED,
    USE_CASE_USER_SECURITY_ALERT,
    USE_CASE_BATTERY_INTERVENTION_CLOSED,
    USE_CASE_BATTERY_INTERVENTION_CREATED,
)
from email_service.models import (
    EmailRecipientRule,
    EmailRecipientRuleHistory,
    EmailUseCase,
)
from email_service.services.emailservice import CNSEmailService
from email_service.services.recipient_resolver import resolve_general_recipients, resolve_recipients


def seed_use_cases():
    for scoped, cases in ((True, EMAIL_USE_CASES), (False, GENERAL_EMAIL_USE_CASES)):
        for code, name, module, description, sort_order in cases:
            EmailUseCase.objects.get_or_create(
                code=code,
                defaults={"name": name, "module": module, "description": description,
                          "sort_order": sort_order, "is_project_scoped": scoped},
            )


class ParseEmailsTests(TestCase):
    def test_splits_dedupes_and_flags_invalid(self):
        valid, invalid = parse_emails("A@x.com, b@x.com\nA@X.com; nope  c@x.com")
        self.assertEqual(valid, ["a@x.com", "b@x.com", "c@x.com"])
        self.assertEqual(invalid, ["nope"])

    @override_settings(EMAIL_RECIPIENT_ALLOWED_DOMAINS=["transvolt.in"])
    def test_domain_allow_list(self):
        valid, invalid = parse_emails("a@transvolt.in b@gmail.com")
        self.assertEqual(valid, ["a@transvolt.in"])
        self.assertEqual(len(invalid), 1)


class ResolverTests(TestCase):
    def setUp(self):
        seed_use_cases()
        self.project = Project.objects.create(name="MBMT")
        self.created = EmailUseCase.objects.get(code=USE_CASE_BATTERY_INTERVENTION_CREATED)
        self.closed = EmailUseCase.objects.get(code=USE_CASE_BATTERY_INTERVENTION_CLOSED)

    def rule(self, depot="", use_case=None, **kw):
        kw.setdefault("to_list", ["to@x.com"])
        return EmailRecipientRule.objects.create(
            project=self.project, depot=depot, use_case=use_case or self.created, **kw
        )

    def test_project_rule_used_and_cross_list_duplicates_removed(self):
        self.rule(to_list=["a@x.com"], cc_list=["a@x.com", "b@x.com"], bcc_list=["b@x.com", "c@x.com"])
        r = resolve_recipients(USE_CASE_BATTERY_INTERVENTION_CREATED, "mbmt")
        self.assertEqual((r.to, r.cc, r.bcc), (["a@x.com"], ["b@x.com"], ["c@x.com"]))

    def test_depot_rule_replaces_project_rule(self):
        self.rule(to_list=["proj@x.com"])
        self.rule(depot="Pune", to_list=["pune@x.com"])
        r = resolve_recipients(USE_CASE_BATTERY_INTERVENTION_CREATED, "MBMT", "pune")
        self.assertEqual(r.to, ["pune@x.com"])
        other = resolve_recipients(USE_CASE_BATTERY_INTERVENTION_CREATED, "MBMT", "Nagpur")
        self.assertEqual(other.to, ["proj@x.com"])

    def test_depot_rule_can_merge_with_project_rule(self):
        self.rule(to_list=["proj@x.com"], cc_list=["pc@x.com"])
        self.rule(depot="Pune", to_list=["pune@x.com"], merge_with_project=True)
        r = resolve_recipients(USE_CASE_BATTERY_INTERVENTION_CREATED, "MBMT", "Pune")
        self.assertEqual(r.to, ["proj@x.com", "pune@x.com"])
        self.assertEqual(r.cc, ["pc@x.com"])

    def test_disabled_rule_disables_the_email(self):
        self.rule(is_enabled=False)
        self.assertFalse(resolve_recipients(USE_CASE_BATTERY_INTERVENTION_CREATED, "MBMT").enabled)

    def test_use_cases_are_independent(self):
        self.rule(to_list=["created@x.com"])
        self.rule(use_case=self.closed, to_list=["closed@x.com"])
        self.assertEqual(resolve_recipients(USE_CASE_BATTERY_INTERVENTION_CLOSED, "MBMT").to, ["closed@x.com"])

    def test_missing_rule_returns_no_recipients(self):
        r = resolve_recipients(USE_CASE_BATTERY_INTERVENTION_CREATED, "MBMT")
        self.assertEqual((r.to, r.cc, r.bcc, r.source), ([], [], [], "none"))
        self.assertTrue(r.enabled)

    def test_unknown_project_returns_no_recipients(self):
        r = resolve_recipients(USE_CASE_BATTERY_INTERVENTION_CREATED, "NOPE")
        self.assertEqual((r.to, r.source), ([], "none"))

    def test_rule_without_to_returns_no_recipients(self):
        self.rule(to_list=[], cc_list=["cc@x.com"])
        self.assertEqual(resolve_recipients(USE_CASE_BATTERY_INTERVENTION_CREATED, "MBMT").to, [])


class SendPayloadTests(TestCase):
    def setUp(self):
        seed_use_cases()
        self.project = Project.objects.create(name="MBMT")
        self.uc = EmailUseCase.objects.get(code=USE_CASE_BATTERY_INTERVENTION_CLOSED)

    def _send_closed(self):
        service = CNSEmailService.__new__(CNSEmailService)
        service.access_key = "k"
        log = SimpleNamespace(
            depot="MBMT", project_depot="Pune", issue_id="BI-1", vehicle_number="V1",
            status="closed", issue="x", closed_by=None, updated_at=None,
        )
        with mock.patch.object(CNSEmailService, "_make_request", return_value={"success": True}) as m:
            result = service.send_battery_intervention_closed_alert(log)
        return result, m

    def test_closed_email_says_unavailable_when_names_are_missing(self):
        EmailRecipientRule.objects.create(project=self.project, use_case=self.uc, to_list=["t@x.com"])
        _, m = self._send_closed()   # closed_by=None, no reported_by / resolved_by on the log
        html = m.call_args.args[0]["content"]
        for label in ("Reported By", "Resolved By", "Closed By"):
            self.assertIn(f">{label}</td>", html)
        self.assertEqual(html.count("Unavailable"), 3)

    def test_closed_email_uses_real_names_when_present(self):
        EmailRecipientRule.objects.create(project=self.project, use_case=self.uc, to_list=["t@x.com"])
        service = CNSEmailService.__new__(CNSEmailService)
        service.access_key = "k"
        named = SimpleNamespace(get_full_name=lambda: "Asha Rao")
        blank = SimpleNamespace(get_full_name=lambda: "   ")
        log = SimpleNamespace(
            depot="MBMT", project_depot="Pune", issue_id="BI-2", vehicle_number="V1", status="closed",
            issue="x", closed_by=blank, reported_by=named, resolved_by="  ", updated_at=None,
        )
        with mock.patch.object(CNSEmailService, "_make_request", return_value={"success": True}) as m:
            service.send_battery_intervention_closed_alert(log)
        html = m.call_args.args[0]["content"]
        self.assertIn("Asha Rao", html)
        self.assertEqual(html.count("Unavailable"), 2)   # blank closed_by and blank resolved_by

    def test_payload_carries_to_cc_and_bcc_from_rule(self):
        EmailRecipientRule.objects.create(
            project=self.project, use_case=self.uc,
            to_list=["t@x.com"], cc_list=["c@x.com"], bcc_list=["b@x.com"],
        )
        _, m = self._send_closed()
        payload = m.call_args.args[0]
        self.assertEqual(payload["recipients"], ["t@x.com"])
        self.assertEqual(payload["cc_list"], ["c@x.com"])
        self.assertEqual(payload["bcc_list"], ["b@x.com"])

    def test_disabled_rule_skips_sending(self):
        EmailRecipientRule.objects.create(
            project=self.project, use_case=self.uc, to_list=["t@x.com"], is_enabled=False
        )
        result, m = self._send_closed()
        self.assertEqual(result.get("skipped"), "disabled")
        m.assert_not_called()

    def test_unconfigured_scope_sends_nothing(self):
        result, m = self._send_closed()
        self.assertFalse(result["success"])
        self.assertIn("No recipients", result["error"])
        m.assert_not_called()

    def test_bcc_list_is_empty_list_when_not_configured(self):
        EmailRecipientRule.objects.create(project=self.project, use_case=self.uc, to_list=["t@x.com"])
        _, m = self._send_closed()
        self.assertEqual(m.call_args.args[0]["bcc_list"], [])


class AdminPageTests(TestCase):
    def setUp(self):
        seed_use_cases()
        self.project = Project.objects.create(name="MBMT")
        self.uc = EmailUseCase.objects.get(code=USE_CASE_BATTERY_INTERVENTION_CREATED)
        self.admin = User.objects.create_superuser("admin", "a@x.com", "pw")
        self.staff = User.objects.create_user("staff", "s@x.com", "pw", is_staff=True)
        # Admin pages live under the project prefix; the project-RBAC check is
        # not what these tests are about, so let it through.
        patcher = mock.patch(
            "dashboard.services.rbacService.RBACService.can_access_project_url",
            return_value=True,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.url = "/mbmt/administration/email-recipients/"

    def post(self, **fields):
        data = {"action": "save", "project": self.project.pk, "depot": ""}
        data.update(fields)
        return self.client.post(self.url, data)

    def test_non_superuser_is_denied(self):
        self.client.force_login(self.staff)
        self.assertNotEqual(self.client.get(self.url).status_code, 200)
        self.assertNotEqual(self.post().status_code, 200)
        self.assertFalse(EmailRecipientRule.objects.filter(project=self.project).exists())

    def test_superuser_can_save_and_history_is_written(self):
        self.client.force_login(self.admin)
        resp = self.post(**{f"to_{self.uc.pk}": "a@x.com\nb@x.com", f"cc_{self.uc.pk}": "c@x.com",
                            f"bcc_{self.uc.pk}": "d@x.com", f"enabled_{self.uc.pk}": "on"})
        self.assertEqual(resp.status_code, 302)
        rule = EmailRecipientRule.objects.get(project=self.project, use_case=self.uc, depot="")
        self.assertEqual((rule.to_list, rule.cc_list, rule.bcc_list),
                         (["a@x.com", "b@x.com"], ["c@x.com"], ["d@x.com"]))
        self.assertEqual(rule.updated_by, self.admin)
        self.assertEqual(EmailRecipientRuleHistory.objects.filter(action="created").count(), 1)

        # re-saving identical data records nothing new
        self.post(**{f"to_{self.uc.pk}": "a@x.com b@x.com", f"cc_{self.uc.pk}": "c@x.com",
                     f"bcc_{self.uc.pk}": "d@x.com", f"enabled_{self.uc.pk}": "on"})
        self.assertEqual(EmailRecipientRuleHistory.objects.count(), 1)

    def test_invalid_email_saves_nothing(self):
        self.client.force_login(self.admin)
        resp = self.post(**{f"to_{self.uc.pk}": "good@x.com bad", f"enabled_{self.uc.pk}": "on"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "invalid address")
        self.assertFalse(EmailRecipientRule.objects.filter(project=self.project).exists())

    def test_enabled_rule_requires_to(self):
        self.client.force_login(self.admin)
        resp = self.post(**{f"cc_{self.uc.pk}": "c@x.com", f"enabled_{self.uc.pk}": "on"})
        self.assertContains(resp, "To is required")
        self.assertFalse(EmailRecipientRule.objects.filter(project=self.project).exists())

    def test_delete_rule_is_logged(self):
        self.client.force_login(self.admin)
        rule = EmailRecipientRule.objects.create(project=self.project, use_case=self.uc, to_list=["a@x.com"])
        self.client.post(self.url, {"action": "delete_rule", "rule_id": rule.pk,
                                    "project": self.project.pk, "depot": ""})
        self.assertFalse(EmailRecipientRule.objects.filter(pk=rule.pk).exists())
        self.assertEqual(EmailRecipientRuleHistory.objects.filter(action="deleted").count(), 1)

    def test_page_renders_with_scopes(self):
        self.client.force_login(self.admin)
        self.post(**{f"to_{self.uc.pk}": "a@x.com", f"enabled_{self.uc.pk}": "on"})
        resp = self.client.get(self.url, {"project": self.project.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Configured lists")
        self.assertNotContains(resp, "Recent changes")
        self.assertNotContains(resp, "Database tables")
        self.assertContains(resp, "a@x.com")
        self.assertEqual(self.client.get(self.url).status_code, 200)  # no project selected


class SeedMigrationTests(TestCase):
    def test_seed_creates_use_cases_only_and_is_idempotent(self):
        import importlib

        from django.apps import apps

        Project.objects.create(name="Nagpur")
        migration = importlib.import_module("email_service.migrations.0002_seed_email_use_cases_and_rules")
        migration.seed(apps, None)
        migration.seed(apps, None)

        self.assertEqual(EmailUseCase.objects.count(), len(EMAIL_USE_CASES))
        self.assertFalse(EmailRecipientRule.objects.exists())  # no addresses are seeded from code


class DjangoAdminTests(TestCase):
    def setUp(self):
        seed_use_cases()
        self.project = Project.objects.create(name="MBMT")
        self.uc = EmailUseCase.objects.get(code=USE_CASE_BATTERY_INTERVENTION_CREATED)
        self.admin = User.objects.create_superuser("root", "r@x.com", "pw")
        self.client.force_login(self.admin)

    def test_changelists_render(self):
        for name in ("emailusecase", "emailrecipientrule", "emailrecipientrulehistory"):
            resp = self.client.get(f"/admin/email_service/{name}/")
            self.assertEqual(resp.status_code, 200, name)

    def test_add_validates_and_writes_history(self):
        url = "/admin/email_service/emailrecipientrule/add/"
        base = {"project": self.project.pk, "depot": "", "use_case": self.uc.pk, "is_enabled": "on",
                "bcc_list": "[]", "cc_list": "[]"}
        bad = self.client.post(url, {**base, "to_list": '["not-an-email"]'})
        self.assertEqual(bad.status_code, 200)
        self.assertFalse(EmailRecipientRule.objects.exists())

        ok = self.client.post(url, {**base, "to_list": '["A@x.com", "a@x.com"]'})
        self.assertEqual(ok.status_code, 302)
        rule = EmailRecipientRule.objects.get()
        self.assertEqual(rule.to_list, ["a@x.com"])
        self.assertEqual(rule.updated_by, self.admin)
        self.assertEqual(EmailRecipientRuleHistory.objects.filter(action="created").count(), 1)


class GeneralListTests(TestCase):
    """Feedback / security alerts: one system-wide list, no project."""

    def setUp(self):
        seed_use_cases()
        self.feedback = EmailUseCase.objects.get(code=USE_CASE_FEEDBACK_SUBMITTED)
        self.security = EmailUseCase.objects.get(code=USE_CASE_USER_SECURITY_ALERT)

    def test_general_use_cases_are_not_project_scoped(self):
        self.assertFalse(self.feedback.is_project_scoped)
        self.assertTrue(EmailUseCase.objects.get(code=USE_CASE_BATTERY_INTERVENTION_CLOSED).is_project_scoped)

    def test_resolve_general(self):
        self.assertEqual(resolve_general_recipients(USE_CASE_FEEDBACK_SUBMITTED).to, [])
        EmailRecipientRule.objects.create(
            project=None, use_case=self.feedback, to_list=["f@x.com"], cc_list=["f@x.com", "c@x.com"], bcc_list=["b@x.com"]
        )
        r = resolve_general_recipients(USE_CASE_FEEDBACK_SUBMITTED)
        self.assertEqual((r.to, r.cc, r.bcc), (["f@x.com"], ["c@x.com"], ["b@x.com"]))

    def test_only_one_general_list_per_use_case(self):
        from django.db import IntegrityError, transaction

        EmailRecipientRule.objects.create(project=None, use_case=self.feedback, to_list=["a@x.com"])
        with self.assertRaises(IntegrityError), transaction.atomic():
            EmailRecipientRule.objects.create(project=None, use_case=self.feedback, to_list=["b@x.com"])

    def test_model_rejects_project_on_general_use_case_and_vice_versa(self):
        from django.core.exceptions import ValidationError

        project = Project.objects.create(name="MBMT")
        with self.assertRaises(ValidationError):
            EmailRecipientRule(project=project, use_case=self.feedback, to_list=["a@x.com"]).full_clean()
        scoped = EmailUseCase.objects.get(code=USE_CASE_BATTERY_INTERVENTION_CLOSED)
        with self.assertRaises(ValidationError):
            EmailRecipientRule(project=None, use_case=scoped, to_list=["a@x.com"]).full_clean()

    def _feedback(self):
        user = SimpleNamespace(get_full_name=lambda: "Jo", username="jo", email="jo@x.com")
        return SimpleNamespace(
            feedback_type="bug", reported_by=user, page_url="", browser="", os="", device="",
            title="T", description="D", created_at=None, id=1,
            get_feedback_type_display=lambda: "Bug Report",
        )

    def test_feedback_email_uses_general_list(self):
        EmailRecipientRule.objects.create(
            project=None, use_case=self.feedback, to_list=["f@x.com"], bcc_list=["b@x.com"]
        )
        service = CNSEmailService.__new__(CNSEmailService)
        service.access_key = "k"
        with mock.patch.object(CNSEmailService, "_make_request", return_value={"success": True}) as m:
            service.send_feedback_notification(self._feedback())
        payload = m.call_args.args[0]
        self.assertEqual(payload["recipients"], ["f@x.com"])
        self.assertEqual(payload["bcc_list"], ["b@x.com"])

    def test_feedback_email_without_list_sends_nothing(self):
        service = CNSEmailService.__new__(CNSEmailService)
        service.access_key = "k"
        with mock.patch.object(CNSEmailService, "_make_request") as m:
            result = service.send_feedback_notification(self._feedback())
        self.assertFalse(result["success"])
        m.assert_not_called()

    def test_security_alert_uses_general_list(self):
        from email_service.services.user_security_alert_service import UserSecurityAlertService

        EmailRecipientRule.objects.create(project=None, use_case=self.security, to_list=["sec@x.com"])
        svc = UserSecurityAlertService.__new__(UserSecurityAlertService)
        svc.email_service = CNSEmailService.__new__(CNSEmailService)
        svc.email_service.access_key = "k"
        user = SimpleNamespace(username="u", email="u@x.com")
        with mock.patch.object(CNSEmailService, "_make_request", return_value={"success": True}) as m:
            svc.send_unusual_activity_alert(user, "1.2.3.4", 90, "Pune")
        self.assertEqual(m.call_args.args[0]["recipients"], ["sec@x.com"])

    def test_admin_page_saves_general_list(self):
        admin = User.objects.create_superuser("g", "g@x.com", "pw")
        self.client.force_login(admin)
        with mock.patch("dashboard.services.rbacService.RBACService.can_access_project_url", return_value=True):
            url = "/mbmt/administration/email-recipients/"
            page = self.client.get(url, {"project": "general"})
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, "Feedback - New Submission")
            self.assertNotContains(page, "Battery Intervention - Created")
            resp = self.client.post(url, {
                "action": "save", "project": "general", "depot": "",
                f"to_{self.feedback.pk}": "f@x.com", f"enabled_{self.feedback.pk}": "on",
            })
            self.assertEqual(resp.status_code, 302)
        rule = EmailRecipientRule.objects.get(use_case=self.feedback)
        self.assertIsNone(rule.project)
        self.assertEqual(rule.to_list, ["f@x.com"])
        self.assertEqual(EmailRecipientRuleHistory.objects.get().project_name, "General")


class RuleUniqueIndexTests(TestCase):
    """The one-list-per-scope rules are partial indexes, so each project can have its own list for a use case."""

    def definitions(self):
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute("select indexname, indexdef from pg_indexes where tablename = 'email_service_emailrecipientrule'")
            indexes = dict(cur.fetchall())
            cur.execute("select conname from pg_constraint where conrelid = 'email_service_emailrecipientrule'::regclass and contype = 'u'")
            constraints = [r[0] for r in cur.fetchall()]
        return indexes, constraints

    def test_the_general_rule_index_is_partial_and_not_a_plain_constraint(self):
        indexes, constraints = self.definitions()
        self.assertIn("WHERE (project_id IS NULL)", indexes["uniq_email_rule_general_usecase"])
        self.assertNotIn("uniq_email_rule_general_usecase", constraints)

    def test_the_project_rule_index_is_partial(self):
        indexes, _ = self.definitions()
        self.assertIn("WHERE (project_id IS NOT NULL)", indexes["uniq_email_rule_project_depot_usecase"])

    def test_two_projects_can_each_have_a_list_for_the_same_use_case(self):
        from dashboard.models import Project
        from email_service.models import EmailRecipientRule, EmailUseCase

        use_case = EmailUseCase.objects.filter(is_project_scoped=True).first()
        a, b = Project.objects.create(name="RULEA", is_active=True), Project.objects.create(name="RULEB", is_active=True)
        for project in (a, b):
            EmailRecipientRule.objects.create(project=project, use_case=use_case, to_list=["x@transvolt.in"])
        self.assertEqual(EmailRecipientRule.objects.filter(use_case=use_case, project__in=[a, b]).count(), 2)

    def test_repair_sql_restores_the_declared_indexes_from_the_old_deferrable_constraint(self):
        from django.db import connection
        from email_service.migrations import __path__ as migration_path  # noqa: F401
        import importlib

        repair = importlib.import_module("email_service.migrations.0005_repair_rule_unique_indexes").REPAIR
        with connection.cursor() as cur:
            cur.execute("DROP INDEX uniq_email_rule_general_usecase")
            cur.execute("ALTER TABLE email_service_emailrecipientrule ADD CONSTRAINT uniq_email_rule_general_usecase "
                        "UNIQUE (use_case_id) DEFERRABLE INITIALLY DEFERRED")
            self.assertIn("uniq_email_rule_general_usecase", self.definitions()[1])      # the broken shape
            cur.execute(repair)
        indexes, constraints = self.definitions()
        self.assertIn("WHERE (project_id IS NULL)", indexes["uniq_email_rule_general_usecase"])
        self.assertNotIn("uniq_email_rule_general_usecase", constraints)
