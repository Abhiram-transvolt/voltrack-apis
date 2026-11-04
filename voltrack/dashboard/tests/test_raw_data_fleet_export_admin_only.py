"""Entire-fleet 90-day raw data exports are admin-only; everyone else exports single vehicles."""
import importlib
import json
from unittest import mock

from django.test import RequestFactory, SimpleTestCase

# dashboard.views re-exports a function named raw_data_dump, which shadows the module of the same
# name, so import the module explicitly.
view = importlib.import_module("dashboard.views.raw_data_dump")


class _User:
    is_authenticated = True
    is_active = True
    pk = 1
    username = "tester"

    def __init__(self, superuser):
        self.is_superuser = superuser
        self.is_staff = True  # staff alone must NOT unlock fleet exports


def _post(user, data):
    request = RequestFactory().post("/raw-data-dump/export/start/", data)
    request.user = user
    request.session = {"selected_project": "NAGPUR"}
    return request


def _start(user, data):
    # The cooldown and quota checks read the database (not what is under test here), so stub them out.
    with mock.patch.object(view, "_cooldown_response", return_value=None),             mock.patch.object(view, "_limit_response", return_value=None):
        return view.raw_data_export_start(_post(user, data))


class FleetExportAdminOnlyTests(SimpleTestCase):
    def test_only_superusers_may_export_the_entire_fleet(self):
        self.assertTrue(view._can_fleet_export(_User(superuser=True)))
        self.assertFalse(view._can_fleet_export(_User(superuser=False)))

    def test_normal_user_asking_for_fleet_is_refused(self):
        response = _start(_User(False), {"scope": "fleet"})
        self.assertEqual(response.status_code, 403)
        body = json.loads(response.content)
        self.assertFalse(body["success"])
        self.assertIn("admin-only", body["errors"][0])

    def test_missing_scope_defaults_to_vehicle_for_normal_users(self):
        # No scope posted: must not be treated as a fleet request (so not refused as admin-only);
        # it fails later on the missing registration number instead.
        response = _start(_User(False), {})
        self.assertNotEqual(response.status_code, 403)
        errors = " ".join(json.loads(response.content).get("errors", []))
        self.assertIn("registration_number is required", errors)
