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

alarm_type values ('temperature_overheating', 'soc_jump_drop',
'voltage_imbalance', 'soc_imbalance') are values from the single alarm list in
vehicle/alarm_types.py, the same ones the manual form uses.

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
import re
from collections import defaultdict
from datetime import datetime, timedelta

import requests
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from dashboard.models.vehicleTypeMaster.vehicleMaster import Vehicle
from dashboard.services.project_onboarding import refresh_projects
from email_service.services.emailservice import cns_email_service
from vehicle.models.batteryInterventionLogs import (
    BatteryInterventionLog,
    InterventionDetectionRule,
    InterventionStatusChange,
)
from vehicle.service.intervention_rules import (
    alarm_label,
    flag_failed_fixes,
    last_resolved_occurrence,
    open_logs_for,
)
from vehicle.vendor_spv_list import SPV_VENDOR_MAP

logger = logging.getLogger("mis.pipeline")

# Fallback defaults. The values actually used come from InterventionDetectionRule
# (editable in the admin) and are recorded on every log's ``evidence``.
WINDOW_DAYS = 3
JUMP_DROP_THRESHOLD = 5
TOP_N_PER_ALARM = 10

ALARM_TEMPERATURE = "temperature_overheating"
ALARM_JUMP_DROP = "soc_jump_drop"
ALARM_VOLTAGE_IMBALANCE = "voltage_imbalance"
ALARM_SOC_IMBALANCE = "soc_imbalance"

# Severity scales with how bad the worst reading was, instead of being fixed per alarm type:
# a breach is "high" and becomes "critical" once the worst reading reaches these levels.
TEMP_CRITICAL_C = 50.0          # peak max_temperature
JUMP_DROP_CRITICAL_COUNT = 15   # jump/drop events in the window
VOLTAGE_CRITICAL_V = 0.20       # largest pack voltage difference
SOC_DIFF_CRITICAL_PCT = 30.0    # largest pack SOC difference


def _severity_for(alarm_type: str, detail: dict) -> tuple[str, str]:
    """Return (severity, reason) from the worst reading in the window."""
    worst = _severity_rank(alarm_type, detail)
    if alarm_type == ALARM_TEMPERATURE:
        critical, label, unit = worst >= TEMP_CRITICAL_C, "peak temperature", "°C"
        limit = TEMP_CRITICAL_C
    elif alarm_type == ALARM_JUMP_DROP:
        critical, label, unit = worst >= JUMP_DROP_CRITICAL_COUNT, "jump/drop events", ""
        limit = JUMP_DROP_CRITICAL_COUNT
    elif alarm_type == ALARM_VOLTAGE_IMBALANCE:
        critical, label, unit = worst >= VOLTAGE_CRITICAL_V, "largest pack voltage difference", "V"
        limit = VOLTAGE_CRITICAL_V
    elif alarm_type == ALARM_SOC_IMBALANCE:
        critical, label, unit = worst >= SOC_DIFF_CRITICAL_PCT, "largest pack SOC difference", "%"
        limit = SOC_DIFF_CRITICAL_PCT
    else:
        return "high", "default for this alarm type"
    if critical:
        return "critical", f"{label} {worst:g}{unit} reached the critical level ({limit:g}{unit})"
    return "high", f"{label} {worst:g}{unit} is below the critical level ({limit:g}{unit})"

# Priority of automatic tickets: P1 = high, P2 = medium, P3 = low.
PRIORITY_BY_ALARM = {
    ALARM_TEMPERATURE: "p1",
    ALARM_JUMP_DROP: "p2",
    ALARM_VOLTAGE_IMBALANCE: "p2",
    ALARM_SOC_IMBALANCE: "p2",
}
PRIORITY_RANK = {"p1": 1, "p2": 2, "p3": 3}          # lower is more urgent
TEMP_SHORT_SPIKE_MIN = 10.0     # longest spell above the limit shorter than this -> P3 (a spike)
VOLTAGE_P2_MIN_V = 0.20         # worst pack gap below 200 mV -> P3


