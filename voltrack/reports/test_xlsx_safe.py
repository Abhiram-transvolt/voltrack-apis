from django.test import SimpleTestCase
from openpyxl import Workbook

from reports.xlsx_safe import append_row


class AppendRowTests(SimpleTestCase):
    def test_text_starting_with_equals_stays_text(self):
        ws = Workbook().active
        append_row(ws, ['=HYPERLINK("http://x","go")', 'plain', 5])
        first, second, third = ws[1]
        self.assertEqual(first.value, '=HYPERLINK("http://x","go")')
        self.assertEqual(first.data_type, 's')
        self.assertEqual((second.value, second.data_type), ('plain', 's'))
        self.assertEqual((third.value, third.data_type), (5, 'n'))

    def test_only_the_appended_row_is_touched(self):
        ws = Workbook().active
        ws['A1'] = '=1+1'                      # a deliberate formula written separately stays a formula
        append_row(ws, ['=2+2'])
        self.assertEqual(ws['A1'].data_type, 'f')
        self.assertEqual(ws['A2'].data_type, 's')
