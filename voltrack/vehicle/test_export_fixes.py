"""Downloads and the QR badge: BFI-2426/2427/2433/2434/2436/2437/2438/2439/2440.

The views are called directly (no middleware), so these tests cover what each download contains.
"""
import csv
import importlib
import io
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from dashboard.models import Vehicle
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog

# By module path: several packages re-export a view with the same name as its module, so
# ``from pkg import name`` would give the view function instead of the module.
over_under = importlib.import_module('alarms.views.over_and_under_voltage')
intervention_views = importlib.import_module('vehicle.views.battery_intervention_logs')
motor_fleet = importlib.import_module('vehicle.views.vehicle_fleet_high_motor_temperature')
min_max = importlib.import_module('vehicle.views.vehicle_min_max_voltage')

APP_ROOT = Path(__file__).resolve().parent.parent


class _User:
    is_authenticated = True
    is_active = True
    pk = 1


def call(view, query=None, project='ULTRATECH', **kwargs):
    request = RequestFactory().get('/x/', query or {})
    request.user = _User()
    request.session = {'selected_project': project}
    return view(request, **kwargs)


def rows_of(response):
    """The CSV in the response as a list of rows. The BOM must be there (Excel reads UTF-8 with it)."""
    text = response.content.decode('utf-8')
    assert text.startswith('\uFEFF'), 'the file needs a UTF-8 BOM so Excel shows °C correctly'
    return list(csv.reader(io.StringIO(text.lstrip('\uFEFF'))))


def api_response(rows):
    resp = mock.Mock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {'data': rows, 'pagination': {}}
    return resp


class BatteryRangeReportTests(SimpleTestCase):
    """BFI-2427: the Battery Range Report download has no Avg Temp Min / Max columns."""

    def test_the_download_has_no_temperature_columns(self):
        api_rows = [{
            'dt': '2026-11-18', 'registration_number': 'MH05FJ6569', 'spv': 'ULTRATECH', 'vendor': 'intangles',
            'avg_voltage_min': 600.0, 'avg_voltage_max': 650.0, 'avg_cell_volt_min': 3.1, 'avg_cell_volt_max': 3.3,
            'avg_temp_min': 25.0, 'avg_temp_max': 31.0,
        }]
        with mock.patch.object(min_max, '_fetch_all_pages', return_value=api_rows):
            resp = call(min_max.vehicle_min_max_voltage,
                        {'start_date': '2026-11-18', 'end_date': '2026-11-18', 'export_csv': '1'})
        table = list(csv.reader(io.StringIO(resp.content.decode('utf-8'))))
        header = table[0]
        self.assertFalse([h for h in header if 'Temp' in h], header)
        self.assertEqual(header[-2:], ['Avg Cell Volt Min (V)', 'Avg Cell Volt Max (V)'])
        self.assertEqual(len(table[1]), len(header))            # every row lines up with the header
        self.assertEqual(table[1][1], 'MH05FJ6569')