def _priority_for(alarm_type: str, detail: dict) -> tuple[str, str]:
    """Return (priority, reason) for an automatic ticket."""
    base = PRIORITY_BY_ALARM.get(alarm_type, "p2")

    if alarm_type == ALARM_TEMPERATURE:
        sessions = [s for s in (_to_float(r.get("high_temp_longest_session_min"))
                                for r in detail.get("rows", {}).values()) if s is not None]
        if not sessions:
            return base, "temperature alarm; the API gave no session length"
        longest = max(sessions)
        if longest < TEMP_SHORT_SPIKE_MIN:
            return "p3", (f"longest spell above the limit was {longest:g} min, under "
                          f"{TEMP_SHORT_SPIKE_MIN:g} min (short spike)")
        return base, f"longest spell above the limit was {longest:g} min"

    if alarm_type == ALARM_VOLTAGE_IMBALANCE:
        worst_mv = _severity_rank(alarm_type, detail) * 1000
        if worst_mv < VOLTAGE_P2_MIN_V * 1000:
            return "p3", f"worst pack gap {worst_mv:g} mV is under {VOLTAGE_P2_MIN_V * 1000:g} mV"
        return base, f"worst pack gap {worst_mv:g} mV is {VOLTAGE_P2_MIN_V * 1000:g} mV or more"

    return base, "default for this alarm type"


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


def _consecutive_window(dates: set, target_date, window_days: int = WINDOW_DAYS) -> bool:
    """True if target_date and the window_days-1 days before it are all in dates."""
    needed = {target_date - timedelta(days=i) for i in range(window_days)}
    return needed.issubset(dates)


def _detect_high_temperature(rows: list[dict], target_date, window_days: int = WINDOW_DAYS) -> dict[str, dict]:
    """Vehicles with status == SEVERE on all 3 consecutive days.

    Returns {reg: {'depot': ..., 'daily': {date: (max_temperature, max_temp_time, high_temp_duration)}}}.
    """
    dates_by_vehicle: dict[str, dict] = defaultdict(dict)
    rows_by_vehicle: dict[str, dict] = defaultdict(dict)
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
        rows_by_vehicle[reg][dt] = row
        depot_by_vehicle[reg] = row.get("spv") or row.get("depot")

    return {
        reg: {"depot": depot_by_vehicle[reg], "daily": daily, "rows": rows_by_vehicle[reg]}
        for reg, daily in dates_by_vehicle.items()
        if _consecutive_window(set(daily.keys()), target_date, window_days)
    }


def _detect_jump_drop(rows: list[dict], target_date, threshold: int = JUMP_DROP_THRESHOLD) -> dict[str, dict]:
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
        if len(events) > threshold
    }


VOLTAGE_DIFF_THRESHOLD = 0.05  # volts — any pack's diff above this counts as an imbalance day


def _detect_voltage_imbalance(
    rows: list[dict], target_date, window_days: int = WINDOW_DAYS, diff_threshold: float = None
) -> dict[str, dict]:
    """Vehicles where any of pack_a/b/c_diff > VOLTAGE_DIFF_THRESHOLD on all 3
    consecutive days.

    A vehicle/day can have multiple rows (one per pack a/b/c) — the row with
    the largest qualifying pack diff represents that day.
    Returns {reg: {'depot': ..., 'daily': {date: (pack, diff, diff_time, high_diff_duration_min)}}}.
    """
    if diff_threshold is None:
        diff_threshold = VOLTAGE_DIFF_THRESHOLD
    dates_by_vehicle: dict[str, dict] = defaultdict(dict)
    rows_by_vehicle: dict[str, dict] = defaultdict(dict)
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
        if best_pack is None or best_diff <= diff_threshold:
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
            rows_by_vehicle[reg][dt] = row
        depot_by_vehicle[reg] = row.get("spv")

    return {
        reg: {"depot": depot_by_vehicle[reg], "daily": daily, "rows": rows_by_vehicle[reg]}
        for reg, daily in dates_by_vehicle.items()
        if _consecutive_window(set(daily.keys()), target_date, window_days)
    }


def _detect_soc_imbalance(rows: list[dict], target_date, window_days: int = WINDOW_DAYS) -> dict[str, dict]:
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
        if _consecutive_window(set(daily.keys()), target_date, window_days)
    }


