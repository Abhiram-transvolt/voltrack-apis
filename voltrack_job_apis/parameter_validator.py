"""
Parameter Validation Utility for Voltrack APIs

Provides strict validation for query parameters to:
- Catch unknown/misspelled parameter names
- Enforce required parameters
- Provide helpful error messages
"""

from fastapi import HTTPException, Request
from typing import Optional, Dict, Any, Union
from datetime import date, datetime
import re

# Define allowed parameters for each endpoint
ENDPOINT_PARAMETERS = {
    # Battery Voltage APIs
    "battery-voltage": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "start_date", "end_date", "cursor", "limit"},
    },
    
    # Daily SOH APIs
    "daily-soh": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "start_date", "end_date", "cursor", "limit"},
    },
    
    # Charging Sessions APIs
    "charging-sessions": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "start_date", "end_date", "cursor", "limit"},
    },

    # BMS Stagnant Pack Sessions APIs
    "bms-stagnant-pack-sessions": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "start_date", "end_date", "cursor", "limit"},
    },
    
    # High Temperature APIs
    "high-temperature": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "status", "start_date", "end_date", "cursor", "limit"},
    },
    
    # Low SOC Sessions APIs
    "low-soc-sessions": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "start_date", "end_date", "cursor", "limit"},
    },
    
    # Motor Temperature APIs
    "motor-temperature": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "start_date", "end_date", "cursor", "limit"},
    },
    
    # SOC Discharge APIs
    "soc-discharge": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "start_date", "end_date", "cursor", "limit"},
    },
    
    # SOC Jump Drop APIs
    "soc-jump-drop": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "event_type", "start_date", "end_date", "cursor", "limit"},
    },
    
    # Temperature Differential APIs
    "temperature-differential": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "start_date", "end_date", "cursor", "limit"},
    },
    
    # Voltage Differential APIs
    "voltage-differential": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "start_date", "end_date", "cursor", "limit"},
    },
    
    # Pack Voltage Differential APIs
    "pack-voltage-differential": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "status", "start_date", "end_date", "cursor", "limit"},
    },

    # SOC Differential APIs
    "soc-differential": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "status", "start_date", "end_date", "cursor", "limit"},
    },
    
    # Speed Violations APIs
    "speed-violations-summary": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "source", "start_date", "end_date", "cursor", "limit"},
    },
    
    # Vehicle Master APIs
    "vehicles": {
        "required": set(),
        "optional": {"vendor", "spv", "limit", "offset"},
    },
    
    # Telemetry APIs
    "telemetry": {
        "required": {"start_date", "end_date", "spv", "vendor"},
        "optional": {"registration_number", "cursor", "limit"},
    },
    
    # Location APIs
    "location": {
        "required": {"registration_number", "vendor", "spv", "start_date", "end_date"},
        "optional": {"cursor", "limit"},
    },
    
    # MCU APIs
    "mcu": {
        "required": {"registration_number", "vendor", "spv", "start_date", "end_date"},
        "optional": {"cursor", "limit"},
    },
    
    # VCU APIs
    "vcu": {
        "required": {"registration_number", "vendor", "spv", "start_date", "end_date"},
        "optional": {"cursor", "limit"},
    },
    
    # Batch Export APIs
    "batch-location-export": {
        "required": {"vendor", "start_date", "end_date"},
        "optional": {"spv"},
    },
    
    "batch-bms-export": {
        "required": {"vendor", "start_date", "end_date"},
        "optional": {"spv"},
    },
    
    "batch-mcu-export": {
        "required": {"vendor", "start_date", "end_date"},
        "optional": {"spv", "registration_number"},
    },
    
    "batch-vcu-export": {
        "required": {"vendor", "start_date", "end_date"},
        "optional": {"spv", "registration_number"},
    },
    
    "batch-telemetry-export": {
        "required": {"vendor", "spv", "start_date", "end_date"},
        "optional": {"registration_number"},
    },
    
    "batch-mcu-raw-parsed-export": {
        "required": {"vendor", "start_date", "end_date"},
        "optional": {"spv", "registration_number"},
    },
    
    "batch-vcu-raw-parsed-export": {
        "required": {"vendor", "start_date", "end_date"},
        "optional": {"spv", "registration_number"},
    },
    
    "batch-bms-raw-parsed-export": {
        "required": {"vendor", "start_date", "end_date"},
        "optional": {"spv", "registration_number"},
    },

    # Raw Data CSV Export APIs (caller-selected columns, <= 1 week range)
    "raw-data-location-export": {
        "required": {"vendor", "start_date", "end_date"},
        "optional": {"spv", "registration_number", "columns"},
    },

    "raw-data-bms-export": {
        "required": {"vendor", "start_date", "end_date"},
        "optional": {"spv", "registration_number", "columns"},
    },
    
    # Raw DB APIs
    "vcu-raw-parsed": {
        "required": {"vendor"},
        "optional": {"spv", "registration_number", "start_date", "end_date", "page", "page_size", "columns"},
    },
    
    "bms-raw-parsed": {
        "required": {"vendor"},
        "optional": {"spv", "registration_number", "start_date", "end_date", "page", "page_size", "columns"},
    },
    
    "mcu-raw-parsed": {
        "required": {"vendor"},
        "optional": {"spv", "registration_number", "start_date", "end_date", "page", "page_size", "columns"},
    },
    
    "mcu-raw": {
        "required": {"vendor"},
        "optional": {"spv", "registration_number", "start_date", "end_date", "page", "page_size"},
    },
    
    "vcu-raw": {
        "required": {"vendor"},
        "optional": {"spv", "registration_number", "start_date", "end_date", "page", "page_size"},
    },
    
    "bms-raw": {
        "required": {"vendor"},
        "optional": {"spv", "registration_number", "start_date", "end_date", "page", "page_size"},
    },
    
    "location-raw": {
        "required": {"vendor"},
        "optional": {"spv", "registration_number", "start_date", "end_date", "page", "page_size"},
    },
}

