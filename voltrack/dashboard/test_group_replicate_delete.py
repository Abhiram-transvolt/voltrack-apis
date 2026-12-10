from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from dashboard.models import GroupAccess, Page, Project, UserProfile
from dashboard.rbac_pages import PAGE_CODE_BY_VIEW


def _url(name, group_id):
    # Project-prefixed, as the app serves it (unprefixed paths get a 307).
    return "/ultratech" + reverse(f"dashboard:{name}", args=[group_id])


class GroupReplicateDeleteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("adm", password="x", is_staff=True, is_superuser=True)
        cls.plain = User.objects.create_user("plain", password="x")
        cls.group = Group.objects.create(name="Ops")
        cls.access = GroupAccess.objects.create(group=cls.group, access={"k": 1})
        cls.project = Project.objects.create(name="Alpha", is_active=True)
        cls.access.projects.add(cls.project)

        # Administration pages need the group grant on top of is_superuser.
        admin_group = Group.objects.create(name="Admins")
        admin_access = GroupAccess.objects.create(group=admin_group)
        admin_access.pages.add(Page.objects.get_or_create(code="2004", defaults={"name": "Manage Group Access"})[0])
        admin_access.projects.add(Project.objects.get_or_create(name="ultratech", defaults={"is_active": True})[0])
        UserProfile.objects.filter(user=cls.admin).update(group=admin_group)

    def setUp(self):
        self.client.force_login(self.admin)

    def test_routes_are_rbac_mapped(self):
        self.assertEqual(PAGE_CODE_BY_VIEW[("dashboard", "duplicate_group")], "2004")
        self.assertEqual(PAGE_CODE_BY_VIEW[("dashboard", "delete_group")], "2004")

    def test_duplicate_copies_access_but_not_users(self):
        member = User.objects.create_user("m", password="x")
        UserProfile.objects.filter(user=member).update(group=self.group)
        r = self.client.post(_url("duplicate_group", self.group.id), {"name": "Ops 2"})
        self.assertEqual(r.status_code, 200)
        new = Group.objects.get(name="Ops 2")
        na = GroupAccess.objects.get(group=new)
        self.assertEqual(list(na.projects.all()), [self.project])
        self.assertEqual(na.access, {"k": 1})
        self.assertFalse(UserProfile.objects.filter(group=new).exists())
        self.assertTrue(Group.objects.filter(pk=self.group.pk).exists())

    def test_duplicate_default_name_and_conflicts(self):
        url = _url("duplicate_group", self.group.id)
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertTrue(Group.objects.filter(name="Ops (Copy)").exists())
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertTrue(Group.objects.filter(name="Ops (Copy 2)").exists())
        r = self.client.post(url, {"name": "ops"})
        self.assertEqual(r.status_code, 400)

    def test_delete_unassigns_users_and_removes_group(self):
        member = User.objects.create_user("m", password="x")
        UserProfile.objects.filter(user=member).update(group=self.group)
        r = self.client.post(_url("delete_group", self.group.id))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Group.objects.filter(pk=self.group.pk).exists())
        self.assertFalse(GroupAccess.objects.filter(pk=self.access.pk).exists())
        member.profile.refresh_from_db()
        self.assertIsNone(member.profile.group)
        self.assertTrue(User.objects.filter(pk=member.pk, is_active=True).exists())
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())

    def test_delete_clears_members_cached_access_immediately(self):
        from django.core.cache import cache
        member = User.objects.create_user("m2", password="x")
        UserProfile.objects.filter(user=member).update(group=self.group)
        keys = [f"rbac:access:{member.id}", f"rbac:ctx:{member.id}"]
        for k in keys:
            cache.set(k, "stale", 300)
        self.assertEqual(self.client.post(_url("delete_group", self.group.id)).status_code, 200)
        for k in keys:
            self.assertIsNone(cache.get(k))

    def test_non_admins_and_get_requests_are_refused(self):
        self.client.force_login(self.plain)
        for name in ("duplicate_group", "delete_group"):
            r = self.client.post(_url(name, self.group.id))
            self.assertNotEqual(r.status_code, 200)
        self.assertTrue(Group.objects.filter(pk=self.group.pk).exists())
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(_url("delete_group", self.group.id)).status_code, 405)
        self.assertTrue(Group.objects.filter(pk=self.group.pk).exists())

    def test_missing_group_is_404(self):
        self.assertEqual(self.client.post(_url("delete_group", 99999)).status_code, 404)

    def test_page_renders_three_dots_menu_and_modals(self):
        r = self.client.get("/ultratech/administration/manage-group-access/")
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('class="group-menu-btn', html)
        self.assertIn('id="groupMenu"', html)
        self.assertIn('id="deleteModal"', html)
        self.assertIn(reverse("dashboard:delete_group", args=[0]), html)
        import os
        if os.environ.get("DUMP_GROUP_PAGE"):
            open(os.environ["DUMP_GROUP_PAGE"], "w", encoding="utf-8").write(html)
