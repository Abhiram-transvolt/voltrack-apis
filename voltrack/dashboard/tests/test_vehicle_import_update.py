"""Vehicle master import: existing vehicles are updated, not rejected as 'already exists'."""
import tablib
from django.test import TestCase

from dashboard.models import Vehicle
from dashboard.resources import VehicleResource


def _run(rows, headers=("registration_number", "depot", "battery_capacity")):
    ds = tablib.Dataset(*rows, headers=list(headers))
    return VehicleResource().import_data(ds, raise_errors=False, dry_run=False)


class VehicleImportUpdateTests(TestCase):
    def setUp(self):
        self.v = Vehicle.objects.create(
            registration_number="MH04LY1848", depot="Old", battery_capacity="100"
        )

    def test_exact_registration_updates(self):
        res = _run([("MH04LY1848", "New", "200")])
        self.assertFalse(res.has_errors())
        self.v.refresh_from_db()
        self.assertEqual((self.v.depot, self.v.battery_capacity), ("New", "200"))

    def test_spaced_and_lower_case_registration_updates_not_duplicates(self):
        res = _run([("  mh04ly1848 ", "New", "200")])
        self.assertFalse(res.has_errors(), [e.error for r in res.row_errors() for e in r[1]])
        self.assertEqual(Vehicle.objects.count(), 1)
        self.v.refresh_from_db()
        self.assertEqual(self.v.registration_number, "MH04LY1848")
        self.assertEqual(self.v.depot, "New")

    def test_id_column_from_another_environment_is_ignored(self):
        res = _run(
            [(9999, "MH04LY1848", "New", "200")],
            headers=("id", "registration_number", "depot", "battery_capacity"),
        )
        self.assertFalse(res.has_errors())
        self.assertEqual(Vehicle.objects.count(), 1)
        self.v.refresh_from_db()
        self.assertEqual(self.v.depot, "New")

    def test_new_registration_is_still_created(self):
        res = _run([("KA01AB0001", "D", "50")])
        self.assertFalse(res.has_errors())
        self.assertEqual(Vehicle.objects.count(), 2)
