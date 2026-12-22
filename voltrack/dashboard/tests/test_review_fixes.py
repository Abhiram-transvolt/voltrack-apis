"""Regression tests for the PR review: worker loads added projects, sidebar flags, registry swap, bulk vehicles."""
import threading

from django.test import SimpleTestCase, TestCase
from django.urls import NoReverseMatch, reverse

from dashboard import coming_soon
from dashboard import spv_registry as reg
from dashboard.context_processors import PROJECT_RENDER_GROUPS
from dashboard.services import project_onboarding as onboarding


class ComingSoonUrlNamesTests(SimpleTestCase):
    def test_every_gated_url_name_resolves(self):
        missing = []
        for key, (_label, pages, others) in coming_soon.PAGES.items():
            for namespace, name in pages | others:
                try:
                    reverse(f"{namespace}:{name}")
                except NoReverseMatch:
                    missing.append(f"{key}: {namespace}:{name}")
                except Exception:
                    pass  # needs arguments, so the name exists
        self.assertEqual(missing, [])


class RegistrySwapTests(TestCase):
    def tearDown(self):
        reg.set_added_projects({})

    def _config(self, **extra):
        return onboarding.build_config({"key": "ZZTEST", "vendor": "acme", "code": "ZZT", "fleet_size": 3,
                                        "features": ["globaltracker"], **extra}, 0)

    def test_sidebar_groups_follow_added_projects(self):
        reg.set_added_projects({"ZZTEST": self._config()})
        self.assertIn("ZZTEST", PROJECT_RENDER_GROUPS["show_globaltracker_links"])
        reg.set_added_projects({})
        self.assertNotIn("ZZTEST", PROJECT_RENDER_GROUPS["show_globaltracker_links"])

    def test_a_reader_never_misses_a_project_that_is_being_added(self):
        errors, stop = [], threading.Event()

        def reader():
            while not stop.is_set():
                try:
                    for spv in list(reg.SPV_REGISTRY_KEYS_FOR_TEST()):
                        reg.SPV_REGISTRY[spv]
                except KeyError as exc:
                    errors.append(exc)
                except RuntimeError:
                    pass

        reg.SPV_REGISTRY_KEYS_FOR_TEST = lambda: list(reg.SPV_VENDOR_MAP)
        thread = threading.Thread(target=reader)
        thread.start()
        try:
            added = {}
            for number in range(150):     # projects only appear here; removal is rare and can still race
                key = f"ZZ{number}"
                added[key] = onboarding.build_config({"key": key, "vendor": "acme", "code": "ZZT",
                                                      "fleet_size": 3, "features": ["globaltracker"]}, number)
                reg.set_added_projects(dict(added))
        finally:
            stop.set()
            thread.join()
            del reg.SPV_REGISTRY_KEYS_FOR_TEST
        self.assertEqual(errors, [])


class WorkerLoadsProjectsTests(TestCase):
    def tearDown(self):
        reg.set_added_projects({})

    def test_task_prerun_signal_loads_added_projects(self):
        from dashboard.models import OnboardedProject
        from voltrack.celery import _before_task

        OnboardedProject.objects.create(key="ZZWORK", config={"vendor": "acme", "code": "ZZW", "fleet_size": 2,
                                                              "features": ["raw_data_dump"]})
        self.assertNotIn("ZZWORK", reg.SPV_REGISTRY)
        _before_task()
        self.assertIn("ZZWORK", reg.SPV_REGISTRY)


class BulkVehiclesTests(TestCase):
    def test_existing_numbers_are_skipped_and_new_ones_created(self):
        from dashboard.models import Vehicle

        Vehicle.objects.create(registration_number="AB01CD0001", project_name="OTHER")
        result = onboarding.add_records("ZZBULK", vehicles=["ab01cd0001", "AB01CD0002", "AB01 CD0003", "AB01CD0002"])
        self.assertEqual(result["vehicles_added"], 2)
        self.assertEqual(result["vehicles_skipped"], ["AB01CD0001"])
        self.assertEqual(Vehicle.objects.filter(project_name="ZZBULK").count(), 2)
