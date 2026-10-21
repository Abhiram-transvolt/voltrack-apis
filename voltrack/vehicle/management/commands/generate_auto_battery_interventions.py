"""
Auto-generate BatteryInterventionLog entries from sustained analytics alerts.

Runs daily against yesterday's data. For each rule below, a vehicle is flagged
if the condition holds over the 3 calendar days ending yesterday:

  - temperature       (analytics/high-temperature): status == SEVERE (>=40C)
                       on all 3 consecutive days.
  - soc_jump_drop     (analytics/soc-jump-drop): more than 5 jump/drop
                       events in the 3-day span (not required to be
                       consecutive; just a count over the window).
  - voltage_imbalance (analytics/voltage-differential): any of
                       pack_a/b/c_diff > VOLTAGE_DIFF_THRESHOLD on all 3
                       consecutive days.
  - soc_imbalance     (analytics/soc-imbalance): status == IMBALANCED on all
                       3 consecutive days.

alarm_type values ('temperature', 'soc_jump_drop', 'voltage_imbalance',
'soc_imbalance') match the lowercase convention already used by the 181
manually-entered rows in this table (e.g. 'temperature', 'battery',
'bms_fault').

vehicle_model and project_depot are enriched from the Vehicle master table
(dashboard.models.vehicleTypeMaster.vehicleMaster) by registration_number, to
match the shape of existing human-entered rows.

To avoid spamming the same ongoing issue, a new log is only created if there
is no existing open (not resolved/closed) BatteryInterventionLog for that
exact vehicle_number + alarm_type.

Per (spv, vendor) combo and per alarm_type, only the TOP_N_PER_ALARM
worst-ranked qualifying vehicles get an intervention created each run —
ranked by the alarm's own severity metric (worst reading in the window):
temperature -> highest max_temperature; soc_jump_drop -> event count;
voltage_imbalance -> highest pack diff; soc_imbalance -> highest soc_pack_diff.
This keeps daily volume bounded for fleets/vendors where a large share of
vehicles qualify (e.g. NAGPUR/eka).
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta

import requests
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from dashboard.models.vehicleTypeMaster.vehicleMaster import Vehicle
from email_service.services.emailservice import cns_email_service
from vehicle.models.batteryInterventionLogs import BatteryInterventionLog
from vehicle.vendor_spv_list import SPV_VENDOR_MAP

logger = logging.getLogger("mis.pipeline")

WINDOW_DAYS = 3
JUMP_DROP_THRESHOLD = 5
TOP_N_PER_ALARM = 10

ALARM_TEMPERATURE = "temperature"
ALARM_JUMP_DROP = "soc_jump_drop"
ALARM_VOLTAGE_IMBALANCE = "voltage_imbalance"
ALARM_SOC_IMBALANCE = "soc_imbalance"

SEVERITY_BY_ALARM = {
    ALARM_TEMPERATURE: "critical",
    ALARM_JUMP_DROP: "high",
    ALARM_VOLTAGE_IMBALANCE: "high",
    ALARM_SOC_IMBALANCE: "high",
}

OPEN_STATUSES_EXCLUDED = ["resolved", "closed"]


def _fetch_all(endpoint: str, spv: str, vendor: str, start_date, end_date) -> list[dict]:
    """Fetch every row for an analytics endpoint, following cursor pagination."""
    url = f"{settings.VOLTRACK_API_BASE_URL}/analytics/{endpoint}"
    headers = {"x-api-key": settings.PROCESSED_API_TOKEN} if settings.PROCESSED_API_TOKEN else {}
    base_params = {
        "start_date": start_date.strftime("%Y-%m-%d"),
        "end_date": end_date.strftime("%Y-%m-%d"),
        "spv": spv,
        "vendor": vendor,
        "limit": 2000,
    }

    rows: list[dict] = []
    cursor = None
    while True:
        params = {**base_params, "cursor": cursor} if cursor else base_params
        response = requests.get(url, params=params, headers=headers, timeout=30)
        response.raise_for_status()
        data = response.json()
        rows.extend(data.get("data", []))
        pagination = data.get("pagination") or {}
        if not pagination.get("has_next"):
            break
        cursor = pagination.get("next_cursor")
        if not cursor:
            break
    return rows


def _parse_date(dt_str: str | None):
    if not dt_str:
        return None
    try:
        return datetime.strptime(dt_str, "%Y-%m-%d").date()
    except ValueError:
        return None


def _consecutive_window(dates: set, target_date) -> bool:
    """True if target_date and the WINDOW_DAYS-1 days before it are all in dates."""
    needed = {target_date - timedelta(days=i) for i in range(WINDOW_DAYS)}
    return needed.issubset(dates)


def _detect_high_temperature(rows: list[dict], target_date) -> dict[str, dict]:
    """Vehicles with status == SEVERE on all 3 consecutive days.

    Returns {reg: {'depot': ..., 'daily': {date: (max_temperature, max_temp_time, high_temp_duration)}}}.
    """
    dates_by_vehicle: dict[str, dict] = defaultdict(dict)
    depot_by_vehicle: dict[str, str] = {}
    for row in rows:
        if row.get("status") != "SEVERE":
            continue
        reg = row.get("registration_number")
        dt = _parse_date(row.get("dt"))
        if not reg or not dt:
            continue
        try:
            max_temp = float(row.get("max_temperature"))
        except (TypeError, ValueError):
            max_temp = None
        try:
            duration = float(row.get("high_temp_duration"))
        except (TypeError, ValueError):
            duration = None
        dates_by_vehicle[reg][dt] = (max_temp, row.get("max_temp_time"), duration)
        depot_by_vehicle[reg] = row.get("spv") or row.get("depot")

    return {
        reg: {"depot": depot_by_vehicle[reg], "daily": daily}
        for reg, daily in dates_by_vehicle.items()
        if _consecutive_window(set(daily.keys()), target_date)
    }


def _detect_jump_drop(rows: list[dict], target_date) -> dict[str, dict]:
    """Vehicles with more than JUMP_DROP_THRESHOLD jump/drop events in the window.

    Returns {reg: {'depot': ..., 'events': [event_dict, ...]}}.
    """
    events_by_vehicle: dict[str, list] = defaultdict(list)
    depot_by_vehicle: dict[str, str] = {}
    for row in rows:
        if row.get("event_type") not in ("jump", "drop"):
            continue
        reg = row.get("registration_number")
        if not reg:
            continue
        events_by_vehicle[reg].append(row)
        depot_by_vehicle[reg] = row.get("spv")

    return {
        reg: {"depot": depot_by_vehicle[reg], "events": events}
        for reg, events in events_by_vehicle.items()
        if len(events) > JUMP_DROP_THRESHOLD
    }


VOLTAGE_DIFF_THRESHOLD = 0.05  # volts — any pack's diff above this counts as an imbalance day


def _detect_voltage_imbalance(rows: list[dict], target_date) -> dict[str, dict]:
    """Vehicles where any of pack_a/b/c_diff > VOLTAGE_DIFF_THRESHOLD on all 3
    consecutive days.

    A vehicle/day can have multiple rows (one per pack a/b/c) — the row with
    the largest qualifying pack diff represents that day.
    Returns {reg: {'depot': ..., 'daily': {date: (pack, diff, diff_time, high_diff_duration_min)}}}.
    """
    dates_by_vehicle: dict[str, dict] = defaultdict(dict)
    depot_by_vehicle: dict[str, str] = {}
    for row in rows:
        best_pack, best_diff = None, 0.0
        for pack, key in (("A", "pack_a_diff"), ("B", "pack_b_diff"), ("C", "pack_c_diff")):
            try:
                val = float(row.get(key) or 0)
            except (TypeError, ValueError):
                continue
            if val > best_diff:
                best_pack, best_diff = pack, val
        if best_pack is None or best_diff <= VOLTAGE_DIFF_THRESHOLD:
            continue
        reg = row.get("registration_number")
        dt = _parse_date(row.get("dt"))
        if not reg or not dt:
            continue
        try:
            duration = float(row.get("high_diff_duration_min"))
        except (TypeError, ValueError):
            duration = None
        existing = dates_by_vehicle[reg].get(dt)
        if existing is None or best_diff > existing[1]:
            dates_by_vehicle[reg][dt] = (best_pack, best_diff, row.get("diff_time"), duration)
        depot_by_vehicle[reg] = row.get("spv")

    return {
        reg: {"depot": depot_by_vehicle[reg], "daily": daily}
        for reg, daily in dates_by_vehicle.items()
        if _consecutive_window(set(daily.keys()), target_date)
    }


def _detect_soc_imbalance(rows: list[dict], target_date) -> dict[str, dict]:
    """Vehicles with status == IMBALANCED on all 3 consecutive days.

    Returns {reg: {'depot': ..., 'daily': {date: row}}}.
    """
    dates_by_vehicle: dict[str, dict] = defaultdict(dict)
    depot_by_vehicle: dict[str, str] = {}
    for row in rows:
        if row.get("status") != "IMBALANCED":
            continue
        reg = row.get("registration_number")
        dt = _parse_date(row.get("dt"))
        if not reg or not dt:
            continue
        dates_by_vehicle[reg][dt] = row
        depot_by_vehicle[reg] = row.get("spv")

    return {
        reg: {"depot": depot_by_vehicle[reg], "daily": daily}
        for reg, daily in dates_by_vehicle.items()
        if _consecutive_window(set(daily.keys()), target_date)
    }


def _issue_text(alarm_type: str, vehicle_number: str, start_date, end_date) -> str:
    return (
        f"Auto-generated: {vehicle_number} showed sustained {alarm_type} "
        f"from {start_date.isoformat()} to {end_date.isoformat()}."
    )


def _severity_rank(alarm_type: str, detail: dict) -> float:
    """Worst-reading metric used to rank vehicles within an alarm_type — higher is worse."""
    if alarm_type == ALARM_TEMPERATURE:
        temps = [t for t, _, _ in detail["daily"].values() if t is not None]
        return max(temps) if temps else 0.0

    if alarm_type == ALARM_JUMP_DROP:
        return len(detail["events"])

    if alarm_type == ALARM_VOLTAGE_IMBALANCE:
        return max(diff for _, diff, _, _ in detail["daily"].values())

    if alarm_type == ALARM_SOC_IMBALANCE:
        diffs = []
        for row in detail["daily"].values():
            try:
                diffs.append(float(row.get("soc_pack_diff") or 0))
            except (TypeError, ValueError):
                continue
        return max(diffs) if diffs else 0.0

    return 0.0


def _observation_text(alarm_type: str, detail: dict) -> str:
    """Build a human-readable line-per-day/event breakdown of the actual
    readings that triggered this intervention, for the observation field."""
    if alarm_type == ALARM_TEMPERATURE:
        lines = []
        for dt, (temp, temp_time, duration) in sorted(detail["daily"].items()):
            when = temp_time or dt.isoformat()
            dur_text = f", {duration:.1f} min above threshold" if duration is not None else ""
            if temp is not None:
                lines.append(f"{when}: max temperature {temp:.1f}°C (SEVERE{dur_text})")
            else:
                lines.append(f"{when}: SEVERE (temperature unavailable{dur_text})")
        return "\n".join(lines)

    if alarm_type == ALARM_JUMP_DROP:
        events = sorted(detail["events"], key=lambda r: (r.get("dt") or "", r.get("time_before") or ""))
        header = f"{len(events)} jump/drop event(s):"
        lines = [header]
        for ev in events:
            etype = ev.get("event_type")
            before = ev.get("soc_before")
            after = ev.get("soc_after")
            change = ev.get("soc_change")
            when = ev.get("time_before") or ev.get("dt")
            lines.append(f"  {when}: {etype} {before}% → {after}% (Δ{change}%)")
        return "\n".join(lines)

    if alarm_type == ALARM_VOLTAGE_IMBALANCE:
        lines = []
        for dt, (pack, diff, diff_time, duration) in sorted(detail["daily"].items()):
            when = diff_time or dt.isoformat()
            dur_text = f", {duration:.1f} min in high-diff state" if duration is not None else ""
            lines.append(f"{when}: pack {pack} diff {diff:.3f}V (threshold {VOLTAGE_DIFF_THRESHOLD}V{dur_text})")
        return "\n".join(lines)

    if alarm_type == ALARM_SOC_IMBALANCE:
        lines = []
        for dt, row in sorted(detail["daily"].items()):
            pack = (row.get("max_imbalance_pack") or "?").upper()
            diff = row.get("soc_pack_diff")
            min_soc = row.get("min_soc")
            max_soc = row.get("max_soc")
            when = row.get("diff_time") or dt.isoformat()
            lines.append(
                f"{when}: pack {pack} SOC diff {diff}% (min {min_soc}%, max {max_soc}%)"
            )
        return "\n".join(lines)

    return ""


class Command(BaseCommand):
    help = "Auto-generate battery intervention logs from sustained high-temp / SOC / voltage alerts."

    def add_arguments(self, parser):
        parser.add_argument(
            "--start", type=str, default=None,
            help="Backfill start date YYYY-MM-DD (inclusive). Defaults to yesterday if omitted.",
        )
        parser.add_argument(
            "--end", type=str, default=None,
            help="Backfill end date YYYY-MM-DD (inclusive). Defaults to yesterday if omitted.",
        )
        parser.add_argument(
            "--skip-email", action="store_true",
            help="Don't send the creation alert email — use this for historical backfills.",
        )
        parser.add_argument(
            "--include-open", action="store_true",
            help="Create logs even if the vehicle already has an open log for the alarm "
                 "(only skips an existing log for the same vehicle, alarm and date).",
        )

    def handle(self, *args, **options):
        vehicle_lookup = {
            v.registration_number: v
            for v in Vehicle.objects.select_related("model").all()
        }

        yesterday = timezone.localdate() - timedelta(days=1)
        if options.get("start") or options.get("end"):
            range_start = (
                datetime.strptime(options["start"], "%Y-%m-%d").date()
                if options.get("start") else yesterday
            )
            range_end = (
                datetime.strptime(options["end"], "%Y-%m-%d").date()
                if options.get("end") else yesterday
            )
        else:
            range_start = range_end = yesterday

        skip_email = options.get("skip_email", False)
        include_open = options.get("include_open", False)

        total_created = total_skipped = total_beyond_top_n = 0
        day = range_start
        while day <= range_end:
            created, skipped, beyond_top_n = self._process_day(day, vehicle_lookup, skip_email, include_open)
            total_created += created
            total_skipped += skipped
            total_beyond_top_n += beyond_top_n
            self.stdout.write(
                f"{day}: {created} created, {skipped} skipped (already open), "
                f"{beyond_top_n} skipped (beyond top {TOP_N_PER_ALARM})."
            )
            day += timedelta(days=1)

        self.stdout.write(
            self.style.SUCCESS(
                f"Auto intervention scan complete for {range_start} to {range_end}: "
                f"{total_created} created, {total_skipped} skipped (already open), "
                f"{total_beyond_top_n} skipped (beyond top {TOP_N_PER_ALARM})."
            )
        )

    def _process_day(self, target_date, vehicle_lookup, skip_email, include_open=False):
        start_date = target_date - timedelta(days=WINDOW_DAYS - 1)

        created_count = 0
        skipped_count = 0
        beyond_top_n_count = 0

        for spv, vendor in SPV_VENDOR_MAP.items():
            try:
                temp_rows = _fetch_all("high-temperature", spv, vendor, start_date, target_date)
                jump_rows = _fetch_all("soc-jump-drop", spv, vendor, start_date, target_date)
                volt_rows = _fetch_all("voltage-differential", spv, vendor, start_date, target_date)
                soc_rows = _fetch_all("soc-imbalance", spv, vendor, start_date, target_date)
            except Exception as exc:
                logger.error(f"[AutoIntervention] Failed to fetch data for {spv}/{vendor} on {target_date}: {exc}")
                self.stderr.write(self.style.ERROR(f"Failed to fetch data for {spv}/{vendor} on {target_date}: {exc}"))
                continue

            candidates: dict[str, dict[str, dict]] = {
                ALARM_TEMPERATURE: _detect_high_temperature(temp_rows, target_date),
                ALARM_JUMP_DROP: _detect_jump_drop(jump_rows, target_date),
                ALARM_VOLTAGE_IMBALANCE: _detect_voltage_imbalance(volt_rows, target_date),
                ALARM_SOC_IMBALANCE: _detect_soc_imbalance(soc_rows, target_date),
            }

            for alarm_type, vehicles in candidates.items():
                ranked = sorted(
                    vehicles.items(),
                    key=lambda item: _severity_rank(alarm_type, item[1]),
                    reverse=True,
                )
                top_vehicles = ranked[:TOP_N_PER_ALARM]
                beyond_top_n_count += max(0, len(ranked) - TOP_N_PER_ALARM)

                for vehicle_number, detail in top_vehicles:
                    depot = detail["depot"]
                    existing = BatteryInterventionLog.objects.filter(
                        vehicle_number=vehicle_number,
                        alarm_type=alarm_type,
                    )
                    if include_open:
                        already_open = existing.filter(issue_reported_date=target_date).exists()
                    else:
                        already_open = existing.exclude(status__in=OPEN_STATUSES_EXCLUDED).exists()

                    if already_open:
                        skipped_count += 1
                        continue

                    vehicle_master = vehicle_lookup.get(vehicle_number)
                    project_depot = vehicle_master.depot if vehicle_master else None
                    vehicle_model = str(vehicle_master.model) if vehicle_master and vehicle_master.model else None

                    log = BatteryInterventionLog(
                        issue_reported_date=target_date,
                        vehicle_number=vehicle_number,
                        alarm_type=alarm_type,
                        severity=SEVERITY_BY_ALARM[alarm_type],
                        depot=depot or spv,
                        project_depot=project_depot,
                        vehicle_model=vehicle_model,
                        status="open",
                        issue=_issue_text(alarm_type, vehicle_number, start_date, target_date),
                        observation=_observation_text(alarm_type, detail),
                    )
                    log.save()
                    created_count += 1

                    self.stdout.write(
                        f"Created {log.issue_id} — {vehicle_number} / {alarm_type} ({depot or spv}) [{target_date}]"
                    )

                    if not skip_email:
                        try:
                            result = cns_email_service.send_battery_intervention_alert(log)
                            if not result.get("success"):
                                logger.error(
                                    f"[AutoIntervention] Alert email failed for {log.issue_id}: {result}"
                                )
                        except Exception as exc:
                            logger.exception(
                                f"[AutoIntervention] Exception sending alert email for {log.issue_id}: {exc}"
                            )

        return created_count, skipped_count, beyond_top_n_count
