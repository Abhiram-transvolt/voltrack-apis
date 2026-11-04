"""
Deep test suite for voltrack_job_apis/motor_temperature_apis.py (GET /motor-temperature)

Regression emphasis:
- build_filters used to fall back to the generic cross-endpoint
  get_default_source() ("raw_parsed"/"translated"), which doesn't exist in
  this table's source vocabulary ("mcu"/"mcu_raw_parsed") -- guaranteeing an
  empty result whenever vendor/spv was given without an explicit source.
  It's replaced with get_motor_temperature_default_source(), which only
  auto-defaults when the vendor has exactly one valid source.
- Off-by-one cursor pagination fix.
"""
import base64
from datetime import date, timedelta

import pytest


def test_registration_number_too_short_422(client):
    response = client.get("/api/v1/analytics/motor-temperature?registration_number=AB")
    assert response.status_code == 422


def test_vendor_too_short_422(client):
    response = client.get("/api/v1/analytics/motor-temperature?vendor=a")
    assert response.status_code == 422


def test_invalid_registration_number_format(client):
    response = client.get("/api/v1/analytics/motor-temperature?registration_number=bad_reg!")
    assert response.status_code == 400
    assert "Invalid registration_number" in response.json()["detail"]


def test_unsupported_vendor_rejected(client):
    response = client.get("/api/v1/analytics/motor-temperature?vendor=propel")
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "INVALID_VENDOR"


def test_source_requires_vendor(client):
    response = client.get("/api/v1/analytics/motor-temperature?source=mcu")
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "VENDOR_REQUIRED"


def test_source_not_allowed_for_vendor(client):
    response = client.get("/api/v1/analytics/motor-temperature?vendor=eka&source=mcu")
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "INVALID_SOURCE"
    assert "mcu_raw_parsed" in response.json()["detail"]["message"]


