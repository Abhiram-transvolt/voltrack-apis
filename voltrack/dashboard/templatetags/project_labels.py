from django import template

register = template.Library()


@register.filter
def project_label(value):
    """A project key as people should read it: 'JINDAL_STEEL_CEMENT' -> 'JINDAL STEEL CEMENT'.

    For display only. Keep the stored key in values, data attributes, URLs and JavaScript."""
    return str(value or "").replace("_", " ")
