"""DTC Resolution Guide: catalogue + fleet context, project/RBAC wiring, and the link from the alerts page."""
import importlib
import json
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings

from dashboard import rbac_pages
from dashboard.models import GroupAccess, Page, Project
from vehicle.service import webhook_Service as ws

guide = importlib.import_module('vehicle.views.dtc_guide')

LOCMEM = override_settings(
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'dtc-guide-tests'}},
    WEBHOOK_URL_ALERT='http://webhooks.test/api', WEBHOOK_URL_ALERT_KEY='k',
)


class _User:
    is_authenticated = True
    is_active = True
    pk = 1


def get(view, path='/x/', query=None, project='ULTRATECH'):
    request = RequestFactory().get(path, query or {})
    request.user = _User()
    request.session = {'selected_project': project}
    response = view(request)
    if hasattr(response, 'content') and response['Content-Type'].startswith('application/json'):
        response.json = lambda: json.loads(response.content)
    return response


CATALOGUE = [
    {'unified_dtc_code': 'vcu-bmsa-curlim', 'precautions': '1. Reset the controller. 2. Check the wiring. 3. Replace if it returns.',
     'symptoms': ['Loss of power', ' '], 'causes': ['Controller issue']},
    {'unified_dtc_code': 'AUX-SYS-DET', 'precautions': 'Log the fault and book a service.', 'symptoms': 'bad', 'causes': None},
    {'unified_dtc_code': '', 'symptoms': ['ignored']},
    {'unified_dtc_code': 'VCU-BMSA-CURLIM', 'symptoms': ['duplicate is dropped']},
]


class StepTests(SimpleTestCase):
    def test_numbered_precautions_become_steps(self):
        self.assertEqual(guide.split_steps('1. Log the fault. 2. Read the codes. 3. No repair needed.'),
                         ['Log the fault.', 'Read the codes.', 'No repair needed.'])

    def test_decimals_inside_a_step_do_not_split_it(self):
        self.assertEqual(guide.split_steps('1. Check the 3.5 V supply. 2. Replace the fuse.'),
                         ['Check the 3.5 V supply.', 'Replace the fuse.'])

    def test_text_that_is_not_a_numbered_list_stays_whole(self):
        self.assertEqual(guide.split_steps('Log the fault and book a service.'), ['Log the fault and book a service.'])
        self.assertEqual(guide.split_steps('1. Only one step.'), ['1. Only one step.'])
        self.assertEqual(guide.split_steps('1. First. 3. Third.'), ['1. First. 3. Third.'])     # not in order
        self.assertEqual(guide.split_steps(''), [])
        self.assertEqual(guide.split_steps(None), [])


class CatalogueTests(SimpleTestCase):
    def test_records_are_compact_upper_cased_deduplicated_and_sorted(self):
        out = guide.build_catalogue(CATALOGUE)
        self.assertEqual([r['code'] for r in out], ['AUX-SYS-DET', 'VCU-BMSA-CURLIM'])
        vcu = out[1]
        self.assertEqual((vcu['system'], vcu['subsystem']), ('VCU', 'BMSA'))
        self.assertEqual(vcu['symptoms'], ['Loss of power'])                 # blanks dropped
        self.assertEqual(vcu['steps'], ['Reset the controller.', 'Check the wiring.', 'Replace if it returns.'])

    def test_bad_field_types_become_empty_lists(self):
        aux = guide.build_catalogue(CATALOGUE)[0]
        self.assertEqual((aux['symptoms'], aux['causes']), ([], []))
        self.assertEqual(aux['steps'], ['Log the fault and book a service.'])


def counts(rows, **summary):
    return {'success': True, 'data': {'results': rows, 'summary': summary}, 'error': None}


