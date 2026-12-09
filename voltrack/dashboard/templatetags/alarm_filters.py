from django import template

from vehicle.alarm_types import alarm_label as _alarm_label, normalise_alarm as _normalise_alarm

register = template.Library()


@register.filter
def alarm_label(value):
    """Display name for a stored alarm value: {{ log.alarm_type|alarm_label }} -> 'Temperature/Overheating'."""
    return _alarm_label(value)


@register.filter
def alarm_value(value):
    """The stored value for an alarm, with older spellings folded in ('temperature' -> 'temperature_overheating')."""
    return _normalise_alarm(value)
