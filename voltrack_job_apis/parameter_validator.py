"""
Parameter Validation Utility for Voltrack APIs

Provides strict validation for query parameters to:
- Catch unknown/misspelled parameter names
- Enforce required parameters
- Provide helpful error messages
"""

from fastapi import HTTPException, Request
from typing import Optional, Dict, Any
from datetime import date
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

VALID_VENDORS = {"eka", "intangles", "propel", "iplt", "eim"}
VALID_SPVS = {"nagpur", "mbmt", "umt", "ultratech", "vecv", "star_cement", "jm_baxi", "gti"}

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