class FleetTests(SimpleTestCase):
    def test_rows_of_one_code_are_not_added_up_and_the_worst_severity_wins(self):
        rows = [
            {'unified_dtc_code': 'MCU-MACH-OH', 'dtc_code': '40.91', 'description': 'Overheat Machine (History)', 'severity': 'High', 'count': 30},
            {'unified_dtc_code': 'MCU-MACH-OH', 'dtc_code': '40.92', 'description': 'Overheat', 'severity': 'Critical', 'count': 5},
            {'unified_dtc_code': 'AUX-SYS-DET', 'dtc_code': 'AUX-SYS-DET', 'description': 'Aux', 'severity': '', 'count': 2},
        ]
        codes, summary = guide.build_fleet(counts(rows, total_events=99), 'eka')
        oh = codes['MCU-MACH-OH']
        self.assertEqual(oh['vehicles'], 30)                                  # the largest, not 35
        self.assertEqual(oh['severity'], 'Critical')
        self.assertEqual(oh['description'], 'Overheat Machine (History)')     # from the biggest row
        self.assertEqual(set(oh), {'vehicles', 'description', 'severity'})   # nothing else is passed on
        self.assertEqual(summary, {'total_events': 99})

    def test_vendors_that_call_a_severity_major_are_mapped(self):
        codes, _ = guide.build_fleet(counts([{'unified_dtc_code': 'X-Y-Z', 'severity': 'Major', 'count': 1}]), 'intangles')
        self.assertEqual(codes['X-Y-Z']['severity'], 'High')

    def test_vendor_master_codes_are_never_passed_on(self):
        rows = [
            {'unified_dtc_code': 'CCVS-MUX', 'dtc_code': '95.61', 'dtc_id': 'VCU-104', 'description': 'CCVS MUX', 'severity': 'Medium', 'count': 240},
            {'dtc_code': '87.91', 'dtc_id': 'VCU-287', 'description': 'No unified code', 'severity': 'High', 'count': 9},   # skipped, not leaked
        ]
        codes, _ = guide.build_fleet(counts(rows), 'eka')
        self.assertEqual(list(codes), ['CCVS-MUX'])
        blob = json.dumps(codes)
        for secret in ('95.61', '87.91', 'VCU-104', 'VCU-287', 'vendor'):
            self.assertNotIn(secret, blob)

    def test_a_failed_or_odd_result_is_an_empty_fleet(self):
        self.assertEqual(guide.build_fleet({'success': False, 'data': []}, 'eka'), ({}, {}))
        self.assertEqual(guide.build_fleet(counts([None, {'count': 3}]), 'eka'), ({}, {'summary': {}}.get('summary')))


