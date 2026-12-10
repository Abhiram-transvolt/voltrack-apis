"""
The one list of alarm types for battery intervention logs.

The manual form, the daily auto-scan, every filter and every screen use this list, so a problem
has one stored value and one display name. The database keeps the stored value (e.g.
``temperature_overheating``); people always see the display name ("Temperature/Overheating").

Keep this module free of model/view imports so any app can import it.
"""
import re

# (stored value, display name). "other" is last: the form asks for free text and stores what was typed.
ALARM_TYPE_CHOICES = [
    ('thermal_runaway', 'Thermal Runaway'),
    ('bms_fault', 'BMS Fault'),
    ('cell_imbalance', 'Cell Imbalance'),
    ('overcharge', 'Overcharge'),
    ('over_discharge', 'Over-discharge'),
    ('capacity_degradation', 'Capacity Degradation'),
    ('leakage', 'Leakage'),
    ('physical_damage', 'Physical Damage'),
    ('temperature_overheating', 'Temperature/Overheating'),
    ('insulation_failure', 'Insulation Failure'),
    ('voltage_imbalance', 'Voltage Imbalance'),
    ('soc_imbalance', 'SOC Imbalance'),
    ('soc_jump_drop', 'SOC Jumps/Drops'),
    ('other', 'Other'),
]

ALARM_LABELS = dict(ALARM_TYPE_CHOICES)

# Older spellings that mean one of the values above. New logs never store these; rows saved before
# the list was unified may still hold them until they are tidied.
LEGACY_ALARM_ALIASES = {
    'temperature': 'temperature_overheating',
}


def _key(value):
    return re.sub(r'[\s_]+', '_', (value or '').strip().lower())


# Display names typed by hand ("Thermal Runaway") also resolve to their stored value.
_BY_LABEL = {_key(label): value for value, label in ALARM_TYPE_CHOICES}


def normalise_alarm(value):
    """The stored value for ``value`` ('Thermal Runaway' -> 'thermal_runaway', 'temperature' ->
    'temperature_overheating'). Free text that is not in the list comes back unchanged (trimmed)."""
    raw = (value or '').strip()
    key = _key(raw)
    if not key:
        return ''
    if key in ALARM_LABELS:
        return key
    if key in LEGACY_ALARM_ALIASES:
        return LEGACY_ALARM_ALIASES[key]
    return _BY_LABEL.get(key, raw)


def alarm_label(value):
    """What to show for an alarm: its display name, or the text itself when it is free text."""
    stored = normalise_alarm(value)
    if not stored:
        return ''
    return ALARM_LABELS.get(stored) or stored


def alarm_spellings(value):
    """Every way ``value`` may be spelled in the database (stored value, display name, old aliases),
    for filtering: choosing 'Temperature/Overheating' must also find rows still saved as 'temperature'."""
    stored = normalise_alarm(value)
    if not stored:
        return []
    spellings = {stored, alarm_label(stored)}
    spellings.update(alias for alias, target in LEGACY_ALARM_ALIASES.items() if target == stored)
    return sorted(spellings)


def alarm_filter_options(db_values):
    """(stored value, display name) pairs for a filter: the full list, then any free-text values
    found in the data that are not on it, with legacy spellings folded into their stored value."""
    known = set(ALARM_LABELS)
    extras = {}
    for raw in db_values:
        stored = normalise_alarm(raw)
        if stored and stored not in known:
            extras.setdefault(stored.lower(), stored)
    options = [(value, label) for value, label in ALARM_TYPE_CHOICES]
    options += [(v, v) for v in sorted(extras.values(), key=str.lower)]
    return options
