"""The one place that says what each SPV (project) is and how its data is fetched.

Adding or changing an SPV happens HERE, once. Everything else is derived from this table:
  - dashboard/vendor_spv_list.py  (VENDOR_SPV_LIST, VENDOR_SPV_LIST_SOH)
  - vehicle/vendor_spv_list.py    (SPV_VENDOR_MAP)
  - battery temp-vs-SOC routing   (which API, which TWINS slug)

Keep this module free of model/view imports so any app can import it.
"""
from dataclasses import dataclass
from typing import Optional

BMS_RAW_PARSED = "bms_raw_parsed"  # /raw-parsed/bms-raw-parsed
BMS = "bms"                        # /bms/updated


@dataclass(frozen=True)
class SpvConfig:
    vendor: str                         # vendor sent to the BMS / TWINS APIs
    soh_vendor: str                     # vendor used by the SOH endpoints (differs for MBMT, UMT)
    bms_api: str = BMS                  # which BMS endpoint serves this SPV
    twins_setting: Optional[str] = None  # settings name that overrides the TWINS slug, if any


# Order matters: it is the order projects are listed in the app.
SPV_REGISTRY = {
    "ULTRATECH":   SpvConfig(vendor="intangles", soh_vendor="intangles", bms_api=BMS_RAW_PARSED),
    "NAGPUR":      SpvConfig(vendor="eka",       soh_vendor="eka",       bms_api=BMS_RAW_PARSED,
                             twins_setting="TWINS_NAGPUR_SPV"),
    "MBMT":        SpvConfig(vendor="intangles", soh_vendor="eka"),
    "UMT":         SpvConfig(vendor="intangles", soh_vendor="eka"),
    "VECV":        SpvConfig(vendor="intangles", soh_vendor="intangles"),
    "STAR_CEMENT": SpvConfig(vendor="propel",    soh_vendor="propel"),
    "JM_BAXI":     SpvConfig(vendor="eim",       soh_vendor="eim"),
    "GTI":         SpvConfig(vendor="eim",       soh_vendor="eim"),
}

# ---- Derived views (names kept so existing imports keep working) -------------------------
VENDOR_SPV_LIST = {spv: [c.vendor] for spv, c in SPV_REGISTRY.items()}
VENDOR_SPV_LIST_SOH = {spv: [c.soh_vendor] for spv, c in SPV_REGISTRY.items()}
SPV_VENDOR_MAP = {spv: c.vendor for spv, c in SPV_REGISTRY.items()}


def bms_api_for(spv: str) -> str:
    """'bms_raw_parsed' or 'bms'. Unknown SPVs use the general /bms endpoint."""
    config = SPV_REGISTRY.get((spv or "").upper())
    return config.bms_api if config else BMS


def twins_spv_for(spv: str) -> str:
    """The SPV string the TWINS API expects: lowercase, unless settings override it."""
    spv = spv or ""
    config = SPV_REGISTRY.get(spv.upper())
    if config and config.twins_setting:
        from django.conf import settings
        return getattr(settings, config.twins_setting, spv.lower())
    return spv.lower()