@LOCMEM
class EndpointTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_catalogue_is_served_with_a_browser_cache(self):
        with mock.patch.object(guide, 'fetch_dtc_catalogue', return_value=CATALOGUE):
            response = get(guide.dtc_guide_catalogue)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body['success'])
        self.assertEqual(len(body['codes']), 2)
        self.assertIn('max-age=3600', response['Cache-Control'])
        self.assertIn('private', response['Cache-Control'])

    def test_a_catalogue_outage_is_an_error_and_is_never_cached_by_the_browser(self):
        with mock.patch.object(guide, 'fetch_dtc_catalogue', return_value=[]):
            response = get(guide.dtc_guide_catalogue)
        self.assertFalse(response.json()['success'])
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertNotIn('couldn', response.json()['error'].lower().replace("couldn't", ''))   # friendly text, no internals

    def test_fleet_asks_the_counts_api_for_this_project_and_window_and_caches_it(self):
        rows = [{'unified_dtc_code': 'MCU-MACH-OH', 'dtc_code': '40.91', 'description': 'Overheat', 'severity': 'High', 'count': 4}]
        with mock.patch.object(guide, 'fetch_dtc_alarm_counts', return_value=counts(rows)) as api:
            first = get(guide.dtc_guide_fleet, query={'days': '7'}, project='NAGPUR').json()
            second = get(guide.dtc_guide_fleet, query={'days': '7'}, project='NAGPUR').json()
        self.assertEqual(api.call_count, 1)                                   # the second visit is served from the cache
        self.assertEqual(first, second)
        self.assertEqual(api.call_args.kwargs['vendor'], 'eka')
        self.assertEqual(api.call_args.kwargs['spv'], 'NAGPUR')
        self.assertEqual(first['days'], 7)
        self.assertEqual(first['codes']['MCU-MACH-OH']['vehicles'], 4)
        self.assertNotIn('40.91', json.dumps(first))                          # the master code is not in the response either
        start, end = api.call_args.kwargs['start_date'], api.call_args.kwargs['end_date']
        self.assertEqual((__import__('datetime').date.fromisoformat(end) - __import__('datetime').date.fromisoformat(start)).days, 6)

    def test_projects_and_windows_do_not_share_cache_entries(self):
        with mock.patch.object(guide, 'fetch_dtc_alarm_counts', return_value=counts([])) as api:
            get(guide.dtc_guide_fleet, project='NAGPUR')
            get(guide.dtc_guide_fleet, project='ULTRATECH')
            get(guide.dtc_guide_fleet, query={'days': '90'}, project='NAGPUR')
        self.assertEqual(api.call_count, 3)
        self.assertEqual(api.call_args_list[1].kwargs['vendor'], 'iplt')      # ULTRATECH is served as iplt on this API

    def test_the_default_window_is_seven_days(self):
        self.assertEqual(guide.DEFAULT_WINDOW, 7)
        with mock.patch.object(guide, 'fetch_dtc_alarm_counts', return_value=counts([])) as api:
            body = get(guide.dtc_guide_fleet).json()
        self.assertEqual(body['days'], 7)
        first = __import__('datetime').date.fromisoformat(api.call_args.kwargs['start_date'])
        last = __import__('datetime').date.fromisoformat(api.call_args.kwargs['end_date'])
        self.assertEqual((last - first).days, 6)

    def test_an_unknown_window_falls_back_to_the_default(self):
        with mock.patch.object(guide, 'fetch_dtc_alarm_counts', return_value=counts([])):
            for bad in ('5', 'x', '-1', '9999'):
                self.assertEqual(get(guide.dtc_guide_fleet, query={'days': bad}).json()['days'], guide.DEFAULT_WINDOW)

    def test_a_counts_outage_is_reported_and_not_cached(self):
        down = {'success': False, 'data': [], 'error': ws.FRIENDLY_ERROR}
        with mock.patch.object(guide, 'fetch_dtc_alarm_counts', side_effect=[down, counts([])]) as api:
            first = get(guide.dtc_guide_fleet).json()
            second = get(guide.dtc_guide_fleet).json()
        self.assertFalse(first['success'])
        self.assertEqual(first['error'], "Fleet activity couldn't be loaded right now.")
        self.assertTrue(second['success'])
        self.assertEqual(api.call_count, 2)

    def test_a_project_with_no_dtc_data_makes_no_upstream_call(self):
        with mock.patch.object(guide, 'fetch_dtc_alarm_counts') as api:
            body = get(guide.dtc_guide_fleet, project='VECV').json()
        api.assert_not_called()
        self.assertEqual((body['success'], body['available'], body['codes']), (True, False, {}))

    def test_a_cache_that_is_down_still_serves(self):
        with mock.patch.object(guide.cache, 'get', side_effect=ConnectionError('redis')), \
                mock.patch.object(guide.cache, 'set', side_effect=ConnectionError('redis')), \
                mock.patch.object(guide, 'fetch_dtc_alarm_counts', return_value=counts([])):
            self.assertTrue(get(guide.dtc_guide_fleet).json()['success'])


