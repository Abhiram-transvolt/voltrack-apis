"""
Deep unit tests for voltrack_job_apis/parameter_validator.py

Covers:
- validate_query_parameters (allow-list enforcement, required/optional/unknown params)
- get_allowed_parameters / build_allowed_params_message / build_parameter_help
- validate_common_filters
- get_default_source (VENDOR_SPV_SOURCE_MAPPING / SPV_SOURCE_MAPPING)
- validate_source_regex
- validate_vendor_strict / validate_spv_strict
- The daily_soh_apis re-exports of validate_date_range / validate_registration / validate_vendor / validate_spv
"""
import pytest
from datetime import date, timedelta
from fastapi import HTTPException
import sys
import os

sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'voltrack_job_apis'))

from voltrack_job_apis.parameter_validator import (
    ENDPOINT_PARAMETERS,
    validate_query_parameters,
    validate_query_parameters_from_request,
    get_allowed_parameters,
    build_allowed_params_message,
    build_parameter_help,
    validate_common_filters,
    get_default_source,
    validate_source_regex,
    validate_vendor_strict,
    validate_spv_strict,
    VENDOR_SPV_SOURCE_MAPPING,
    SPV_SOURCE_MAPPING,
    VALID_VENDORS,
    VALID_SPVS,
)

from voltrack_job_apis.daily_soh_apis import (
    validate_date_range,
    validate_registration,
    validate_vendor,
    validate_spv,
)


# ---------------------------------------------------------------------------
# validate_query_parameters
# ---------------------------------------------------------------------------
class TestValidateQueryParameters:
    def test_unknown_endpoint_allows_anything(self):
        # graceful fallback: unregistered endpoint name => no restriction
        result = validate_query_parameters(None, "totally-unregistered-endpoint", {"anything": "goes"})
        assert result == {"valid": True, "warnings": []}

    def test_all_optional_params_accepted(self):
        result = validate_query_parameters(
            None, "battery-voltage",
            {"registration_number": "MH12AB1234", "vendor": "intangles", "limit": 100},
        )
        assert result["valid"] is True

    def test_unknown_param_rejected(self):
        with pytest.raises(HTTPException) as exc:
            validate_query_parameters(None, "battery-voltage", {"bogus_param": "x"})
        assert exc.value.status_code == 400
        assert "Unknown parameters: bogus_param" in exc.value.detail

    def test_typo_param_rejected(self):
        with pytest.raises(HTTPException) as exc:
            validate_query_parameters(None, "daily-soh", {"start_dat": "2026-01-01"})
        assert exc.value.status_code == 400
        assert "start_dat" in exc.value.detail

    def test_missing_required_param(self):
        with pytest.raises(HTTPException) as exc:
            validate_query_parameters(None, "telemetry", {"spv": "ULTRATECH", "vendor": "intangles"})
        assert exc.value.status_code == 400
        assert "Missing required parameters" in exc.value.detail
        assert "start_date" in exc.value.detail
        assert "end_date" in exc.value.detail

    def test_all_required_params_present(self):
        result = validate_query_parameters(
            None, "telemetry",
            {"start_date": "2026-01-01", "end_date": "2026-01-02", "spv": "ULTRATECH", "vendor": "intangles"},
        )
        assert result["valid"] is True

    def test_no_params_provided_when_none_required(self):
        result = validate_query_parameters(None, "daily-soh", {})
        assert result["valid"] is True

    def test_from_request_helper(self):
        class FakeRequest:
            query_params = {"registration_number": "MH12AB1234"}

        result = validate_query_parameters_from_request(FakeRequest(), "daily-soh")
        assert result["valid"] is True

    @pytest.mark.parametrize("endpoint_name", [
        "soc-differential",
        "pack-voltage-differential",
    ])
    def test_differential_endpoints_now_support_dates(self, endpoint_name):
        """Regression: soc-differential & pack-voltage-differential previously had
        no start_date/end_date support at all in the registry."""
        result = validate_query_parameters(
            None, endpoint_name,
            {"start_date": "2026-01-01", "end_date": "2026-01-02"},
        )
        assert result["valid"] is True

    def test_high_temperature_status_param_now_registered(self):
        """Regression: 'status' used to be silently excluded from validation."""
        result = validate_query_parameters(None, "high-temperature", {"status": "CRITICAL"})
        assert result["valid"] is True

        with pytest.raises(HTTPException):
            validate_query_parameters(None, "high-temperature", {"statuss": "CRITICAL"})


