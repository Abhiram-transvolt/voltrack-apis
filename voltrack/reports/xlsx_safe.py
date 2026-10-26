"""Helpers that keep text from the database or an external API from being read as an Excel formula."""


def append_row(ws, row):
    """``ws.append(row)``, but a text value that starts with ``=`` stays text.

    openpyxl turns such a string into a formula, so a free-text field like ``=HYPERLINK(...)`` would run
    when the file is opened. Only use this for data rows; headers and deliberate formulas are written
    separately.
    """
    ws.append(row)
    for cell in ws[ws.max_row]:
        if cell.data_type == 'f':
            cell.data_type = 's'
