# modal view for voltage diff
import requests
from datetime import date, timedelta
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.conf import settings

VOLTAGE_DIFF_API_URL = f"{settings.VOLTRACK_API_BASE_URL}/analytics/voltage-differential"

SPV_VENDOR_MAP = {
    "ULTRATECH": "intangles",
    "MBMT":      "intangles",
    "UMT":       "intangles",
    "NAGPUR":    "eka",
    "VECV":      "intangles",
}


def _fetch_all_pages(params, headers, timeout=20):
    rows = []
    cursor = None
    while True:
        p = dict(params)
        if cursor:
            p['cursor'] = cursor
        resp = requests.get(VOLTAGE_DIFF_API_URL, params=p, headers=headers, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        rows.extend(data.get('data', []))
        pagination = data.get('pagination', {})
        if not pagination.get('has_next'):
            break
        cursor = pagination.get('next_cursor')
        if not cursor:
            break
    return rows


@login_required
def vehicle_voltage_diff_api(request):
    reg = request.GET.get('registration_number', '').strip()
    end_date_str = request.GET.get('date', '').strip()
    spv = request.session.get('selected_project', 'ULTRATECH')
    vendor = SPV_VENDOR_MAP.get(spv.upper(), 'intangles')

    if not reg:
        return JsonResponse({'error': 'registration_number is required'}, status=400)

    if end_date_str:
        try:
            end_date = date.fromisoformat(end_date_str)
        except ValueError:
            end_date = date.today() - timedelta(days=1)
    else:
        end_date = date.today() - timedelta(days=1)

    start_date = end_date - timedelta(days=29)

    headers = {'x-api-key': settings.PROCESSED_API_TOKEN}
    params = {
        'vendor':              vendor,
        'spv':                 spv,
        'start_date':          start_date.isoformat(),
        'end_date':            end_date.isoformat(),
        'registration_number': reg,
    }

    try:
        rows = _fetch_all_pages(params, headers)
    except requests.exceptions.ConnectionError:
        return JsonResponse({'error': 'Could not connect to the API.'}, status=502)
    except requests.exceptions.Timeout:
        return JsonResponse({'error': 'API request timed out.'}, status=504)
    except requests.exceptions.HTTPError as e:
        code = e.response.status_code if e.response else 'unknown'
        return JsonResponse({'error': f'API returned HTTP {code}.'}, status=502)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

    # Filter to requested vehicle (API may return others)
    rows = [r for r in rows if r.get('registration_number') == reg]

    # Build day-keyed lookup (latest row wins if duplicates)
    by_date = {}
    for r in rows:
        dt = r.get('dt', '')
        if dt:
            by_date[dt] = r

    # Fill the full 30-day range (gaps stay None)
    labels, pack_a, pack_b, pack_c = [], [], [], []
    for i in range(30):
        d = (start_date + timedelta(days=i)).isoformat()
        labels.append(d)
        row = by_date.get(d)
        pack_a.append(row.get('pack_a_diff') if row else None)
        pack_b.append(row.get('pack_b_diff') if row else None)
        pack_c.append(row.get('pack_c_diff') if row else None)

    return JsonResponse({
        'registration_number': reg,
        'labels': labels,
        'pack_a': pack_a,
        'pack_b': pack_b,
        'pack_c': pack_c,
    })