def test_explicit_valid_source_for_vendor(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/motor-temperature?vendor=intangles&source=mcu")
    assert response.status_code == 200
    query = mock_athena.call_args[0][0]
    assert "source = 'mcu'" in query


def test_default_source_auto_applied_when_vendor_has_single_source(client, mock_athena):
    """Regression: eka has exactly one valid source (mcu_raw_parsed), so it
    should be safely auto-applied."""
    mock_athena.return_value = []
    client.get("/api/v1/analytics/motor-temperature?vendor=eka")
    query = mock_athena.call_args[0][0]
    assert "source = 'mcu_raw_parsed'" in query


def test_no_default_source_when_vendor_is_ambiguous(client, mock_athena):
    """Regression: intangles has two valid sources (mcu, mcu_raw_parsed), so
    no source should be auto-applied without an explicit choice -- and
    critically, it must NOT fall back to the generic 'raw_parsed'/'translated'
    values from the old bug, which never match this table's data."""
    mock_athena.return_value = []
    client.get("/api/v1/analytics/motor-temperature?vendor=intangles")
    query = mock_athena.call_args[0][0]
    assert "source =" not in query
    assert "raw_parsed" not in query
    assert "translated" not in query


def test_only_start_date_rejected(client):
    response = client.get("/api/v1/analytics/motor-temperature?start_date=2026-06-01")
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "END_DATE_REQUIRED"


def test_only_end_date_rejected(client):
    response = client.get("/api/v1/analytics/motor-temperature?end_date=2026-06-01")
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "START_DATE_REQUIRED"


def test_date_range_over_90_days_rejected(client):
    start = "2026-01-01"
    end = "2026-06-01"  # ~151 days
    response = client.get(f"/api/v1/analytics/motor-temperature?start_date={start}&end_date={end}")
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "DATE_RANGE_TOO_LARGE"


def test_end_date_in_future_rejected(client):
    future = (date.today() + timedelta(days=3)).isoformat()
    start = date.today().isoformat()
    response = client.get(f"/api/v1/analytics/motor-temperature?start_date={start}&end_date={future}")
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "INVALID_END_DATE"


def test_start_after_end_rejected(client):
    response = client.get(
        "/api/v1/analytics/motor-temperature?start_date=2026-06-10&end_date=2026-06-01"
    )
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "INVALID_DATE_RANGE"


def test_valid_date_range_within_90_days(client, mock_athena):
    mock_athena.return_value = []
    response = client.get(
        "/api/v1/analytics/motor-temperature?start_date=2026-06-01&end_date=2026-06-10"
    )
    assert response.status_code == 200


def test_invalid_cursor_too_short_422(client):
    response = client.get("/api/v1/analytics/motor-temperature?cursor=ab")
    assert response.status_code == 422


def test_invalid_cursor_bad_base64(client):
    response = client.get("/api/v1/analytics/motor-temperature?cursor=notvalid!!")
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "INVALID_CURSOR"


def test_no_data_response_shape(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/motor-temperature")
    assert response.status_code == 200
    data = response.json()
    assert data["data"] == []
    assert data["pagination"]["has_next"] is False
    assert data["meta"]["rows_returned"] == 0


def test_valid_data_type_casting(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "timestamp": "2026-06-30 10:00:00",
        "max_motor_temperature": "75.5", "motor_torque": "120.0", "motor_power": "45.0",
        "source": "mcu", "traction_motor_coolant_temperature": "60.0",
        "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/motor-temperature")
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["max_motor_temperature"] == 75.5
    assert item["motor_torque"] == 120.0


def test_null_field_stays_none(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "timestamp": None, "max_motor_temperature": None,
        "motor_torque": "1", "motor_power": "1", "source": "mcu",
        "traction_motor_coolant_temperature": "1", "dt": "2026-06-30",
        "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/motor-temperature")
    item = response.json()["data"][0]
    assert item["max_motor_temperature"] is None
    assert item["timestamp"] is None


def test_pagination_cursor_uses_last_shown_row_not_lookahead_row(client, mock_athena):
    """Regression test for the off-by-one pagination bug."""
    mock_athena.return_value = [
        {"registration_number": "AAA1111", "timestamp": None, "max_motor_temperature": "1",
         "motor_torque": "1", "motor_power": "1", "source": "mcu",
         "traction_motor_coolant_temperature": "1", "dt": "2026-06-30",
         "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "BBB2222", "timestamp": None, "max_motor_temperature": "1",
         "motor_torque": "1", "motor_power": "1", "source": "mcu",
         "traction_motor_coolant_temperature": "1", "dt": "2026-06-29",
         "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "CCC3333", "timestamp": None, "max_motor_temperature": "1",
         "motor_torque": "1", "motor_power": "1", "source": "mcu",
         "traction_motor_coolant_temperature": "1", "dt": "2026-06-28",
         "vendor": "intangles", "spv": "ULTRATECH"},
    ]
    response = client.get("/api/v1/analytics/motor-temperature?limit=2")
    assert response.status_code == 200
    data = response.json()
    assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
    assert data["pagination"]["has_next"] is True

    decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
    dt, reg = decoded.split("|")
    assert reg == "BBB2222"
    assert dt == "2026-06-29"


def test_limit_over_max_rejected(client):
    response = client.get("/api/v1/analytics/motor-temperature?limit=2500")
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# resolve_motor_temperature_source(vendor, spv, source)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("vendor,spv,source,expected", [
    (None, None, None, None),
    (None, None, "raw_parsed", "mcu_raw_parsed"),
    (None, None, "translated", "mcu"),
    ("intangles", None, "mcu", "mcu"),
    ("eka", None, None, "mcu_raw_parsed"),         # single-source vendor
    ("intangles", None, None, None),                # two sources: ambiguous
    (None, "GTI", None, "mcu"),                     # spv-based fallback
    (None, "NAGPUR", None, "mcu_raw_parsed"),
])
def test_resolve_motor_temperature_source(vendor, spv, source, expected):
    import importlib
    m = importlib.import_module("voltrack_job_apis.motor_temperature_apis")
    assert m.resolve_motor_temperature_source(vendor, spv, source) == expected


def test_resolve_rejects_source_not_valid_for_vendor():
    import importlib
    from fastapi import HTTPException
    m = importlib.import_module("voltrack_job_apis.motor_temperature_apis")
    with pytest.raises(HTTPException) as e:
        m.resolve_motor_temperature_source("eka", None, "mcu")
    assert e.value.status_code == 400
