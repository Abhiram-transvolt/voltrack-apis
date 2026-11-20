"""The code the DTC Alarms page speaks: the unified DTC code, never the vendor's own ("master") code.

The upstream API describes a fault by the vendor's code (``dtc_code``, e.g. 87.91) and its own id
(``dtc_id``) as well as the unified code (e.g. ``MCU-MACH-OH``). Only the unified code is meant to be
seen, so the page's JSON must not carry the other two at all (the Network tab shows everything sent).

* ``public_code(row)`` is the key the page groups, filters and links by.
* ``scrub(row)`` removes the vendor fields from a row once its public code has been taken.
"""
import hashlib
import hmac

from django.conf import settings

MASTER_FIELDS = ("dtc_code", "dtc_id")


def public_code(row):
    """The unified code, upper-cased. A row the API has no unified code for gets a stable stand-in
    (``UNMAPPED-`` plus a short KEYED hash of its vendor code), so distinct faults stay distinct without
    the vendor code being exposed. The hash is keyed with the server's secret: vendor codes are short
    and guessable, so a plain hash could be reversed by trying them all.

    Call this BEFORE ``scrub(row)``: scrub removes the fields the stand-in is made from."""
    unified = (row.get("unified_dtc_code") or "").strip().upper()
    if unified:
        return unified
    raw = "|".join(str(row.get(f) or "") for f in MASTER_FIELDS)
    if not raw.strip("|"):
        return "UNMAPPED"
    key = ("dtc-code-standin|" + str(settings.SECRET_KEY)).encode("utf-8")
    return "UNMAPPED-" + hmac.new(key, raw.encode("utf-8"), hashlib.sha256).hexdigest()[:10].upper()


def scrub(row):
    """Drop the vendor code and id from ``row`` (in place) and return it. Take ``public_code(row)`` first."""
    for field in MASTER_FIELDS:
        row.pop(field, None)
    return row


def keep_largest(current, new):
    """One code can come back from the counts API several times (one row per description and severity),
    each count being distinct vehicles, so rows are not added together: the largest is kept. Used by
    both the DTC Alarms page and the DTC Resolution Guide so they agree."""
    return max(new or 0, current or 0)
