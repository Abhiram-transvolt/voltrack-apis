import logging
import requests
from datetime import datetime
from zoneinfo import ZoneInfo
import csv
from django.http import HttpResponse
from django.shortcuts import render
from django.contrib.auth.decorators import login_required

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

@login_required
def vehicle_timestamps_view(request):
    """
    Displays the most recent timestamps received for each vehicle
    fetched from twins.transvolt.org API.
    """
    selected_spv = request.session.get("selected_project", None)
    
    # Map SPV to Vendor
    vendor_spv_map = {
        'eka': ['MBMT', 'UMT', 'NAGPUR'],
        'intangles': ['MBMT', 'UMT', 'ULTRATECH', 'VECV']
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
                
            response = requests.get(
                'https://dev-twins.transvolt.org/live-unavailable-vehicles',
                headers=headers,
                params=api_params,
                timeout=10,
                verify=False
            )
            response.raise_for_status()
            current_data = response.json()
            
            # Handle dict responses gracefully
            if isinstance(current_data, dict):
                if "detail" in current_data or "error" in current_data:
                    logger.error(f"TWINS API Error for vendor {v}: {current_data}")
                    current_data = []
                elif "data" in current_data and isinstance(current_data["data"], list):
                    current_data = current_data["data"]
                elif "vehicles" in current_data:
                    vehicles_data = current_data.get("vehicles")
                    if isinstance(vehicles_data, list):
                        current_data = vehicles_data
                    elif isinstance(vehicles_data, dict):
                        all_pts = []
                        for _k, _v in vehicles_data.items():
                            if isinstance(_v, list):
                                all_pts.extend(_v)
                            elif isinstance(_v, dict):
                                all_pts.append(_v)
                        current_data = all_pts
                    else:
                        current_data = []
                else:
                    if current_data and all(isinstance(_val, dict) for _val in current_data.values()):
                        current_data = list(current_data.values())
                    else:
                        current_data = [current_data]
            
            if isinstance(current_data, list):
                api_data.extend(current_data)
                
    except Exception as e:
        logger.error(f"Error fetching vehicle timestamps: {e}")
        
    for item in api_data:
        spv = item.get("spv", "")
        vendor_name = item.get("vendor", "")
        reg_no = item.get("registration_number", "")
        status = item.get("status", "Unknown")
        raw_ts = item.get("updated_at", "")
        
        # Apply SPV filter if selected
        if selected_spv and selected_spv.lower() != spv.lower():
            continue
            
        # Apply additional filters
        if filter_reg_no and filter_reg_no.lower() not in reg_no.lower():
            continue
        if filter_status and filter_status.lower() != status.lower():
            continue
            
        # Parse last connected time to IST
        last_geo_ts = item.get("latest_gps_timestamp", "-")
        last_can_ts = item.get("latest_obd_timestamp", "-")
        
        raw_geo_ts = last_geo_ts
        raw_can_ts = last_can_ts
        
        try:
            if last_geo_ts and last_geo_ts != "-":
                dt = datetime.strptime(last_geo_ts, "%Y-%m-%d %H:%M:%S")
                last_geo_ts = dt.strftime("%d %b %Y, %I:%M %p")
        except ValueError:
            pass
            
        try:
            if last_can_ts and last_can_ts != "-":
                dt = datetime.strptime(last_can_ts, "%Y-%m-%d %H:%M:%S")
                last_can_ts = dt.strftime("%d %b %Y, %I:%M %p")
        except ValueError:
            pass
            
        vehicle_data.append({
            "spv": spv,
            "vendor": vendor_name,
            "registration_number": reg_no,
            "status": status.title(),
            "last_geo_timestamp": last_geo_ts,
            "last_can_timestamp": last_can_ts,
            "raw_geo_ts": raw_geo_ts,
            "raw_can_ts": raw_can_ts,
            "raw_timestamp": raw_ts,
        })
        
    # Sort by raw timestamp descending by default
    vehicle_data.sort(key=lambda x: x["raw_timestamp"], reverse=True)

    # Gather unique statuses for the filter dropdown
    unique_statuses = sorted(list(set(item.get("status", "Unknown").title() for item in api_data)))

    show_vendor_column = len(possible_vendors) > 1 and selected_vendor == "both"
    
    export_csv = request.GET.get("export_csv", "")
    if export_csv == "true":
        
        response = HttpResponse(content_type="text/csv")
        response['Content-Disposition'] = f'attachment; filename="vehicle_timestamps_{datetime.now().strftime("%Y%m%d")}.csv"'
        
        writer = csv.writer(response)
        if show_vendor_column:
            writer.writerow(["Registration No.", "Vendor", "Status", "Last Geo Timestamp", "Last CAN Timestamp"])
            for row in vehicle_data:
                writer.writerow([
                    row["registration_number"], 
                    row["vendor"].title(), 
                    row["status"], 
                    row["last_geo_timestamp"], 
                    row["last_can_timestamp"]
                ])
        else:
            writer.writerow(["Registration No.", "Status", "Last Geo Timestamp", "Last CAN Timestamp"])
            for row in vehicle_data:
                writer.writerow([
                    row["registration_number"], 
                    row["status"], 
                    row["last_geo_timestamp"], 
                    row["last_can_timestamp"]
                ])
                
        return response
    
    context = {
        "data": vehicle_data,
        "selected_reg_no": filter_reg_no,
        "selected_status": filter_status,
        "statuses": unique_statuses,
        "possible_vendors": possible_vendors,
        "selected_vendor": selected_vendor,
        "show_vendor_column": show_vendor_column,
    }
    
    return render(request, "vehicle/vehicle_timestamps.html", context)