def _short_date_range(start_date, end_date) -> str:
    """'4–6 Dec', '30 Nov – 2 Dec' or '6 Dec' (a day with no leading zero)."""
    if start_date == end_date:
        return f"{end_date.day} {end_date:%b}"
    if (start_date.year, start_date.month) == (end_date.year, end_date.month):
        return f"{start_date.day}–{end_date.day} {end_date:%b}"
    return f"{start_date.day} {start_date:%b} – {end_date.day} {end_date:%b}"


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _headline_detail(alarm_type: str, detail: dict) -> str:
    """The key numbers for the headline, e.g. 'peak 52.4°C, 3 days running'."""
    if alarm_type == ALARM_JUMP_DROP:
        events = detail["events"]
        jumps = sum(1 for e in events if e.get("event_type") == "jump")
        drops = len(events) - jumps
        changes = [abs(c) for c in (_to_float(e.get("soc_change")) for e in events) if c is not None]
        text = f"{len(events)} jump/drop events ({jumps} jump{'s' if jumps != 1 else ''}, "                f"{drops} drop{'s' if drops != 1 else ''})"
        if changes:
            text += f", largest {max(changes):g}%"
        return text

    days = len(detail["daily"])
    running = f"{days} day{'s' if days != 1 else ''} running"

    if alarm_type == ALARM_TEMPERATURE:
        temps = [t for t, _, _ in detail["daily"].values() if t is not None]
        return f"peak {max(temps):.1f}°C, {running}" if temps else running

    if alarm_type == ALARM_VOLTAGE_IMBALANCE:
        pack, diff, _, _ = max(detail["daily"].values(), key=lambda v: v[1])
        return f"pack {pack} {diff:.3f}V apart, {running}"

    if alarm_type == ALARM_SOC_IMBALANCE:
        best = max(detail["daily"].values(), key=lambda row: _to_float(row.get("soc_pack_diff")) or 0.0)
        diff = _to_float(best.get("soc_pack_diff"))
        pack = (best.get("max_imbalance_pack") or "").upper()
        label = f"pack {pack} " if pack else ""
        return f"{label}{diff:g}% SOC apart, {running}" if diff is not None else running

    return running


def _issue_text(alarm_type: str, vehicle_number: str, start_date, end_date, detail: dict = None) -> str:
    """One-line headline: 'MH04LY9710 · High temperature · peak 52.4°C, 3 days running (4–6 Dec)'."""
    parts = [vehicle_number, alarm_label(alarm_type) or alarm_type]
    if detail:
        parts.append(f"{_headline_detail(alarm_type, detail)} ({_short_date_range(start_date, end_date)})")
    else:
        parts.append(_short_date_range(start_date, end_date))
    return " · ".join(parts)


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


def _readings_text(alarm_type: str, detail: dict, voltage_threshold: float = None) -> str:
    """Build a human-readable line-per-day/event breakdown of the actual
    readings that triggered this intervention. Stored under the headline in the issue field."""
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
        voltage_threshold = VOLTAGE_DIFF_THRESHOLD if voltage_threshold is None else voltage_threshold
        lines = []
        for dt, (pack, diff, diff_time, duration) in sorted(detail["daily"].items()):
            when = diff_time or dt.isoformat()
            dur_text = f", {duration:.1f} min in high-diff state" if duration is not None else ""
            lines.append(f"{when}: pack {pack} diff {diff:.3f}V (threshold {voltage_threshold}V{dur_text})")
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


def _fmt_number(value, unit: str = "") -> str | None:
    number = _to_float(value)
    return None if number is None else f"{number:g}{unit}"


def _clock(value, seconds: bool = False) -> str:
    """'2026-12-09T03:38:13' or '2026-12-09 03:38:13.000' -> '03:38' (or '03:38:13'); anything else as given."""
    text = str(value or "")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).strftime("%H:%M:%S" if seconds else "%H:%M")
        except ValueError:
            continue
    return text


