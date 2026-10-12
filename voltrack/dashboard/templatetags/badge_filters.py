from django import template
from datetime import datetime

register = template.Library()

@register.simple_tag
def is_new(release_date_str, days=7):
    """
    Check if feature is new (within `days` of release date; defaults to 7).

    Usage: {% is_new '2026-01-10' as show_badge %}
           {% is_new '2026-01-10' 30 as show_badge %}   (custom window, e.g. 30 days)

    Args:
        release_date_str: String date in format 'YYYY-MM-DD'
        days: How many days the badge stays visible after the release date

    Returns:
        Boolean: True if within `days`, False otherwise
    """
    try:
        release_date = datetime.strptime(release_date_str, '%Y-%m-%d')
        days_since_release = (datetime.now() - release_date).days
        return 0 <= days_since_release < int(days)
    except (ValueError, TypeError):
        # If invalid date format, don't show badge
        return False
