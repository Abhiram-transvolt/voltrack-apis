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

    # The API returns up to 3 rows per day for a vehicle — one for each pack
    # being the most-imbalanced. Each row carries every pack's diff / min / max
    # plus per-pack timestamps. We bucket each row under the pack that was the
    # worst on that row. Some API builds include an explicit `max_imbalance_pack`
    # field; when it's absent we derive it from whichever pack has the largest
    # diff (argmax), which is equivalent.
    #   by_date_pack[(date, pack)] → the row where that pack was the worst.
    #   by_date[date]             → any row for the date (fallback for vendors
    #                               that still emit a single row per day).
    def _max_imbalance_pack(row):
        explicit = (row.get('max_imbalance_pack') or '').strip().lower()
        if explicit in ('a', 'b', 'c'):
            return explicit
        diffs = {}
        for p in ('a', 'b', 'c'):
            v = row.get(f'pack_{p}_diff')
            if isinstance(v, (int, float)):
                diffs[p] = v
        return max(diffs, key=diffs.get) if diffs else None

    by_date = {}
    by_date_pack = {}
    for r in rows:
        dt = r.get('dt', '')
        if not dt:
            continue
        by_date[dt] = r
        mip = _max_imbalance_pack(r)
        if mip in ('a', 'b', 'c'):
            by_date_pack[(dt, mip)] = r

    # For each pack build per-day arrays over the full 30-day window. Gaps
    # stay None. Each pack carries:
    #   diff / min / max → that pack's own values on its worst-imbalance row
    #   a_diff/b_diff/c_diff → all three pack diffs from that same row (hover)
    #   time             → timestamp of that row's peak imbalance
    packs = {
        p: {'diff': [], 'min': [], 'max': [],
            'a_diff': [], 'b_diff': [], 'c_diff': [], 'time': []}
        for p in ('a', 'b', 'c')
    }

    labels = []
    for i in range(30):
        d = (start_date + timedelta(days=i)).isoformat()
        labels.append(d)
        for p in ('a', 'b', 'c'):
            row = by_date_pack.get((d, p)) or by_date.get(d)
            pk = packs[p]
            if row:
                pk['diff'].append(row.get(f'pack_{p}_diff'))
                pk['min'].append(row.get(f'pack_{p}_min_cell_volt'))
                pk['max'].append(row.get(f'pack_{p}_max_cell_volt'))
                pk['a_diff'].append(row.get('pack_a_diff'))
                pk['b_diff'].append(row.get('pack_b_diff'))
                pk['c_diff'].append(row.get('pack_c_diff'))
                # Prefer a single row-level `diff_time`; fall back to this
                # pack's own `pack_<p>_diff_time` when the API splits it per pack.
                pk['time'].append(row.get('diff_time') or row.get(f'pack_{p}_diff_time'))
            else:
                pk['diff'].append(None)
                pk['min'].append(None)
                pk['max'].append(None)
                pk['a_diff'].append(None)
                pk['b_diff'].append(None)
                pk['c_diff'].append(None)
                pk['time'].append(None)

    return JsonResponse({
        'registration_number': reg,
        'labels': labels,
        'packs': packs,
    })