def _longest_session_text(row: dict, prefix: str) -> str | None:
    """'longest continuous session 110 min (03:38–05:28, not charging)' from the API's
    {prefix}_longest_session_* columns, or None when the API gave no session."""
    minutes = _fmt_number(row.get(f"{prefix}_longest_session_min"), " min")
    if minutes is None:
        return None
    extras = []
    start, end = row.get(f"{prefix}_longest_session_start"), row.get(f"{prefix}_longest_session_end")
    if start or end:
        extras.append(f"{_clock(start) or '?'}–{_clock(end) or '?'}")
    status = row.get(f"{prefix}_longest_session_status")
    if status:
        extras.append(str(status).replace("_", " "))
    return f"longest continuous session {minutes}" + (f" ({', '.join(extras)})" if extras else "")


def _observation_text(alarm_type: str, detail: dict) -> str:
    """The extra context the analytics API returns beyond the readings that raised the
    alarm (session lengths, charging state, pack-wise values), for the observation field."""
    lines = []

    if alarm_type == ALARM_TEMPERATURE:
        for dt, row in sorted(detail.get("rows", {}).items()):
            parts = []
            min_temp = _fmt_number(row.get("min_temperature"), "°C")
            if min_temp:
                parts.append(f"min temperature {min_temp}")
            count = _fmt_number(row.get("high_temp_readings_count"))
            if count:
                parts.append(f"{count} high-temperature readings")
            session = _longest_session_text(row, "high_temp")
            if session:
                parts.append(session)
            packs = []
            for pack in ("a", "b", "c"):
                peak = _fmt_number(row.get(f"max_temp_pack_{pack}"), "°C")
                if peak is None:
                    continue
                low = _fmt_number(row.get(f"min_temp_pack_{pack}"), "°C")
                when = row.get(f"max_temp_time_pack_{pack}")
                text = f"{pack.upper()} max {peak}" + (f" at {_clock(when)}" if when else "")
                packs.append(text + (f", min {low}" if low else ""))
            if packs:
                parts.append("pack-wise: " + "; ".join(packs))
            if row.get("battery_id"):
                parts.append(f"battery {row['battery_id']}")
            if parts:
                lines.append(f"{dt.isoformat()}: " + ", ".join(parts))

    elif alarm_type == ALARM_JUMP_DROP:
        events = sorted(detail["events"], key=lambda r: (r.get("dt") or "", r.get("time_before") or ""))
        by_status = defaultdict(int)
        for ev in events:
            by_status[str(ev.get("charging_status") or "unknown").replace("_", " ")] += 1
        if by_status:
            lines.append("Charging status: " + ", ".join(f"{k} ×{v}" for k, v in sorted(by_status.items())))
        for ev in events:
            parts = []
            rate = _fmt_number(ev.get("rate_per_minute"), "%/min")
            if rate:
                parts.append(f"rate {rate}")
            seconds = _fmt_number(ev.get("time_delta_seconds"), "s")
            if seconds:
                parts.append(f"over {seconds}")
            if ev.get("charging_status"):
                parts.append(str(ev["charging_status"]).replace("_", " "))
            if not parts:
                continue
            start = ev.get("time_before") or ev.get("dt")
            span = f"{start} → {_clock(ev['time_after'], seconds=True)}" if ev.get("time_after") else f"{start}"
            lines.append(f"  {span}: {ev.get('event_type')}, " + ", ".join(parts))

    elif alarm_type == ALARM_VOLTAGE_IMBALANCE:
        for dt, row in sorted(detail.get("rows", {}).items()):
            parts = []
            packs = []
            for pack in ("a", "b", "c"):
                high = _fmt_number(row.get(f"pack_{pack}_max_cell_volt"), "V")
                low = _fmt_number(row.get(f"pack_{pack}_min_cell_volt"), "V")
                if high is None and low is None:
                    continue
                text = f"{pack.upper()} cells {low or '?'}–{high or '?'}"
                when = row.get(f"pack_{pack}_diff_time")
                packs.append(text + (f" at {_clock(when)}" if when else ""))
            if packs:
                parts.append("pack-wise: " + "; ".join(packs))
            if row.get("max_imbalance_pack"):
                parts.append(f"worst pack per API {str(row['max_imbalance_pack']).upper()}")
            count = _fmt_number(row.get("high_diff_count"))
            if count:
                parts.append(f"{count} high-diff readings")
            session = _longest_session_text(row, "high_diff")
            if session:
                parts.append(session)
            if parts:
                lines.append(f"{dt.isoformat()}: " + ", ".join(parts))

    elif alarm_type == ALARM_SOC_IMBALANCE:
        for dt, row in sorted(detail["daily"].items()):
            parts = []
            socs = [f"{pack.upper()} {value}" for pack in ("a", "b", "c")
                    if (value := _fmt_number(row.get(f"pack_{pack}_soc"), "%"))]
            if socs:
                parts.append("pack SOC " + ", ".join(socs))
            duration = _fmt_number(row.get("imbalance_duration_min"), " min")
            if duration:
                parts.append(f"imbalanced for {duration} in total")
            session = _longest_session_text(row, "imbalance")
            if session:
                parts.append(session)
            if parts:
                lines.append(f"{dt.isoformat()}: " + ", ".join(parts))

    return "\n".join(lines)