# ---------------------------------------------------------------------------
# get_allowed_parameters / build_allowed_params_message / build_parameter_help
# ---------------------------------------------------------------------------
class TestParameterHelpFunctions:
    def test_get_allowed_parameters_known(self):
        result = get_allowed_parameters("battery-voltage")
        assert "error" not in result
        assert "registration_number" in result["optional"]
        assert result["required"] == []

    def test_get_allowed_parameters_unknown(self):
        result = get_allowed_parameters("does-not-exist")
        assert "error" in result

    def test_build_allowed_params_message_known(self):
        msg = build_allowed_params_message("telemetry")
        assert "Required:" in msg
        assert "start_date" in msg

    def test_build_allowed_params_message_unknown(self):
        msg = build_allowed_params_message("does-not-exist")
        assert "Unknown endpoint" in msg

    def test_build_parameter_help_is_the_detailed_version(self):
        """There used to be two definitions of build_parameter_help (an alias to
        build_allowed_params_message, then a real def). Only the real, detailed
        one should be active."""
        help_text = build_parameter_help("telemetry")
        assert "Endpoint: /telemetry" in help_text
        assert "Required Parameters:" in help_text
        assert "•" in help_text  # bullet point from the real implementation

    def test_build_parameter_help_unknown_endpoint(self):
        help_text = build_parameter_help("does-not-exist")
        assert "not found in parameter registry" in help_text


# ---------------------------------------------------------------------------
# validate_common_filters
# ---------------------------------------------------------------------------
class TestValidateCommonFilters:
    def test_all_none_is_valid(self):
        assert validate_common_filters() == {"valid": True}

    def test_valid_values_pass(self):
        result = validate_common_filters(registration_number="MH12AB1234", vendor="intangles", spv="ULTRATECH")
        assert result == {"valid": True}

    def test_empty_registration_number_rejected(self):
        with pytest.raises(HTTPException) as exc:
            validate_common_filters(registration_number="   ")
        assert "registration_number cannot be empty" in exc.value.detail

    def test_empty_vendor_rejected(self):
        with pytest.raises(HTTPException) as exc:
            validate_common_filters(vendor="   ")
        assert "vendor cannot be empty" in exc.value.detail

    def test_empty_spv_rejected(self):
        """Regression: this used to check `vendor.strip()` instead of `spv.strip()`,
        which meant a blank spv alongside a valid vendor was never flagged, and a
        blank spv with no vendor at all raised an AttributeError instead of a 400."""
        with pytest.raises(HTTPException) as exc:
            validate_common_filters(spv="   ")
        assert "spv cannot be empty" in exc.value.detail

    def test_empty_spv_with_valid_vendor_still_rejected(self):
        with pytest.raises(HTTPException) as exc:
            validate_common_filters(vendor="intangles", spv="   ")
        assert "spv cannot be empty" in exc.value.detail

    def test_empty_spv_with_no_vendor_does_not_crash(self):
        """Previously this raised AttributeError: 'NoneType' object has no
        attribute 'strip' because the buggy code called vendor.strip() with
        vendor=None."""
        with pytest.raises(HTTPException) as exc:
            validate_common_filters(spv="   ", vendor=None)
        assert exc.value.status_code == 400

    def test_multiple_errors_joined(self):
        with pytest.raises(HTTPException) as exc:
            validate_common_filters(registration_number="  ", vendor="  ", spv="  ")
        assert "registration_number cannot be empty" in exc.value.detail
        assert "vendor cannot be empty" in exc.value.detail
        assert "spv cannot be empty" in exc.value.detail


# ---------------------------------------------------------------------------
# get_default_source
# ---------------------------------------------------------------------------
class TestGetDefaultSource:
    @pytest.mark.parametrize("vendor,spv,expected", [
        ("eka", "nagpur", "raw_parsed"),
        ("eka", "mbmt", "raw_parsed"),
        ("eka", "umt", "raw_parsed"),
        ("intangles", "ultratech", "raw_parsed"),
        ("intangles", "vecv", "translated"),
        ("intangles", "mbmt", "translated"),
        ("intangles", "umt", "translated"),
        ("propel", "star_cement", "translated"),
        ("iplt", "ultratech", "translated"),
    ])
    def test_vendor_spv_combo_mapping(self, vendor, spv, expected):
        assert get_default_source(vendor, spv) == expected

    def test_case_insensitivity(self):
        assert get_default_source("EKA", "NAGPUR") == "raw_parsed"
        assert get_default_source("Intangles", "Vecv") == "translated"

    def test_unmapped_vendor_spv_combo_returns_none(self):
        assert get_default_source("propel", "ultratech") is None

    def test_spv_only_lookup(self):
        assert get_default_source(None, "ultratech") == "raw_parsed"
        assert get_default_source(None, "mbmt") == "translated"

    def test_vendor_only_returns_none(self):
        # No vendor-only mapping exists; only (vendor, spv) pairs or spv-only.
        assert get_default_source("eka", None) is None

    def test_neither_provided_returns_none(self):
        assert get_default_source(None, None) is None

    def test_every_registered_vendor_spv_pair_is_consistent_with_spv_only_for_single_vendor_spvs(self):
        """Sanity-check the two mapping tables don't silently diverge for SPVs
        that only ever belong to a single vendor."""
        single_vendor_spvs = {"nagpur", "vecv", "star_cement"}
        for spv in single_vendor_spvs:
            vendor = next(v for (v, s) in VENDOR_SPV_SOURCE_MAPPING if s == spv)
            assert get_default_source(vendor, spv) == SPV_SOURCE_MAPPING[spv]