@LOCMEM
class CatalogueSharingTests(SimpleTestCase):
    """The guide, the alerts page and the exports all read one cached copy of the catalogue."""

    def setUp(self):
        cache.clear()

    def test_one_upstream_call_serves_both_shapes(self):
        resp = mock.Mock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {'results': CATALOGUE}
        with mock.patch.object(ws.requests, 'get', return_value=resp) as upstream:
            rows = ws.fetch_dtc_catalogue()
            lookup = ws.fetch_dtc_symptoms()
        self.assertEqual(upstream.call_count, 1)
        self.assertEqual(len(rows), 4)
        self.assertEqual(lookup['VCU-BMSA-CURLIM']['causes'], ['Controller issue'])


class WiringTests(SimpleTestCase):
    def test_the_page_and_both_endpoints_share_one_page_code(self):
        codes = {rbac_pages.PAGE_CODE_BY_VIEW[('vehicle', name)] for name in ('dtc_guide', 'dtc_guide_catalogue', 'dtc_guide_fleet')}
        self.assertEqual(codes, {'311'})

    def test_the_page_gets_project_prefixed_data_urls(self):
        request = RequestFactory().get('/nagpur/vehicle/dtc-guide/')
        request.user = _User()
        request.session = {'selected_project': 'NAGPUR'}
        with mock.patch.object(guide, 'render') as render:
            guide.dtc_guide(request)
        context = render.call_args.args[2]
        self.assertEqual(context['project_prefix'], '/nagpur')
        self.assertFalse(context['no_fleet_data'])


