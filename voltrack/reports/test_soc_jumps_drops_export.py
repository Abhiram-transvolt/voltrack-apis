"""SOC Jumps & Drops download: every event for the filters, with one heading per column."""
import csv
import importlib
import io
from unittest import mock

from django.test import RequestFactory, SimpleTestCase

from dashboard import rbac_pages

# reports.views re-exports a function named like the module, which shadows it.
view = importlib.import_module('reports.views.soc_jumps_drops_report')


class _User:
    is_authenticated = True
    is_active = True
    pk = 1


def event(reg, kind='drop', change='-15.0', **extra):
    return {'registration_number': reg, 'event_type': kind, 'soc_before': '80.0', 'soc_after': '65.0',
            'soc_change': change, 'rate_per_minute': '0.5', 'time_before': '2026-11-05T10:00:00.123+05:30',
            'time_after': '2026-11-05T10:30:00+05:30', 'time_delta_seconds': 1800, 'spv': 'ULTRATECH',
            'vendor': 'intangles', 'source': 'x', 'gps_time_before': 'x', 'gps_time_after': 'x', **extra}


def pages(*batches):
    """Fake API: each batch is one page, linked by cursor."""
    out = []
    for i, rows in enumerate(batches):
        last = i == len(batches) - 1
        out.append({'data': rows, 'pagination': {'has_next': not last, 'next_cursor': None if last else f'c{i + 1}'}})
    return out


def download(query=None, api=None, project='ULTRATECH'):
    request = RequestFactory().get('/reports/soc-jumps-drops/export/', query or {})
    request.user = _User()
    request.session = {'selected_project': project}
    with mock.patch.object(view, 'fetch_soc_jumps_and_drops', side_effect=api) as fetch:
        response = view.soc_jumps_drops_export(request)
    return response, fetch


def table(response):
    text = response.content.decode('utf-8-sig')
    return list(csv.reader(io.StringIO(text)))


class ExportTests(SimpleTestCase):
    def test_every_page_of_the_api_is_in_the_file_not_just_one(self):
        response, fetch = download(api=pages([event('MH01'), event('MH02')], [event('MH03')]))
        rows = table(response)
        self.assertEqual(len(rows) - 1, 3)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(fetch.call_args_list[1].kwargs['cursor'], 'c1')

    def test_one_heading_per_column_and_spv_holds_the_spv_not_a_date(self):
        response, _ = download(api=pages([event('MH01')]))
        header, row = table(response)
        self.assertEqual(header, ['Vehicle', 'Event Type', 'SOC Before (%)', 'SOC After (%)', 'Change (%)',
                                  'Rate (%/min)', 'Time Before', 'Time After', 'Time Delta (sec)', 'SPV'])
        self.assertEqual(len(row), len(header))
        record = dict(zip(header, row))
        self.assertEqual(record['SPV'], 'ULTRATECH')
        self.assertEqual(record['Vehicle'], 'MH01')
        self.assertEqual(record['Event Type'], 'DROP')
        self.assertEqual(record['Time Before'], '2026-11-05T10:00:00+05:30')    # milliseconds trimmed, as on the page
        self.assertEqual(record['Time After'], '2026-11-05T10:30:00+05:30')
        self.assertEqual(record['Time Delta (sec)'], '1800')

    def test_a_missing_spv_falls_back_to_the_project(self):
        response, _ = download(api=pages([event('MH01', spv=None)]), project='NAGPUR')
        header, row = table(response)
        self.assertEqual(dict(zip(header, row))['SPV'], 'NAGPUR')

    def test_biggest_change_first_like_the_page_and_negatives_stay_numbers(self):
        response, _ = download(api=pages([event('MH01', change='-5.0'), event('MH02', 'jump', change='+25.0'),
                                          event('MH03', change='-15.0')]))
        rows = table(response)[1:]
        self.assertEqual([r[0] for r in rows], ['MH02', 'MH01', 'MH03'])
        self.assertEqual(rows[1][4], '-5.0')                 # not turned into text with a quote

    def test_the_vehicle_search_and_the_page_search_box_narrow_the_file(self):
        batch = [event('MH01AA1111'), event('MH02BB2222'), event('MH01CC3333', 'jump', change='20')]
        response, _ = download({'vehicle_search': 'mh01'}, api=pages(batch))
        self.assertEqual([r[0] for r in table(response)[1:]], ['MH01CC3333', 'MH01AA1111'])
        response, _ = download({'q': 'jump'}, api=pages(batch))
        self.assertEqual([r[0] for r in table(response)[1:]], ['MH01CC3333'])

    def test_the_dates_and_project_are_sent_to_the_api_and_named_in_the_file(self):
        response, fetch = download({'start_date': '2026-11-01', 'end_date': '2026-11-05'},
                                   api=pages([event('MH01')]), project='ULTRATECH')
        self.assertEqual(fetch.call_args.kwargs['start_date'], '2026-11-01')
        self.assertEqual(fetch.call_args.kwargs['end_date'], '2026-11-05')
        self.assertEqual(fetch.call_args.kwargs['spv'], 'ULTRATECH')
        self.assertEqual(fetch.call_args.kwargs['vendor'], 'intangles')
        self.assertIn('filename="soc_jumps_drops_ULTRATECH_2026-11-01_to_2026-11-05.csv"',
                      response['Content-Disposition'])
        self.assertTrue(response['Content-Type'].startswith('text/csv'))
        self.assertTrue(response.content.startswith(b'\xef\xbb\xbf'))        # BOM, so Excel reads UTF-8

    def test_text_from_the_api_never_becomes_a_formula(self):
        response, _ = download(api=pages([event('=HYPERLINK("http://x","y")')]))
        self.assertEqual(table(response)[1][0], '\'=HYPERLINK("http://x","y")')

    def test_an_api_that_gives_nothing_is_a_plain_error_not_an_empty_file(self):
        response, _ = download(api=[None])
        self.assertEqual(response.status_code, 502)
        self.assertIn("couldn't prepare the download", response.content.decode())

    def test_an_api_that_raises_is_a_plain_error_too(self):
        response, _ = download(api=RuntimeError('boom'))
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('boom', response.content.decode())

    def test_a_range_with_no_events_is_a_file_with_just_headings(self):
        response, _ = download(api=pages([]))
        self.assertEqual(len(table(response)), 1)


