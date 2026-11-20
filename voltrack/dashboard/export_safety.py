"""Guards shared by every export: formula injection, and a download that cannot produce a file."""

from django.http import HttpResponse

FORMULA_STARTS = ('=', '+', '-', '@', '\t', '\r')


def safe_text(value):
    """Text from an outside source that starts with = + - @ tab or CR could be run as a formula when
    the file is opened in Excel, so it gets a leading quote. Only strings are touched: numbers (a
    negative change, say) pass through unchanged."""
    if isinstance(value, str) and value.startswith(FORMULA_STARTS):
        try:
            float(value)                 # "-5.0" / "+25" are plain numbers, not formulas
            return value
        except ValueError:
            return "'" + value
    return value


def download_unavailable(error=None):
    """The response for a download that has nothing to give. A plain-link download that falls through to
    re-render the page looks like "nothing happened"; this says why instead (502 = the data source failed,
    404 = the filters match no rows)."""
    if error:
        return HttpResponse(str(error), status=502, content_type="text/plain; charset=utf-8")
    return HttpResponse("There are no rows to download for the selected filters.", status=404,
                        content_type="text/plain; charset=utf-8")
