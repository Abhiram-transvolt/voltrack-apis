"""
The 24 Hrs Live Data .xlsx now styles its header row (dark fill, bold white
text) so it stands out from the data, and turns on Excel's autofilter by
default so a reader can filter/sort immediately without enabling it
themselves.
"""

from __future__ import annotations

from io import BytesIO

from django.test import TestCase
from openpyxl import load_workbook

from dashboard.services import raw_live_data_service as rls


class MultiSheetWorkbookFormattingTests(TestCase):
    def setUp(self):
        specs = [
            ("Geolocation", [{"registration_number": "MH12AB1234", "latitude": "18.5"}],
             ["registration_number", "latitude"]),
            ("BMS", [{"registration_number": "MH12AB1234", "a_max_cell_volt": "55"}],
             ["registration_number", "a_max_cell_volt"]),
        ]
        self.wb = load_workbook(BytesIO(rls.build_multi_sheet_workbook(specs)))

    def test_header_row_is_bold_with_light_text_on_a_dark_fill(self):
        for sheet_name in ("Geolocation", "BMS"):
            ws = self.wb[sheet_name]
            for cell in next(ws.iter_rows(max_row=1)):
                self.assertTrue(cell.font.bold, f"{sheet_name}!{cell.coordinate} header not bold")
                self.assertEqual(cell.font.color.rgb[-6:], "FFFFFF")
                self.assertEqual(cell.fill.fgColor.rgb[-6:], "1F2937")

    def test_data_rows_are_not_styled_like_the_header(self):
        ws = self.wb["Geolocation"]
        data_cell = list(ws.iter_rows(min_row=2, max_row=2))[0][0]
        self.assertFalse(data_cell.font.bold)

    def test_autofilter_covers_the_full_sheet(self):
        self.assertEqual(self.wb["Geolocation"].auto_filter.ref, "A1:B2")
        self.assertEqual(self.wb["BMS"].auto_filter.ref, "A1:B2")

    def test_autofilter_still_set_with_zero_data_rows(self):
        wb = load_workbook(BytesIO(
            rls.build_multi_sheet_workbook([("Empty", [], ["registration_number"])])
        ))
        # A one-cell range: XlsxWriter writes it as "A1", which Excel treats the same as "A1:A1".
        self.assertIn(wb["Empty"].auto_filter.ref, ("A1", "A1:A1"))
