"""Vehicle numbers from an uploaded Excel or CSV list."""
import csv
import io
import itertools
import re

from openpyxl import load_workbook

from dashboard.services.project_data_check import clean_vehicle_number

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 20000


def _number(value):
    number = clean_vehicle_number(str(value or ""))
    looks_right = 6 <= len(number) <= 15 and re.search("[A-Z]", number) and re.search("[0-9]", number)
    return number if looks_right else ""


def _rows(upload):
    name = upload.name.lower()
    if name.endswith(".xlsx"):
        sheet = load_workbook(upload, read_only=True, data_only=True).worksheets[0]
        return list(itertools.islice(sheet.iter_rows(values_only=True), MAX_ROWS))
    if name.endswith(".csv"):
        text = upload.read().decode("utf-8-sig", errors="replace")
        return list(itertools.islice(csv.reader(io.StringIO(text)), MAX_ROWS))
    raise ValueError("Choose an Excel (.xlsx) or CSV file.")


def _vehicle_column(rows):
    """(heading row, column) of a "vehicle" / "registration" column, or None."""
    for index, row in enumerate(rows[:10]):
        for column, cell in enumerate(row):
            heading = str(cell or "").lower()
            if ("vehicle" in heading or "registration" in heading) and not any(
                    word in heading for word in ("type", "model", "count", "name")):
                return index, column
    return None


def read_vehicle_numbers(upload):
    """-> (numbers without repeats, error message). The vehicle number column is used when the
    sheet has one; otherwise every cell that looks like a vehicle number."""
    if upload is None:
        return [], "Choose a file."
    if upload.size > MAX_BYTES:
        return [], "The file is larger than 2 MB."
    try:
        rows = _rows(upload)
    except ValueError as exc:
        return [], str(exc)
    except Exception:
        return [], "The file could not be read."
    found = _vehicle_column(rows)
    if found:
        index, column = found
        cells = [row[column] for row in rows[index + 1:] if column < len(row)]
    else:
        cells = [cell for row in rows for cell in row]
    numbers = list(dict.fromkeys(n for n in map(_number, cells) if n))
    return numbers, "" if numbers else "No vehicle numbers were found in the file."
