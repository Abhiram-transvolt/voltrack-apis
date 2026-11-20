"""CSV download shared by the two Vehicle Master pages (the project's own list and the all-projects master)."""
import csv
import re
from datetime import datetime

from django.http import HttpResponse
from django.utils import timezone

from dashboard.export_safety import safe_text

HEADERS = [
    "Registration Number", "Project", "Company", "Location", "Depot", "Chassis Number", "Motor No",
    "MAC ID", "Vendor", "Model", "Vehicle Type", "Vehicle Category", "Seating Capacity", "Length",
    "Registration Date", "Battery Type", "Battery Capacity", "Updated At",
]


def _row(vehicle):
    model = vehicle.model
    vendor = getattr(model, "vendor", None) if model else None
    updated = vehicle.updated_date
    if updated is not None and timezone.is_aware(updated):
        updated = timezone.localtime(updated)
    cells = [
        vehicle.registration_number, vehicle.project_name, vehicle.company_name, vehicle.location,
        vehicle.depot, vehicle.chassis_number, vehicle.motor_no, vehicle.mac_id,
        getattr(vendor, "vendor_name", None), getattr(model, "model_number", None),
        vehicle.vehicle_type, vehicle.vehicle_category, vehicle.seating_capacity, vehicle.length,
        vehicle.vehicle_registration_date, vehicle.battery_type, vehicle.battery_capacity,
        updated.strftime("%Y-%m-%d %H:%M") if isinstance(updated, datetime) else "",
    ]
    return ["" if c is None else safe_text(c if not hasattr(c, "isoformat") else c.isoformat()) for c in cells]


MAX_ROWS = 50_000      # a master list is a few thousand vehicles; this stops a runaway request
BATCH = 500


def _batches(vehicles):
    """The vehicles, BATCH at a time, in the queryset's own order. Ids first, then the rows by id: no
    server-side cursor (``.iterator()`` fails behind the connection pooler) and no whole-fleet list of
    model objects held in memory at once. -> (batches, truncated)"""
    ids = list(vehicles.values_list("pk", flat=True)[:MAX_ROWS + 1])
    truncated = len(ids) > MAX_ROWS
    ids = ids[:MAX_ROWS]

    def gen():
        for start in range(0, len(ids), BATCH):
            chunk = ids[start:start + BATCH]
            by_pk = {v.pk: v for v in vehicles.prefetch_related(None).filter(pk__in=chunk)}
            yield [by_pk[pk] for pk in chunk if pk in by_pk]
    return gen(), truncated


def vehicle_master_csv_response(vehicles, label):
    """Every vehicle in ``vehicles`` (not just one page) as a CSV that opens correctly in Excel."""
    stamp = timezone.localtime().strftime("%Y%m%d_%H%M")
    safe_label = re.sub(r"[^A-Za-z0-9_-]+", "_", str(label or "all")).strip("_") or "all"
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="vehicle_master_{safe_label}_{stamp}.csv"'
    response.write("\uFEFF")        # BOM: Excel reads the file as UTF-8
    writer = csv.writer(response)
    writer.writerow(HEADERS)
    batches, truncated = _batches(vehicles)
    for batch in batches:
        for vehicle in batch:
            writer.writerow(_row(vehicle))
    if truncated:
        writer.writerow([f"Only the first {MAX_ROWS:,} vehicles are listed. Filter the list to download the rest."])
    return response