# ---------------------------------------------------------------------------
# validate_source_regex
# ---------------------------------------------------------------------------
class TestValidateSourceRegex:
    def test_none_passthrough(self):
        assert validate_source_regex(None) is None

    @pytest.mark.parametrize("value", ["raw_parsed", "translated", "mcu-raw-parsed", "abc123", "ABC_123"])
    def test_valid_values(self, value):
        assert validate_source_regex(value) == value

    def test_strips_whitespace(self):
        assert validate_source_regex("  raw_parsed  ") == "raw_parsed"

    @pytest.mark.parametrize("value", [
        "raw parsed",       # space
        "raw;DROP TABLE",   # sql injection attempt
        "raw'parsed",       # quote
        "raw/parsed",       # slash
        "<script>",
        "",
    ])
    def test_invalid_values_rejected(self, value):
        with pytest.raises(HTTPException) as exc:
            validate_source_regex(value)
        assert exc.value.status_code == 400
        assert "invalid characters" in exc.value.detail


# ---------------------------------------------------------------------------
# validate_vendor_strict / validate_spv_strict
# ---------------------------------------------------------------------------
class TestValidateVendorStrict:
    def test_none_passthrough(self):
        assert validate_vendor_strict(None) is None

    @pytest.mark.parametrize("vendor", sorted(VALID_VENDORS))
    def test_all_valid_vendors_accepted(self, vendor):
        assert validate_vendor_strict(vendor) == vendor

    def test_normalizes_case_and_whitespace(self):
        assert validate_vendor_strict("  InTangles  ") == "intangles"
        assert validate_vendor_strict("EKA") == "eka"

    def test_unsupported_vendor_rejected(self):
        with pytest.raises(HTTPException) as exc:
            validate_vendor_strict("unknown_vendor")
        assert exc.value.status_code == 400
        assert "not supported" in exc.value.detail

    @pytest.mark.parametrize("bad_value", ["intangles;DROP TABLE", "int angles", "intangles'--", "<script>"])
    def test_unsafe_characters_rejected(self, bad_value):
        with pytest.raises(HTTPException) as exc:
            validate_vendor_strict(bad_value)
        assert exc.value.status_code == 400
        assert "Invalid vendor format" in exc.value.detail


class TestValidateSpvStrict:
    def test_none_passthrough(self):
        assert validate_spv_strict(None) is None

    @pytest.mark.parametrize("spv", sorted(VALID_SPVS))
    def test_all_valid_spvs_accepted_and_uppercased(self, spv):
        assert validate_spv_strict(spv) == spv.upper()

    def test_normalizes_case_and_whitespace(self):
        assert validate_spv_strict("  ultratech  ") == "ULTRATECH"
        assert validate_spv_strict("MbMt") == "MBMT"

    def test_unsupported_spv_rejected(self):
        with pytest.raises(HTTPException) as exc:
            validate_spv_strict("unknown_spv")
        assert exc.value.status_code == 400
        assert "not supported" in exc.value.detail

    @pytest.mark.parametrize("bad_value", ["ultratech;DROP TABLE", "ultra tech", "ultratech'--"])
    def test_unsafe_characters_rejected(self, bad_value):
        with pytest.raises(HTTPException) as exc:
            validate_spv_strict(bad_value)
        assert exc.value.status_code == 400
        assert "Invalid SPV format" in exc.value.detail