def _occurrence_note(alarm_type: str, target_date) -> str:
    """Status-history line for a repeat on an open ticket: 'Temperature/Overheating recorded on 09 Dec 2026 · Auto-generated'."""
    return f"{alarm_label(alarm_type) or alarm_type} recorded on {target_date:%d %b %Y} · Auto-generated"


MAX_OCCURRENCE_BLOCKS = 7   # newest auto-added occurrence blocks kept in a ticket's observation


def _day_only(alarm_type: str, detail: dict, target_date) -> dict:
    """The part of a detection that belongs to target_date alone. The detection window overlaps
    the previous days, so a repeat would otherwise list the same readings up to 3 times."""
    if alarm_type == ALARM_JUMP_DROP:
        return {**detail, "events": [e for e in detail["events"] if _parse_date(e.get("dt")) == target_date]}
    return {
        **detail,
        "daily": {d: v for d, v in detail.get("daily", {}).items() if d == target_date},
        "rows": {d: v for d, v in detail.get("rows", {}).items() if d == target_date},
    }


def _trim_line(count: int) -> str:
    return f"--- {count} earlier auto-detected occurrence(s) not shown; see the status history ---"


def _record_occurrence(log, alarm_type: str, target_date, detail: dict, voltage_threshold: float) -> bool:
    """Add a new occurrence to a ticket that is still open instead of raising a duplicate: append
    that day's readings to its observation and note it in the status history. Returns False when
    the ticket already covers this date (raised that day or later, or recorded by an earlier run)."""
    note = _occurrence_note(alarm_type, target_date)
    if (log.issue_reported_date and target_date <= log.issue_reported_date) \
            or log.status_history.filter(note__startswith=note).exists():
        return False

    day = _day_only(alarm_type, detail, target_date)
    block = "\n".join(filter(None, [
        f"--- New occurrence on {target_date:%d %b %Y} (auto-detected) ---",
        _readings_text(alarm_type, day, voltage_threshold) if (day.get("daily") or day.get("events")) else
        "Still detected over the window; no new readings on this day.",
        _observation_text(alarm_type, day),
    ]))

    # Keep only the newest MAX_OCCURRENCE_BLOCKS blocks. Only text that still exactly matches what
    # the scan wrote is removed, so anything a person typed into the observation is never cut.
    evidence = dict(log.evidence or {})
    blocks = list(evidence.get("occurrence_blocks", []))
    trimmed = int(evidence.get("occurrences_trimmed", 0))
    observation = (log.observation or "").rstrip()
    if trimmed:
        observation = observation.replace(_trim_line(trimmed), "", 1)
    observation = f"{observation.rstrip()}\n\n{block}" if observation.strip() else block
    blocks.append(block)
    while len(blocks) > MAX_OCCURRENCE_BLOCKS:
        oldest = blocks.pop(0)
        trimmed += 1
        observation = observation.replace(oldest, "", 1)
    if trimmed:
        first = observation.find(blocks[0]) if blocks else -1
        line = _trim_line(trimmed)
        observation = (f"{observation[:first]}{line}\n\n{observation[first:]}" if first >= 0
                       else f"{observation}\n\n{line}")
    observation = re.sub(r"\n{3,}", "\n\n", observation).strip()   # tidy gaps left by removed blocks
    evidence.update(occurrence_blocks=blocks, occurrences_trimmed=trimmed)
    changes = {"observation": observation, "evidence": evidence, "updated_at": timezone.now()}

    # A repeat can make an automatic ticket more urgent, never less. Automatic tickets raised before
    # priority existed get one on their first repeat. Manual tickets keep no priority.
    priority, _ = _priority_for(alarm_type, detail)
    if log.priority and PRIORITY_RANK[priority] < PRIORITY_RANK.get(log.priority, 99):
        changes["priority"] = priority
        note += f" · priority raised to {priority.upper()}"
    elif not log.priority and log.source == "auto":
        changes["priority"] = priority
        note += f" · priority set to {priority.upper()}"

    with transaction.atomic():
        # update() rather than save(): this is not an edit by a person, so none of the
        # save-time side effects (status trail, closure defaults, emails) should fire.
        BatteryInterventionLog.objects.filter(pk=log.pk).update(**changes)
        InterventionStatusChange.objects.create(
            log=log, from_status=log.status, to_status=log.status, changed_by=None, note=note,
        )
    return True


