"""
Parameter Validation Utility for Voltrack APIs

Provides strict validation for query parameters to:
- Catch unknown/misspelled parameter names
- Enforce required parameters
- Provide helpful error messages
- Support decorator-based validation
"""

from fastapi import HTTPException, Request
from typing import Set, Optional, List, Dict, Any, Callable
from datetime import date
from functools import wraps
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
    
    # High Temperature Range APIs
    "high-temperature-range": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "start_date", "end_date", "limit", "offset"},
    },
    
    # Low Temperature APIs
    "low-temperature": {
        "required": set(),
        "optional": {"registration_number", "vendor", "spv", "start_date", "end_date", "limit", "offset"},
    },
    
    # Low SOC Sessions APIs
    "low-soc-sessions": {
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
    
    # Voltrack Processed APIs
    "voltrack-processed-data": {
        "required": set(),
        "optional": {"registration_number", "start_date", "end_date", "limit", "offset"},
    },
    
    "voltrack-processed-summary": {
        "required": set(),
        "optional": {"registration_number", "start_date", "end_date"},
    },
    
    # Voltrack Raw DB APIs
    "voltrack-raw": {
        "required": set(),
        "optional": {"registration_number", "gps_time_start", "gps_time_end", "limit", "offset"},
    },
    
    "voltrack-raw-by-vehicle": {
        "required": {"registration_number"},
        "optional": {"gps_time_start", "gps_time_end", "limit", "offset"},
    },
    
    # Vehicle Master APIs
    "vehicles": {
        "required": set(),
        "optional": {"vendor", "spv", "limit", "offset"},
    },
    
    "vehicle-details": {
        "required": {"registration_number"},
        "optional": set(),
    },
    
    "vehicle-depot": {
        "required": {"registration_number"},
        "optional": set(),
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


def validate_query_parameters_from_request(request: Request, endpoint_name: str) -> Dict[str, str]:
    """
    Extract and validate query parameters from FastAPI Request object.
    
    Args:
        request: FastAPI Request object
        endpoint_name: The endpoint identifier (e.g., "battery-voltage")
    
    Raises:
        HTTPException: If validation fails
    """
    query_params = dict(request.query_params)
    return validate_query_parameters(request, endpoint_name, query_params)


def get_allowed_parameters(endpoint_name: str) -> Dict[str, List[str]]:
    """
    Get the list of allowed parameters for an endpoint.
    
    Args:
        endpoint_name: The endpoint identifier
    
    Returns:
        Dict with 'required' and 'optional' parameter lists
    """
    if endpoint_name not in ENDPOINT_PARAMETERS:
        return {"required": [], "optional": [], "error": f"Unknown endpoint: {endpoint_name}"}
    
    config = ENDPOINT_PARAMETERS[endpoint_name]
    return {
        "required": sorted(config.get("required", set())),
        "optional": sorted(config.get("optional", set())),
    }


def build_allowed_params_message(endpoint_name: str) -> str:
    """
    Build a user-friendly message listing all allowed parameters for an endpoint.
    
    Args:
        endpoint_name: The endpoint identifier
    
    Returns:
        Formatted string with allowed parameters
    """
    params = get_allowed_parameters(endpoint_name)
    
    if "error" in params:
        return params["error"]
    
    message = f"Endpoint '{endpoint_name}' parameters:\n"
    
    if params["required"]:
        message += f"  Required: {', '.join(params['required'])}\n"
    else:
        message += "  Required: None\n"
    
    if params["optional"]:
        message += f"  Optional: {', '.join(params['optional'])}"
    else:
        message += "  Optional: None"
    
    return message


def validate_common_filters(
    registration_number: Optional[str] = None,
    vendor: Optional[str] = None,
    spv: Optional[str] = None,
) -> Dict[str, str]:
    """
    Validate common filter parameters.
    
    Args:
        registration_number: Vehicle registration number (optional)
        vendor: Vendor name (optional)
        spv: SPV name (optional)
    
    Raises:
        HTTPException: If validation fails
    """
    errors = []
    
    if registration_number and not registration_number.strip():
        errors.append("registration_number cannot be empty")
    
    if vendor and not vendor.strip():
        errors.append("vendor cannot be empty")
    
    if spv and not spv.strip():
        errors.append("spv cannot be empty")
    
    if errors:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid filter values: {'; '.join(errors)}",
        )
    
    return {"valid": True}


def build_parameter_help(endpoint_name: str) -> str:
    """
    Build a helpful error message with parameter information.
    
    Args:
        endpoint_name: The endpoint identifier
    
    Returns:
        Formatted help string
    """
    params = get_allowed_parameters(endpoint_name)
    
    if "error" in params:
        return f"Endpoint '{endpoint_name}' not found in parameter registry."
    
    help_text = f"\n\nEndpoint: /{endpoint_name}\n"
    help_text += "─" * 60 + "\n"
    
    if params["required"]:
        help_text += "Required Parameters:\n"
        for param in params["required"]:
            help_text += f"  • {param}\n"
        help_text += "\n"
    
    if params["optional"]:
        help_text += "Optional Parameters:\n"
        for param in params["optional"]:
            help_text += f"  • {param}\n"
    
    return help_text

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