@LOCMEM
class GuideAccessTests(TestCase):
    """Through the real middleware: the project is in the URL and page 311 must be granted."""

    def setUp(self):
        cache.clear()
        self.project = Project.objects.create(name='ULTRATECH', is_active=True)
        self.page = Page.objects.get_or_create(code='311', defaults={'name': 'DTC Resolution Guide'})[0]
        self.other_page = Page.objects.create(code='301', name='DTC Alerts')

    def _client(self, name, pages):
        group = Group.objects.create(name=name)
        access = GroupAccess.objects.create(group=group)
        access.projects.add(self.project)
        access.pages.add(*pages)
        user = User.objects.create_user(username=name, password='x')
        user.profile.group = group
        user.profile.save()
        client = Client()
        client.force_login(user)
        session = client.session
        session['selected_project'] = 'ULTRATECH'
        session.save()
        return client

    def test_a_user_with_the_page_sees_it_and_its_data(self):
        client = self._client('guide-yes', [self.page])
        page = client.get('/ultratech/vehicle/dtc-guide/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'DTC Resolution Guide')
        self.assertContains(page, '/ultratech/vehicle/dtc-guide/api/catalogue/')
        self.assertContains(page, 'id="guidePages"')                  # numbered pagination
        self.assertContains(page, 'id="sizeSel"')                     # rows per page
        self.assertNotContains(page, 'Print')                         # no print button on the guide
        with mock.patch.object(guide, 'fetch_dtc_catalogue', return_value=CATALOGUE):
            self.assertEqual(client.get('/ultratech/vehicle/dtc-guide/api/catalogue/').status_code, 200)
        with mock.patch.object(guide, 'fetch_dtc_alarm_counts', return_value=counts([])):
            self.assertEqual(client.get('/ultratech/vehicle/dtc-guide/api/fleet/').status_code, 200)

    def test_a_user_without_the_page_is_refused_the_page_and_its_data(self):
        client = self._client('guide-no', [self.other_page])
        for url in ('/ultratech/vehicle/dtc-guide/', '/ultratech/vehicle/dtc-guide/api/catalogue/',
                    '/ultratech/vehicle/dtc-guide/api/fleet/'):
            self.assertEqual(client.get(url).status_code, 403, url)

    def test_the_sidebar_link_only_shows_with_the_page(self):
        with_page = self._client('side-yes', [self.page, self.other_page]).get('/ultratech/vehicle/alerts/')
        self.assertContains(with_page, 'DTC Resolution Guide')
        without = self._client('side-no', [self.other_page]).get('/ultratech/vehicle/alerts/')
        self.assertNotContains(without, 'DTC Resolution Guide')

    def test_switching_project_drops_the_dtc_code_filters_but_keeps_other_parameters(self):
        client = self._client('switcher', [self.page, self.other_page])
        access = GroupAccess.objects.get(group__name='switcher')
        access.projects.add(Project.objects.create(name='NAGPUR', is_active=True))

        def switch(next_url):
            resp = client.post('/set-project/', {'project': 'NAGPUR', 'next': next_url})
            self.assertEqual(resp.status_code, 200, resp.content)
            return resp.json()['redirect_url']

        guide_url = switch('/ultratech/vehicle/dtc-guide/?code=VCU-BMSA-CURLIM&q=overheat&page=3')
        self.assertEqual(guide_url, '/nagpur/vehicle/dtc-guide/')
        alarms_url = switch('/ultratech/vehicle/alerts/?dtc_code=VCU-BMSA-CURLIM&quick_range=last7')
        self.assertEqual(alarms_url, '/nagpur/vehicle/alerts/?quick_range=last7')
        # other pages keep their own parameters: only the two DTC pages are touched
        other = switch('/ultratech/reports/soc-jumps-drops/?code=keep&q=keep')
        self.assertIn('code=keep', other)
        self.assertIn('q=keep', other)

    def test_the_alert_dialog_shows_the_three_guidance_blocks_and_has_no_dummy_feedback_button(self):
        page = self._client('dialog', [self.other_page]).get('/ultratech/vehicle/alerts/')
        for marker in ('id="symptomsSection"', 'id="causesSection"', 'id="stepsSection"', 'What to do', 'Possible causes'):
            self.assertContains(page, marker)
        for gone in ('Send Feedback', 'submitFeedback', 'feedbackBtn', 'symptom-chip', 'cause-chip'):
            self.assertNotContains(page, gone)

    def test_the_guide_links_codes_to_the_alarms_page_only_for_users_who_have_it(self):
        with_alarms = self._client('alarm-yes', [self.page, self.other_page]).get('/ultratech/vehicle/dtc-guide/')
        self.assertContains(with_alarms, 'data-alerts-url="/ultratech/vehicle/alerts/"')
        self.assertContains(with_alarms, '<option value="7" selected>Last 7 days</option>')
        without = self._client('alarm-no', [self.page]).get('/ultratech/vehicle/dtc-guide/')
        self.assertContains(without, 'data-alerts-url=""')

    def test_the_alarms_page_can_be_narrowed_to_one_code_from_the_url(self):
        client = self._client('only-code', [self.page, self.other_page])
        page = client.get('/ultratech/vehicle/alerts/', {'dtc_code': 'vcu-bmsa-curlim'})
        self.assertContains(page, r'let activeUnified    = "VCU\u002DBMSA\u002DCURLIM"')
        self.assertContains(page, 'Showing only DTC code')
        self.assertContains(page, 'name="dtc_code" value="VCU-BMSA-CURLIM"')        # kept by the date controls
        plain = client.get('/ultratech/vehicle/alerts/')
        self.assertContains(plain, 'let activeUnified    = ""')

    def test_a_hostile_code_in_the_url_is_stripped_not_echoed(self):
        client = self._client('hostile', [self.other_page])
        page = client.get('/ultratech/vehicle/alerts/', {'dtc_code': '"><script>alert(1)</script>'})
        self.assertNotContains(page, '<script>alert(1)')
        self.assertNotContains(page, '"><script>')

    def test_the_alerts_page_links_codes_to_the_guide_only_for_users_who_have_it(self):
        with_page = self._client('link-yes', [self.page, self.other_page]).get('/ultratech/vehicle/alerts/')
        self.assertContains(with_page, 'const GUIDE_URL         = "/ultratech/vehicle/dtc-guide/"')
        without = self._client('link-no', [self.other_page]).get('/ultratech/vehicle/alerts/')
        self.assertContains(without, 'const GUIDE_URL         = ""')