def validate_query_parameters(
    request: Request,
    endpoint_name: str,
    provided_params: Dict[str, Any],
) -> Dict[str, str]:
    """
    Validate query parameters against allowed parameters for an endpoint.
    
    Args:
        request: FastAPI Request object for logging context
        endpoint_name: The endpoint identifier (e.g., "battery-voltage")
        provided_params: Dict of actual parameters provided
    
    Returns:
        Dict containing validation result with 'valid' key
    
    Raises:
        HTTPException: If unknown parameters provided or required parameters missing
    """
    
    if endpoint_name not in ENDPOINT_PARAMETERS:
        # If endpoint not in registry, allow all params (graceful fallback)
        return {"valid": True, "warnings": []}
    
    config = ENDPOINT_PARAMETERS[endpoint_name]
    required_params = config.get("required", set())
    allowed_params = config.get("optional", set()) | required_params
    
    # Check for missing required parameters
    missing_required = required_params - set(provided_params.keys())
    if missing_required:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Missing required parameters: {', '.join(sorted(missing_required))}. "
                f"Allowed parameters are: {', '.join(sorted(allowed_params))}"
            ),
        )
    
    # Check for unknown parameters
    unknown_params = set(provided_params.keys()) - allowed_params
    if unknown_params:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unknown parameters: {', '.join(sorted(unknown_params))}. "
                f"Allowed parameters are: {', '.join(sorted(allowed_params))}"
            ),
        )
    
    return {"valid": True, "warnings": []}

def _as_date(value: Union[str, date, None]) -> Optional[date]:
    """Coerce a date-or-YYYY-MM-DD-string to a date. Returns None, rather
    than raising, on anything unparseable — malformed-format errors belong to
    whatever endpoint-specific parsing runs afterward, not to this check."""
    if value is None or isinstance(value, date):
        return value
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def validate_date_range(
    start: Union[str, date, None],
    end: Union[str, date, None],
    start_field: str = "start_date",
    end_field: str = "end_date",
) -> None:
    """
    Reject an inverted date range (end before start) with a 400.

    Accepts either `date` objects (endpoints typed `Optional[date]`) or plain
    "YYYY-MM-DD" strings (endpoints typed `Optional[str]`, parsed later via
    utils.ist_start_to_epoch_ms) — the two styles both exist across these
    endpoints, so this works with whichever a given file already uses.

    A value that fails to parse as a date is left for that endpoint's own
    parsing to reject with its own message; this function only ever raises
    for a range that parses fine but is backwards.
    """
    start_d, end_d = _as_date(start), _as_date(end)
    if start_d and end_d and end_d < start_d:
        raise HTTPException(
            status_code=400,
            detail=f"{end_field} must not be earlier than {start_field}.",
        )


VENDOR_SPV_SOURCE_MAPPING = {
    ("eka", "nagpur"): "raw_parsed",
    ("eka", "mbmt"): "raw_parsed",
    ("eka", "umt"): "raw_parsed",
    ("intangles", "ultratech"): "raw_parsed",
    ("intangles", "vecv"): "translated",
    ("intangles", "mbmt"): "translated",
    ("intangles", "umt"): "translated",
    ("propel", "star_cement"): "translated",
    ("iplt", "ultratech"): "translated",
    ("eim", "jm_baxi"): "translated",
    ("eim", "gti"): "translated",
    ("qucev","JINDAL_STEEL_CEMENT"): "translated",
}
VENDOR_SPV_SOURCE_MAPPING_soc = {
    ("eka", "nagpur"): "raw_parsed",
    ("eka", "mbmt"): "raw_parsed",
    ("eka", "umt"): "raw_parsed",
    ("intangles", "ultratech"): "translated",
    ("intangles", "vecv"): "translated",
    ("intangles", "mbmt"): "translated",
    ("intangles", "umt"): "translated",
    ("propel", "star_cement"): "translated",
    ("iplt", "ultratech"): "translated",
    ("eim", "jm_baxi"): "translated",
    ("eim", "gti"): "translated",
    ("qucev","JINDAL_STEEL_CEMENT"): "translated",
}
SPV_SOURCE_MAPPING = {
    "jm_baxi": "translated",
    "gti": "translated",
    "ultratech": "raw_parsed",
    "mbmt": "translated",
    "umt": "translated",
    "vecv": "translated",
    "nagpur": "raw_parsed",
    "star_cement": "translated",
    "JINDAL_STEEL_CEMENT": "translated",
}

