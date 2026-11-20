"""Downloads: a failed or empty download says so, bad numbers stay out of the file, big exports are batched."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from alarms.views.over_and_under_voltage import generate_csv_download
from dashboard import vehicle_master_export as vme
from dashboard.export_safety import download_unavailable, safe_text


class DownloadUnavailableTests(SimpleTestCase):
    def test_a_failed_source_is_a_502_with_the_reason_and_no_rows_is_a_404(self):
        failed = download_unavailable('We could not load this data.')
        self.assertEqual((failed.status_code, failed.content.decode()), (502, 'We could not load this data.'))
        empty = download_unavailable(None)
        self.assertEqual(empty.status_code, 404)
        self.assertNotIn('Content-Disposition', empty)

    def test_nan_and_inf_readings_are_left_blank(self):
        resp = generate_csv_download([{'registration_number': 'MH40A1', 'voltage_min': float('nan'),
                                       'voltage_max': float('inf'), 'current_min': 0, 'current_max': '3.5'}],
                                     '2026-11-01', '2026-11-02')
        row = resp.content.decode('utf-8-sig').splitlines()[1].split(',')
        self.assertEqual(row[2:6], ['', '', '0.00', '3.50'])

    def test_user_typed_text_that_looks_like_a_formula_is_quoted(self):
        self.assertEqual(safe_text('=HYPERLINK("http://x")'), "'=HYPERLINK(\"http://x\")")
        self.assertEqual(safe_text('-2+3'), "'-2+3")
        self.assertEqual(safe_text('-5.0'), '-5.0')


class FakeQuerySet:
    def __init__(self, items):
        self.items, self.filtered = items, None
        self.fetches = []

    def values_list(self, *a, **k):
        return [i.pk for i in self.items]

    def prefetch_related(self, *a):
        return self

    def filter(self, pk__in):
        self.fetches.append(len(pk__in))
        return [i for i in self.items if i.pk in set(pk__in)]


class VehicleMasterBatchTests(SimpleTestCase):
    def test_vehicles_are_read_in_batches_in_order_and_capped_with_a_note(self):
        items = [SimpleNamespace(pk=n) for n in range(1, 1206)]
        qs = FakeQuerySet(items)
        batches, truncated = vme._batches(qs)
        got = [v.pk for b in batches for v in b]
        self.assertEqual(got, list(range(1, 1206)))
        self.assertFalse(truncated)
        self.assertEqual(qs.fetches, [500, 500, 205])
        with self.settings():
            old = vme.MAX_ROWS
            vme.MAX_ROWS = 600
            try:
                _, truncated = vme._batches(FakeQuerySet(items))
            finally:
                vme.MAX_ROWS = old
        self.assertTrue(truncated)
