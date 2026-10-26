import re

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings

from dashboard.models import Notification

ISOLATED_CACHE = override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "notif-dismiss-tests"}}
)


@ISOLATED_CACHE
class DismissNotificationTests(TestCase):
    """A file notification is taken off the list once its file has been downloaded."""

    def setUp(self):
        self.user = User.objects.create_user(username="notif-owner", password="x")
        self.other = User.objects.create_user(username="notif-other", password="x")
        self.client = Client()
        self.client.force_login(self.user)
        self.mine = Notification.objects.create(user=self.user, title="Your report is ready", message="m",
                                                notification_type="success", link="/x/?job=1")
        self.also_mine = Notification.objects.create(user=self.user, title="Other", message="m")
        self.theirs = Notification.objects.create(user=self.other, title="Theirs", message="m")

    def url(self, notification):
        return f"/api/notifications/{notification.id}/dismiss/"

    def test_dismissing_removes_only_that_notification(self):
        resp = self.client.post(self.url(self.mine), follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"success": True, "deleted": 1})
        self.assertFalse(Notification.objects.filter(pk=self.mine.pk).exists())
        self.assertTrue(Notification.objects.filter(pk=self.also_mine.pk).exists())

    def test_nobody_can_dismiss_someone_elses_notification(self):
        resp = self.client.post(self.url(self.theirs), follow=True)
        self.assertEqual(resp.json()["deleted"], 0)
        self.assertTrue(Notification.objects.filter(pk=self.theirs.pk).exists())

    def test_dismissing_twice_is_harmless(self):
        self.client.post(self.url(self.mine), follow=True)
        self.assertEqual(self.client.post(self.url(self.mine), follow=True).json()["deleted"], 0)

    def test_get_is_not_allowed(self):
        self.assertEqual(self.client.get(self.url(self.mine), follow=True).status_code, 405)
        self.assertTrue(Notification.objects.filter(pk=self.mine.pk).exists())

    def test_report_file_notifications_are_offered_as_downloads(self):
        links = {
            "/reports/battery-intervention/exports/download/?job=1": "download",
            "/vehicle/alerts/api/export/download/?job=2": "download",       # the DTC Alerts day-wise report
            "/raw-data-dump/?export=3": "",
            "/vehicle/alerts/": "",
        }
        Notification.objects.filter(user=self.user).delete()
        for link in links:
            Notification.objects.create(user=self.user, title=link, message="m", link=link)
        resp = self.client.get("/api/notifications/", follow=True)
        actions = {n["title"]: n["action"] for n in resp.json()["notifications"]}
        self.assertEqual(actions, links)

    def test_the_bell_only_removes_a_notification_once_the_file_has_downloaded(self):
        from django.template.loader import get_template

        source = get_template("dashboard/base/navbar.html").template.source
        fetch_at = source.index("fetch(link.href")
        dismiss_at = source.index("api_dismiss_notification", fetch_at)
        self.assertLess(fetch_at, dismiss_at)                 # the file is fetched first, then dismissed
        self.assertIn("if (!resp.ok) throw", source)          # a failed download leaves the notification

    def test_the_bell_script_removes_a_notification_after_its_file_is_downloaded(self):
        from django.template.loader import get_template

        source = get_template("dashboard/base/navbar.html").template.source
        self.assertIn("{% url 'dashboard:api_dismiss_notification' 0 %}", source)
        self.assertIn("closest('a[download]')", source)