class SafetyTests(SimpleTestCase):
    def test_a_page_that_fails_after_the_first_is_an_error_not_a_shorter_file(self):
        first = pages([event('MH01')], [event('MH02')])[0]            # says has_next
        response, _ = download(api=[first, None])
        self.assertEqual(response.status_code, 502)

    def test_text_starting_with_minus_tab_or_cr_is_quoted_but_numbers_are_not(self):
        from dashboard.export_safety import safe_text
        for text in ('-cmd|x', chr(9) + 'x', chr(13) + 'x', '=1+1', '+SUM(1)', '@x'):
            self.assertEqual(safe_text(text), "'" + text)
        for plain in ('-5.0', '+25', 3, -2.5, 'MH01'):
            self.assertEqual(safe_text(plain), plain)

    def test_bad_or_huge_date_ranges_are_refused_before_calling_the_api(self):
        for query in ({'start_date': 'nope'}, {'start_date': '2026-11-05', 'end_date': '2026-11-01'},
                      {'start_date': '2026-01-01', 'end_date': '2026-11-01'}):
            response, fetch = download(query, api=pages([event('MH01')]))
            self.assertEqual(response.status_code, 400, query)
            fetch.assert_not_called()


class PageWiringTests(SimpleTestCase):
    def test_the_page_gets_a_project_prefixed_download_url(self):
        request = RequestFactory().get('/ultratech/reports/soc-jumps-drops/')
        request.user = _User()
        request.session = {'selected_project': 'NAGPUR'}
        with mock.patch.object(view, 'fetch_soc_jumps_and_drops', side_effect=pages([event('MH01')])), \
                mock.patch.object(view, 'render') as render:
            view.soc_jumps_drops_report(request)
        context = render.call_args.args[2]
        self.assertEqual(context['export_url'], '/nagpur/reports/soc-jumps-drops/export/')

    def test_the_download_is_covered_by_the_reports_page_permission(self):
        self.assertEqual(rbac_pages.PAGE_CODE_BY_VIEW[('reports', 'soc_jumps_drops_export')],
                         rbac_pages.PAGE_CODE_BY_VIEW[('reports', 'soc_jumps_drops_report')])