class MotorFleetDownloadTests(SimpleTestCase):
    """BFI-2436: Fleet High Motor Temperature can be downloaded."""

    ROWS = [
        {'registration_number': 'mh05fj6569', 'spv': 'ULTRATECH', 'dt': '2026-11-18',
         'max_motor_temperature': 104.26, 'motor_power': 55.5, 'motor_torque': 310.0},
        {'registration_number': 'MH05FJ6569', 'spv': 'ULTRATECH', 'dt': '2026-11-18',
         'max_motor_temperature': 90.0, 'motor_power': 70.0, 'motor_torque': None},
        {'registration_number': '=CMD()', 'spv': 'ULTRATECH', 'dt': '2026-11-18',
         'max_motor_temperature': 82.0},
        {'registration_number': 'MH01NOTEMP', 'spv': 'ULTRATECH', 'dt': '2026-11-18',
         'max_motor_temperature': None},
    ]

    def download(self, **query):
        with mock.patch.object(motor_fleet.requests, 'get', return_value=api_response([dict(r) for r in self.ROWS])):
            return call(motor_fleet.vehicle_fleet_high_motor_temperature,
                        {'date': '2026-11-18', 'export_csv': '1', **query})

    def test_one_row_per_vehicle_hottest_first_with_peaks(self):
        resp = self.download()
        self.assertEqual(resp['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('fleet_high_motor_temp_ULTRATECH_2026-11-18.csv', resp['Content-Disposition'])
        table = rows_of(resp)
        self.assertEqual(table[0], ['Registration', 'SPV', 'Vendor', 'Date', 'Max Motor Temp (°C)',
                                    'Max Motor Power (kW)', 'Max Motor Torque (Nm)', 'Severity'])
        self.assertEqual([r[0] for r in table[1:]], ["MH05FJ6569", "'=CMD()"])     # no-temperature vehicle left out
        first = table[1]
        self.assertEqual(first[4:], ['104.3', '70.0', '310.0', 'Critical'])        # peaks across the day's rows
        self.assertEqual(table[2][5:7], ['', ''])                                  # no power / torque: blank, not 0

    def test_text_that_looks_like_a_formula_stays_text(self):
        self.assertIn("'=CMD()", [r[0] for r in rows_of(self.download())])

    def test_the_page_has_a_download_button_that_keeps_the_date(self):
        template = (APP_ROOT / 'vehicle/templates/vehicle/vehicle_fleet_high_motor_temperature.html').read_text('utf-8')
        self.assertIn('export_csv=1', template)
        self.assertIn('?date={{ date_filter|urlencode }}', template)


class InterventionLogDownloadTests(TestCase):
    """BFI-2434: the download holds the rows the table shows: its date range and filters."""

    def setUp(self):
        self.today = timezone.localdate()

    def log(self, days_ago, vehicle, **extra):
        return BatteryInterventionLog.objects.create(
            issue_reported_date=self.today - timedelta(days=days_ago), vehicle_number=vehicle,
            severity=extra.pop('severity', 'high'), depot='ULTRATECH', alarm_type='bms_fault', issue='x', **extra)

    def download(self, **query):
        resp = call(intervention_views.battery_intervention_logs_download_csv, query)
        return [r[2] for r in list(csv.reader(io.StringIO(resp.content.decode('utf-8'))))[1:]]   # Vehicle column

    def test_only_the_selected_date_range_is_downloaded(self):
        self.log(0, 'NEW1')
        self.log(5, 'MID1')
        self.log(40, 'OLD1')
        got = self.download(date_from=(self.today - timedelta(days=6)).isoformat(), date_to=self.today.isoformat())
        self.assertEqual(sorted(got), ['MID1', 'NEW1'])

    def test_a_single_day_range_is_inclusive_at_both_ends(self):
        self.log(3, 'DAY1')
        self.log(4, 'DAY2')
        day = (self.today - timedelta(days=3)).isoformat()
        self.assertEqual(self.download(date_from=day, date_to=day), ['DAY1'])

    def test_overdue_and_severity_filters_apply(self):
        self.log(10, 'LATE', target_closure_date=self.today - timedelta(days=2))
        self.log(10, 'FINE', target_closure_date=self.today + timedelta(days=9))
        self.log(10, 'CRIT', severity='critical', target_closure_date=self.today + timedelta(days=9))
        self.assertEqual(self.download(overdue='1'), ['LATE'])
        self.assertEqual(self.download(severity='critical'), ['CRIT'])

    def test_a_bad_date_is_ignored_instead_of_failing(self):
        self.log(1, 'ANY1')
        self.assertEqual(self.download(date_from='not-a-date'), ['ANY1'])

    def test_the_page_link_carries_the_applied_filters(self):
        template = (APP_ROOT / 'vehicle/templates/vehicle/battery_intervention_logs.html').read_text('utf-8')
        self.assertIn("battery_intervention_logs_download_csv' %}{% if query_string %}?{{ query_string }}", template)


class VehicleMasterDownloadTests(TestCase):
    """BFI-2433: both Vehicle Master pages can be downloaded, in full."""

    def setUp(self):
        for n in range(25):                                  # more than the 20 a page shows
            Vehicle.objects.create(registration_number=f'MH05AA{n:04d}', project_name='ULTRATECH',
                                   depot='Depot A', battery_type='NMC')
        Vehicle.objects.create(registration_number='MH40ZZ0001', project_name='NAGPUR', depot='Depot B',
                               vehicle_type='=HYPERLINK("x")')

    def test_all_depots_downloads_every_vehicle_not_one_page(self):
        from vehicle.views.masters.vehicle_masters import vehicle_master
        resp = call(vehicle_master, {'export': 'csv'})
        table = rows_of(resp)
        self.assertEqual(len(table) - 1, 26)
        self.assertEqual(table[0][:5], ['Registration Number', 'Project', 'Company', 'Location', 'Depot'])
        self.assertTrue(all(len(r) == len(table[0]) for r in table))
        hostile = [r for r in table if r[0] == 'MH40ZZ0001'][0]
        self.assertTrue(hostile[table[0].index('Vehicle Type')].startswith("'="))      # never a formula

    def test_all_depots_download_follows_the_search(self):
        from vehicle.views.masters.vehicle_masters import vehicle_master
        table = rows_of(call(vehicle_master, {'export': 'csv', 'q': 'NAGPUR'}))
        self.assertEqual([r[0] for r in table[1:]], ['MH40ZZ0001'])

    def test_depot_wise_downloads_only_the_selected_project(self):
        from dashboard.views.vehicleMaster.vehicles import vehicle_list
        resp = call(vehicle_list, {'export': 'csv'}, project='ULTRATECH')
        table = rows_of(resp)
        self.assertEqual(len(table) - 1, 25)
        self.assertTrue(all(r[1].upper() == 'ULTRATECH' for r in table[1:]))
        self.assertIn('vehicle_master_ULTRATECH_', resp['Content-Disposition'])

    def test_both_pages_have_a_download_button(self):
        for name in ('dashboard/templates/dashboard/vehicle_master/vehicle_list.html',
                     'vehicle/templates/vehicle/masters/vehicle_masters.html'):
            self.assertIn('export=csv', (APP_ROOT / name).read_text('utf-8'), name)


class OverUnderVoltageDownloadTests(SimpleTestCase):
    """BFI-2440: the download holds every record in the range, not the 50 on the current page."""

    @staticmethod
    def records(n_over=70, n_under=5):
        rows = [{'registration_number': f'OV{n:03d}', 'voltage_min': 650, 'voltage_max': 720 + n, 'dt': '2026-11-18',
                 'current_min': -10, 'current_max': 0} for n in range(n_over)]
        rows += [{'registration_number': f'UN{n:03d}', 'voltage_min': 500 + n, 'voltage_max': 650, 'dt': '2026-11-18',
                  'current_min': '-5.5', 'current_max': '2'} for n in range(n_under)]
        rows.append({'registration_number': 'NORMAL', 'voltage_min': 650, 'voltage_max': 660, 'dt': '2026-11-18'})
        return rows

    def download(self, **query):
        with mock.patch.object(over_under, 'fetch_over_and_under_voltage_data',
                               return_value={'data': self.records(), 'pagination': {}}):
            return call(over_under.over_and_under_voltage,
                        {'start_date': '2026-11-18', 'end_date': '2026-11-18', 'download_csv': '1', **query})

    def test_every_over_and_under_record_is_in_the_file(self):
        table = rows_of(self.download())
        self.assertEqual(len(table) - 1, 75)                       # 70 + 5, the normal reading left out
        self.assertEqual(table[0][:2], ['Vehicle', 'Status'])
        self.assertNotIn('NORMAL', [r[0] for r in table])

    def test_the_status_filter_narrows_the_file(self):
        self.assertEqual(len(rows_of(self.download(status='under'))) - 1, 5)
        over = rows_of(self.download(status='over'))
        self.assertEqual(len(over) - 1, 70)
        self.assertEqual({r[1] for r in over[1:]}, {'Over Voltage'})

    def test_values_are_formatted_and_zero_is_kept(self):
        table = rows_of(self.download(status='under'))
        first = table[1]
        self.assertEqual(first[2:6], ['500.00', '650.00', '-5.50', '2.00'])           # numeric strings are fine too
        over_first = [r for r in rows_of(self.download(status='over')) if r[0] == 'OV000'][0]
        self.assertEqual(over_first[5], '0.00')                                       # a reading of 0 is not blank

    def test_the_button_uses_the_server_export(self):
        template = (APP_ROOT / 'alarms/templates/alarms/over_and_under_voltage.html').read_text('utf-8')
        self.assertIn("params.set('download_csv', '1')", template)
        self.assertNotIn("querySelectorAll('tbody tr')", template.split('function downloadTableAsCSV')[1].split('}')[0])


class ChartCsvTemplateTests(SimpleTestCase):
    """BFI-2426/2437/2438: a gap in a chart series must not put its timestamp in a data column."""

    FILES = ('battery/templates/battery/battery_temp_vs_soc.html',
             'vehicle/templates/vehicle/vehicle_motor_temp_vs_time.html')

    def test_a_gap_stays_empty_instead_of_falling_back_to_the_timestamp(self):
        for name in self.FILES:
            text = (APP_ROOT / name).read_text('utf-8')
            body = text.split('function _chartValueForCsv')[1].split('function ')[0]
            self.assertNotIn('entry.x', body, name)        # the old fallback that returned the date
            self.assertIn('entry.y', body, name)

    def test_the_csv_is_utf8_with_a_bom_so_excel_reads_the_headers(self):
        for name in self.FILES:
            self.assertIn("new Blob(['\\uFEFF' + csv]", (APP_ROOT / name).read_text('utf-8'), name)

    def test_the_motor_csv_has_a_timestamp_column_not_x(self):
        text = (APP_ROOT / self.FILES[1]).read_text('utf-8')
        self.assertIn("['Timestamp', ...datasets", text)
        self.assertNotIn("['x', ...datasets", text)


class HighTempQrTests(SimpleTestCase):
    """BFI-2439: the plot starts below the QR badge."""

    def test_the_plot_leaves_room_for_the_badge(self):
        text = (APP_ROOT / 'alarms/templates/alarms/high_temperature_alarms.html').read_text('utf-8')
        self.assertEqual(text.count('t: HIGH_TEMP_CHART_TOP_MARGIN'), 2)    # both chart layouts
        self.assertNotIn('t: 50,', text)
        # Badge: 20px layer inset + 10px pad, 34px minimum size, 4px border: it ends at 68px; the margin is 76px.
        self.assertIn('HIGH_TEMP_CHART_TOP_MARGIN = 20 + 10 + 34 + 4 + 8', text)
