"""The code the DTC Alarms page speaks: the unified DTC code, never the vendor's own ("master") code.

The upstream API describes a fault by the vendor's code (``dtc_code``, e.g. 87.91) and its own id
(``dtc_id``) as well as the unified code (e.g. ``MCU-MACH-OH``). Only the unified code is meant to be
seen, so the page's JSON must not carry the other two at all (the Network tab shows everything sent).

* ``public_code(row)`` is the key the page groups, filters and links by.
* ``scrub(row)`` removes the vendor fields from a row once its public code has been taken.
"""
import hashlib

MASTER_FIELDS = ("dtc_code", "dtc_id")


def public_code(row):
    """The unified code, upper-cased. A row the API has no unified code for gets a stable stand-in
    (``UNMAPPED-`` plus a short hash of its vendor code), so distinct faults stay distinct without the
    vendor code being exposed."""
    unified = (row.get("unified_dtc_code") or "").strip().upper()
    if unified:
        return unified
    raw = "|".join(str(row.get(f) or "") for f in MASTER_FIELDS)
    if not raw.strip("|"):
        return "UNMAPPED"
    return "UNMAPPED-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8].upper()


def scrub(row):
    """Drop the vendor code and id from ``row`` (in place) and return it."""
    for field in MASTER_FIELDS:
        row.pop(field, None)
    return row
