"""One guard against spreadsheet formula injection, shared by every export."""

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