SPV_SOURCE_MAPPING_soc = {
    "jm_baxi": "translated",
    "gti": "translated",
    "ultratech": "translated",
    "mbmt": "translated",
    "umt": "translated",
    "vecv": "translated",
    "nagpur": "raw_parsed",
    "star_cement": "translated",
    "JINDAL_STEEL_CEMENT": "translated",
}

def get_default_source(vendor: Optional[str] = None, spv: Optional[str] = None) -> Optional[str]:
    v_norm = vendor.lower() if vendor else None
    s_norm = spv.lower() if spv else None
    if v_norm and s_norm:
        return VENDOR_SPV_SOURCE_MAPPING.get((v_norm, s_norm))
    if s_norm and not v_norm:
        return SPV_SOURCE_MAPPING.get(s_norm)
    return None

def get_default_source_soc(vendor: Optional[str] = None, spv: Optional[str] = None) -> Optional[str]:
    v_norm = vendor.lower() if vendor else None
    s_norm = spv.lower() if spv else None
    if v_norm and s_norm:
        return VENDOR_SPV_SOURCE_MAPPING_soc.get((v_norm, s_norm))
    if s_norm and not v_norm:
        return SPV_SOURCE_MAPPING_soc.get(s_norm)
    return None

SAFE_STRING_REGEX = re.compile(r"^[A-Za-z0-9_\-]+$")

def validate_source_regex(source: Optional[str]) -> Optional[str]:
    """Validate source parameter against safe characters."""
    if source is None:
        return None
    source = source.strip()
    if not SAFE_STRING_REGEX.match(source):
        raise HTTPException(
            status_code=400,
            detail="source contains invalid characters"
        )
    return source

VALID_VENDORS = {"eka", "intangles", "propel", "iplt", "eim", "qucev"}
VALID_SPVS = {"nagpur", "mbmt", "umt", "ultratech", "vecv", "star_cement", "jm_baxi", "gti", "jindal_steel_cement"}

def validate_vendor_strict(vendor: Optional[str]) -> Optional[str]:
    if vendor is None:
        return None
    vendor = vendor.strip().lower()
    if not SAFE_STRING_REGEX.match(vendor):
        raise HTTPException(status_code=400, detail="Invalid vendor format")
    if vendor not in VALID_VENDORS:
        raise HTTPException(
            status_code=400,
            detail=f"vendor '{vendor}' is not supported"
        )
    return vendor

def validate_spv_strict(spv: Optional[str]) -> Optional[str]:
    if spv is None:
        return None
    spv = spv.strip().lower()
    if not SAFE_STRING_REGEX.match(spv):
        raise HTTPException(status_code=400, detail="Invalid SPV format")
    if spv not in VALID_SPVS:
        raise HTTPException(
            status_code=400,
            detail=f"spv '{spv.upper()}' is not supported"
        )
    return spv.upper()

# ---------------------------------------------------------
# Registration number
# ---------------------------------------------------------
# Vehicle registration numbers in this system are always the full plate:
# state + district + series + number (e.g. "MH12AB1234") — exactly 10
# alphanumeric characters. A shorter value is a partial/typo'd input, not a
# valid filter; several endpoints used to silently treat it as a prefix
# search (LIKE 'xxx%'), which hid the mistake instead of reporting it.
REGISTRATION_NUMBER_LENGTH = 10
REGISTRATION_NUMBER_REGEX = re.compile(r"^[A-Z0-9]+$")

def validate_registration_number(registration_number: Optional[str]) -> Optional[str]:
    """
    Single source of truth for validating a registration_number query param.
    Every endpoint that accepts registration_number should call this instead
    of rolling its own regex/length check.
    """
    if registration_number is None:
        return None
    reg = registration_number.strip().upper()
    if not REGISTRATION_NUMBER_REGEX.match(reg) or len(reg) != REGISTRATION_NUMBER_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid registration_number '{registration_number}'. "
                f"Must be the full {REGISTRATION_NUMBER_LENGTH}-character vehicle "
                f"registration number (e.g. 'MH12AB1234')."
            ),
        )
    return reg