# ---------------------------------------------------------------------------
# ENDPOINT_PARAMETERS registry sanity checks
# ---------------------------------------------------------------------------
class TestEndpointParametersRegistry:
    def test_every_entry_has_required_and_optional_keys(self):
        for name, config in ENDPOINT_PARAMETERS.items():
            assert "required" in config, f"{name} missing 'required'"
            assert "optional" in config, f"{name} missing 'optional'"
            assert isinstance(config["required"], set)
            assert isinstance(config["optional"], set)

    def test_required_and_optional_do_not_overlap(self):
        for name, config in ENDPOINT_PARAMETERS.items():
            overlap = config["required"] & config["optional"]
            assert not overlap, f"{name} has params listed in both required and optional: {overlap}"

    def test_soc_differential_and_pack_voltage_differential_have_dates(self):
        for name in ("soc-differential", "pack-voltage-differential"):
            assert {"start_date", "end_date"}.issubset(ENDPOINT_PARAMETERS[name]["optional"])


# ---------------------------------------------------------------------------
# validate_date_range (re-exported/local copy used by daily_soh_apis & siblings)
# ---------------------------------------------------------------------------
class TestValidateDateRange:
    @pytest.fixture
    def today(self):
        return date.today()

    def test_no_dates_defaults_and_matches(self, today):
        start, end, use_default = validate_date_range(None, None)
        assert use_default is True
        assert start == end

    def test_only_start_date_rejected(self, today):
        with pytest.raises(HTTPException) as exc:
            validate_date_range(today, None)
        assert exc.value.status_code == 400
        assert "must be provided together" in exc.value.detail

    def test_only_end_date_rejected(self, today):
        with pytest.raises(HTTPException) as exc:
            validate_date_range(None, today)
        assert exc.value.status_code == 400

    def test_future_start_date_rejected(self, today):
        future = today + timedelta(days=2)
        with pytest.raises(HTTPException) as exc:
            validate_date_range(future, today)
        assert "cannot be in the future" in exc.value.detail

    def test_future_end_date_rejected(self, today):
        future = today + timedelta(days=2)
        past = today - timedelta(days=2)
        with pytest.raises(HTTPException) as exc:
            validate_date_range(past, future)
        assert "cannot be in the future" in exc.value.detail

    def test_start_after_end_rejected(self, today):
        start = today - timedelta(days=1)
        end = today - timedelta(days=2)
        with pytest.raises(HTTPException) as exc:
            validate_date_range(start, end)
        assert "cannot be greater than" in exc.value.detail

    def test_equal_start_and_end_is_valid(self, today):
        d = today - timedelta(days=1)
        res_start, res_end, use_default = validate_date_range(d, d)
        assert use_default is False
        assert res_start == res_end == d

    def test_valid_range(self, today):
        start = today - timedelta(days=5)
        end = today - timedelta(days=1)
        res_start, res_end, use_default = validate_date_range(start, end)
        assert use_default is False
        assert (res_start, res_end) == (start, end)

    def test_today_as_end_date_is_valid(self, today):
        start = today - timedelta(days=1)
        res_start, res_end, use_default = validate_date_range(start, today)
        assert use_default is False
        assert res_end == today


# ---------------------------------------------------------------------------
# validate_registration / validate_vendor / validate_spv (daily_soh re-exports)
# ---------------------------------------------------------------------------
class TestValidateRegistration:
    def test_valid_uppercase(self):
        assert validate_registration("MH12AB1234") == "MH12AB1234"

    def test_lowercase_normalized(self):
        assert validate_registration("mh12ab1234") == "MH12AB1234"

    def test_hyphenated_allowed(self):
        assert validate_registration("MH-12-AB-1234") == "MH-12-AB-1234"

    @pytest.mark.parametrize("bad_value", [
        "INVALID_REG",       # underscore not allowed
        "MH12AB1234;DROP",   # sql injection attempt
        "MH12 AB1234",       # space
        "MH12AB1234'--",
        "",
    ])
    def test_invalid_values_rejected(self, bad_value):
        with pytest.raises(HTTPException) as exc:
            validate_registration(bad_value)
        assert exc.value.status_code == 400


class TestValidateVendorAndSpvReexports:
    def test_validate_vendor_none(self):
        assert validate_vendor(None) is None

    def test_validate_vendor_normalizes(self):
        assert validate_vendor("InTangles") == "intangles"

    def test_validate_vendor_rejects_unknown(self):
        with pytest.raises(HTTPException):
            validate_vendor("not_a_real_vendor")

    def test_validate_spv_none(self):
        assert validate_spv(None) is None

    def test_validate_spv_normalizes(self):
        assert validate_spv("ultratech") == "ULTRATECH"

    def test_validate_spv_rejects_unknown(self):
        with pytest.raises(HTTPException):
            validate_spv("not_a_real_spv")
