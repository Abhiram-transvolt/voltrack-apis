import logging
import requests
from datetime import datetime
from zoneinfo import ZoneInfo
import csv
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.http import HttpResponse
from django.shortcuts import render
from django.contrib.auth.decorators import login_required

from dashboard.models import Vehicle

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

@login_required
def vehicle_timestamps_view(request):
    """
    Displays the most recent timestamps received for each vehicle
    fetched from twins.transvolt.org API.
    """
    selected_spv = request.session.get("selected_project", None)

    # Vehicle Type / Length are only meaningful (and only populated in the
    # Vehicle master) for these projects -- hide the columns entirely rather
    # than show them full of "-" everywhere else.
    show_type_length_columns = bool(selected_spv) and selected_spv.upper() in {"MBMT", "UMT", "NAGPUR", "VECV"}

    # Map SPV to Vendor
    vendor_spv_map = {
        'eka': ['MBMT', 'UMT', 'NAGPUR'],
        'intangles': ['MBMT', 'UMT', 'ULTRATECH', 'VECV'],
        'propel': ['STAR_CEMENT'],
        'eim': ['JM_BAXI', 'GTI'],
        'qucev': ['JINDAL_STEEL_CEMENT'],
    }
    
    possible_vendors = []
    if selected_spv:
        spv_upper = selected_spv.upper()
        for v, spvs in vendor_spv_map.items():
            if spv_upper in spvs:
                possible_vendors.append(v)
    
    # Get filter parameters
    filter_reg_no = request.GET.get("registration_number", "").strip()
    filter_status = request.GET.get("status", "").strip()
    filter_depot = request.GET.get("depot", "").strip()
    
    selected_vendor = request.GET.get("vendor", "").strip()
    if not selected_vendor:
        if selected_spv and selected_spv.upper() in ['MBMT', 'UMT']:
            selected_vendor = "intangles"
        else:
            selected_vendor = "both"
    
    vendors_to_fetch = []
    if selected_vendor in possible_vendors:
        vendors_to_fetch = [selected_vendor]
    else:
        vendors_to_fetch = possible_vendors
        selected_vendor = "both"
    
    from django.conf import settings
    
    vehicle_data = []
    
    api_data = []
    
    try:
        headers = {
            'Authorization': f'Bearer {getattr(settings, "TWINS_API_TOKEN", "")}',
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }
        
        for v in vendors_to_fetch:
            api_params = {}
            api_params['vendor'] = v
            if selected_spv:
                api_params['spv'] = selected_spv.lower()
                
            # settings.TWINS_API_URL is always *present* (set from an env var
            # in settings.py) but is None whenever that env var isn't set --
            # getattr's default only kicks in for a missing attribute, not a
            # None one, so it alone doesn't catch this. `or` does.
            base_url = getattr(settings, "TWINS_API_URL", None) or "https://twins.transvolt.org/"
            if not base_url.endswith('/'):
                base_url += '/'
            
            response = requests.get(
                f'{base_url}live-unavailable-vehicles',
                headers=headers,
                params=api_params,
                timeout=10,
                verify=getattr(settings, "TWINS_API_VERIFY_SSL", True)
            )
            response.raise_for_status()
            current_data = response.json()
            
            # Handle dict responses gracefully
            if isinstance(current_data, dict):
                if "detail" in current_data or "error" in current_data:
                    logger.error(f"TWINS API Error for vendor {v}: {current_data}")
                    current_data = []
                else:
                    def _extract_lists(node):
                        extracted = []
                        if isinstance(node, list):
                            extracted.extend(node)
                        elif isinstance(node, dict):
                            for _v in node.values():
                                extracted.extend(_extract_lists(_v))
                        return extracted
                    
                    current_data = _extract_lists(current_data)
            
            if isinstance(current_data, list):
                # Only keep dictionaries representing vehicles
                flat_vehicles = [x for x in current_data if isinstance(x, dict) and "geo_status" in x]
                api_data.extend(flat_vehicles)
                
    except Exception as e:
        logger.error(f"Error fetching vehicle timestamps: {e}")

    # Depot/type/length come from our own Vehicle master, not the TWINS
    # API -- one bulk query keyed by registration number instead of a lookup
    # per row.
    reg_numbers = {
        item.get("registration_number", "").strip().upper()
        for item in api_data
        if item.get("registration_number")
    }
    vehicle_master = {
        v["registration_number"].strip().upper(): v
        for v in Vehicle.objects.filter(registration_number__in=reg_numbers).values(
            "registration_number", "depot", "vehicle_type", "length",
        )
    }

    for item in api_data:
        spv = item.get("spv", "")
        vendor_name = item.get("vendor", "")
        reg_no = item.get("registration_number", "")
        geo_status = item.get("geo_status", "Unknown")
        obd_status = item.get("obd_status", "Unknown")
        raw_ts = item.get("updated_at", "")
        
        # Apply SPV filter if selected
        if selected_spv and selected_spv.lower() != spv.lower():
            continue
            
        # Apply additional filters
        if filter_reg_no and filter_reg_no.lower() not in reg_no.lower():
            continue
        if filter_status:
            # If the user filters by status, check if either geo or obd status matches
            if filter_status.lower() != geo_status.lower() and filter_status.lower() != obd_status.lower():
                continue
            
        # Parse last connected time to IST
        last_geo_ts = item.get("latest_gps_timestamp")
        last_can_ts = item.get("latest_obd_timestamp")
        
        raw_geo_ts = last_geo_ts if last_geo_ts else "-"
        raw_can_ts = last_can_ts if last_can_ts else "-"
        
        if not last_geo_ts or last_geo_ts == "-":
            last_geo_ts = "No Data"
        else:
            try:
                dt = datetime.strptime(last_geo_ts, "%Y-%m-%d %H:%M:%S")
                last_geo_ts = dt.strftime("%d %b %Y, %I:%M %p")
            except ValueError:
                pass
                
        if not last_can_ts or last_can_ts == "-":
            last_can_ts = "No Data"
        else:
            try:
                dt = datetime.strptime(last_can_ts, "%Y-%m-%d %H:%M:%S")
                last_can_ts = dt.strftime("%d %b %Y, %I:%M %p")
            except ValueError:
                pass
            
        master = vehicle_master.get(reg_no.strip().upper()) or {}
        depot = master.get("depot") or "-"

        if filter_depot and filter_depot.lower() != depot.lower():
            continue

        vehicle_data.append({
            "spv": spv,
            "vendor": vendor_name,
            "registration_number": reg_no,
            "depot": depot,
            "vehicle_type": master.get("vehicle_type") or "-",
            "length": master.get("length") or "-",
            "geo_status": geo_status.title(),
            "obd_status": obd_status.title(),
            "last_geo_timestamp": last_geo_ts,
            "last_can_timestamp": last_can_ts,
            "raw_geo_ts": raw_geo_ts,
            "raw_can_ts": raw_can_ts,
            "raw_timestamp": raw_ts,
        })
        
    # Sort by raw CAN timestamp by default, with 'No Data' first
    def can_sort_key(x):
        val = x["raw_can_ts"]
        if val == "-":
            return (0, "")
        return (1, val)
        
    vehicle_data.sort(key=can_sort_key)

    # Gather unique statuses for the filter dropdown
    status_set = set()
    for item in api_data:
        status_set.add(item.get("geo_status", "Unknown").title())
        status_set.add(item.get("obd_status", "Unknown").title())
    unique_statuses = sorted(list(status_set))

    # Depot filter options come from the Vehicle master rows actually
    # matched above, not the full master table.
    unique_depots = sorted({
        v["depot"] for v in vehicle_master.values() if v.get("depot")
    })

    show_vendor_column = len(possible_vendors) > 1 and selected_vendor == "both"

    # Which columns actually appear varies with show_vendor_column and
    # show_type_length_columns, so their table-cell/sort indices shift
    # depending on the combination. Computed once here instead of nested
    # {% if %} arithmetic sprinkled through the template.
    col = {}
    _next_col = 1  # 0 is always Registration No.
    if show_vendor_column:
        col["vendor"] = _next_col
        _next_col += 1
    col["depot"] = _next_col
    _next_col += 1
    if show_type_length_columns:
        col["length"] = _next_col
        col["vehicle_type"] = _next_col + 1
        _next_col += 2
    col["geo_status"] = _next_col
    col["obd_status"] = _next_col + 1
    col["last_geo_timestamp"] = _next_col + 2
    col["last_can_timestamp"] = _next_col + 3

    export_csv = request.GET.get("export_csv", "")
    if export_csv == "true":
        
        response = HttpResponse(content_type="text/csv")
        response['Content-Disposition'] = f'attachment; filename="vehicle_timestamps_{datetime.now().strftime("%Y%m%d")}.csv"'
        
        writer = csv.writer(response)
        header = ["Registration No."]
        if show_vendor_column:
            header.append("Vendor")
        header.append("Depot")
        if show_type_length_columns:
            header += ["Length", "Vehicle Type"]
        header += ["Geo Status", "OBD Status", "Last Geo Timestamp", "Last CAN Timestamp"]
        writer.writerow(header)

        for row in vehicle_data:
            line = [row["registration_number"]]
            if show_vendor_column:
                line.append(row["vendor"].title())
            line.append(row["depot"])
            if show_type_length_columns:
                line += [row["length"], row["vehicle_type"]]
            line += [
                row["geo_status"], row["obd_status"],
                row["last_geo_timestamp"], row["last_can_timestamp"],
            ]
            writer.writerow(line)

        return response
    # Apply Pagination
    paginator = Paginator(vehicle_data, 50)
    page_number = request.GET.get('page')
    try:
        page_obj = paginator.page(page_number)
    except PageNotAnInteger:
        page_obj = paginator.page(1)
    except EmptyPage:
        page_obj = paginator.page(paginator.num_pages)
        
    context = {
        "data": page_obj,
        "page_obj": page_obj,
        "total_count": len(vehicle_data),
        "selected_reg_no": filter_reg_no,
        "selected_status": filter_status,
        "selected_depot": filter_depot,
        "statuses": unique_statuses,
        "depots": unique_depots,
        "possible_vendors": possible_vendors,
        "selected_vendor": selected_vendor,
        "show_vendor_column": show_vendor_column,
        "show_type_length_columns": show_type_length_columns,
        "col": col,
        "total_columns": col["last_can_timestamp"] + 1,
    }
    
    return render(request, "vehicle/vehicle_timestamps.html", context)