def _evidence(alarm_type: str, detail: dict, cfg: dict, severity_reason: str,
              priority_reason: str = None) -> dict:
    """What triggered a log and the thresholds in force, stored on the log for later audit."""
    evidence = {
        "rule": cfg,
        "severity_reason": severity_reason,
        "priority_reason": priority_reason,
        "worst_reading": _severity_rank(alarm_type, detail),
    }
    if alarm_type == ALARM_JUMP_DROP:
        evidence["event_count"] = len(detail["events"])
    else:
        evidence["days_breached"] = sorted(d.isoformat() for d in detail["daily"])
    return evidence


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
        refresh_projects(force=True)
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

        rule = InterventionDetectionRule.get_solo()
        cfg = {
            "window_days": rule.window_days,
            "jump_drop_threshold": rule.jump_drop_threshold,
            "voltage_diff_threshold": rule.voltage_diff_threshold,
            "top_n_per_alarm": rule.top_n_per_alarm,
        }
        self.stdout.write(f"Detection rule in force: {cfg}")

        total_created = total_updated = total_skipped = total_beyond_top_n = 0
        self.not_in_master: set[str] = set()
        day = range_start
        while day <= range_end:
            created, updated, skipped, beyond_top_n = self._process_day(
                day, vehicle_lookup, skip_email, include_open, cfg)
            total_created += created
            total_updated += updated
            total_skipped += skipped
            total_beyond_top_n += beyond_top_n
            self.stdout.write(
                f"{day}: {created} created, {updated} added to an open ticket, {skipped} skipped (already recorded), "
                f"{beyond_top_n} skipped (beyond top {cfg['top_n_per_alarm']})."
            )
            day += timedelta(days=1)

        if self.not_in_master:
            logger.warning(
                "[AutoIntervention] %d vehicle(s) not found in the vehicle master, so depot/model are blank: %s",
                len(self.not_in_master), ", ".join(sorted(self.not_in_master)),
            )
            self.stdout.write(self.style.WARNING(
                f"{len(self.not_in_master)} vehicle(s) not in the vehicle master (depot/model left blank): "
                + ", ".join(sorted(self.not_in_master))
            ))

        self.stdout.write(
            self.style.SUCCESS(
                f"Auto intervention scan complete for {range_start} to {range_end}: "
                f"{total_created} created, {total_updated} added to an open ticket, "
                f"{total_skipped} skipped (already recorded), "
                f"{total_beyond_top_n} skipped (beyond top {cfg['top_n_per_alarm']})."
            )
        )

    def _process_day(self, target_date, vehicle_lookup, skip_email, include_open=False, cfg=None):
        cfg = cfg or {
            "window_days": WINDOW_DAYS,
            "jump_drop_threshold": JUMP_DROP_THRESHOLD,
            "voltage_diff_threshold": VOLTAGE_DIFF_THRESHOLD,
            "top_n_per_alarm": TOP_N_PER_ALARM,
        }
        if not hasattr(self, "not_in_master"):
            self.not_in_master = set()
        window_days = cfg["window_days"]
        top_n = cfg["top_n_per_alarm"]
        start_date = target_date - timedelta(days=window_days - 1)

        created_count = 0
        updated_count = 0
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
                ALARM_TEMPERATURE: _detect_high_temperature(temp_rows, target_date, window_days),
                ALARM_JUMP_DROP: _detect_jump_drop(jump_rows, target_date, cfg["jump_drop_threshold"]),
                ALARM_VOLTAGE_IMBALANCE: _detect_voltage_imbalance(
                    volt_rows, target_date, window_days, cfg["voltage_diff_threshold"]),
                ALARM_SOC_IMBALANCE: _detect_soc_imbalance(soc_rows, target_date, window_days),
            }

            for alarm_type, vehicles in candidates.items():
                ranked = sorted(
                    vehicles.items(),
                    key=lambda item: _severity_rank(alarm_type, item[1]),
                    reverse=True,
                )
                # Every flagged vehicle is checked for an open ticket, so a repeat is recorded even when
                # the vehicle has dropped out of the top N; only new tickets are limited to the top N.
                for rank, (vehicle_number, detail) in enumerate(ranked):
                    depot = detail["depot"]
                    # Match the whole alarm family, not just the exact name: a manually opened
                    # "temperature_overheating" is the same problem as an auto "temperature".
                    existing = open_logs_for(vehicle_number, alarm_type, include_closed=True)
                    if include_open:
                        if rank >= top_n:
                            beyond_top_n_count += 1
                            continue
                        if existing.filter(issue_reported_date=target_date).exists():
                            skipped_count += 1
                            continue
                    else:
                        # Still open for the same problem: record the new occurrence on that ticket
                        # instead of raising a duplicate.
                        open_log = (existing.exclude(status__in=OPEN_STATUSES_EXCLUDED)
                                    .order_by("-issue_reported_date", "-id").first())
                        if open_log is not None:
                            if _record_occurrence(open_log, alarm_type, target_date, detail,
                                                  cfg["voltage_diff_threshold"]):
                                updated_count += 1
                                self.stdout.write(
                                    f"Updated {open_log.issue_id} — new {alarm_type} occurrence for "
                                    f"{vehicle_number} [{target_date}]"
                                )
                            else:
                                skipped_count += 1
                            continue

                    if rank >= top_n:
                        beyond_top_n_count += 1
                        continue

                    vehicle_master = vehicle_lookup.get(vehicle_number)
                    if vehicle_master is None:
                        self.not_in_master.add(vehicle_number)
                    project_depot = vehicle_master.depot if vehicle_master else None
                    vehicle_model = str(vehicle_master.model) if vehicle_master and vehicle_master.model else None

                    severity, severity_reason = _severity_for(alarm_type, detail)
                    priority, priority_reason = _priority_for(alarm_type, detail)
                    previous = last_resolved_occurrence(vehicle_number, alarm_type, target_date)

                    log = BatteryInterventionLog(
                        issue_reported_date=target_date,
                        vehicle_number=vehicle_number,
                        alarm_type=alarm_type,
                        severity=severity,
                        priority=priority,
                        source="auto",
                        recurrence_of=previous,
                        detection_window_start=start_date,
                        detection_window_end=target_date,
                        evidence=_evidence(alarm_type, detail, cfg, severity_reason, priority_reason),
                        depot=depot or spv,
                        project_depot=project_depot,
                        vehicle_model=vehicle_model,
                        status="open",
                        issue="\n".join(filter(None, [
                            _issue_text(alarm_type, vehicle_number, start_date, target_date, detail),
                            _readings_text(alarm_type, detail, cfg["voltage_diff_threshold"]),
                        ])),
                        observation=_observation_text(alarm_type, detail) or None,
                    )
                    log.save()
                    created_count += 1

                    # The same problem returning soon after a fix means that fix did not hold.
                    try:
                        flag_failed_fixes(log)
                    except Exception as exc:
                        logger.exception(
                            f"[AutoIntervention] Could not flag earlier fix for {log.issue_id}: {exc}"
                        )

                    self.stdout.write(
                        f"Created {log.issue_id} — {vehicle_number} / {alarm_type} [{severity}, {priority.upper()}] "
                        f"({depot or spv}) [{target_date}]"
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

        return created_count, updated_count, skipped_count, beyond_top_n_count
