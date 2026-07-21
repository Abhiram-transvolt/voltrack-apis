"""
Deep test suite for voltrack_job_apis/battery_voltage_apis.py (GET /battery-voltage)

Regression emphasis:
- vendor/spv now go through strict validate_vendor_strict/validate_spv_strict
  normalization (previously used a loose validate_safe_string, allowing any
  case-sensitive junk through and producing silent empty results).
- Cursor pagination off-by-one fix.
- Validation errors raised inside the endpoint's try block now propagate as
  400 instead of being swallowed into a generic 500.
"""
import base64
from datetime import date, timedelta

import pytest


def test_invalid_cursor_now_returns_400(client):
    """Regression: previously the whole endpoint body ran inside one bare
    `except Exception`, so even a deliberate 400 raised by decode_cursor got
    converted into a generic 500."""
    response = client.get("/api/v1/analytics/battery-voltage?cursor=INVALID")
    assert response.status_code == 400
    assert "Invalid cursor" in response.json()["detail"]


def test_invalid_registration_number_returns_400(client):
    response = client.get("/api/v1/analytics/battery-voltage?registration_number=bad_reg!")
    assert response.status_code == 400
    assert "Invalid registration_number" in response.json()["detail"]


def test_invalid_vendor_returns_400(client):
    response = client.get("/api/v1/analytics/battery-voltage?vendor=not_a_real_vendor")
    assert response.status_code == 400


def test_invalid_spv_returns_400(client):
    response = client.get("/api/v1/analytics/battery-voltage?spv=not_a_real_spv")
    assert response.status_code == 400


def test_future_start_date_returns_400(client):
    future = (date.today() + timedelta(days=3)).isoformat()
    response = client.get(f"/api/v1/analytics/battery-voltage?start_date={future}&end_date={future}")
    assert response.status_code == 400


def test_only_one_date_provided_returns_400(client):
    response = client.get("/api/v1/analytics/battery-voltage?start_date=2026-06-01")
    assert response.status_code == 400


def test_no_data(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/battery-voltage?registration_number=MH12AB1234")
    assert response.status_code == 200
    data = response.json()
    assert len(data.get("data", [])) == 0


def test_valid_data(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234",
        "voltage_min": "350.2",
        "voltage_max": "400.5",
        "current_min": "1.0",
        "current_max": "50.0",
        "source": "raw_parsed",
        "dt": "2026-06-30",
        "vendor": "intangles",
        "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/battery-voltage?registration_number=MH12AB1234")
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["voltage_min"] == 350.2
    assert item["voltage_max"] == 400.5
    assert item["current_min"] == 1.0
    assert item["current_max"] == 50.0


def test_null_field_stays_none(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "voltage_min": None, "voltage_max": "400.5",
        "source": "raw_parsed", "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/battery-voltage?registration_number=MH12AB1234")
    item = response.json()["data"][0]
    assert item["voltage_min"] is None


def test_non_numeric_value_falls_back_safely(client, mock_athena):
    """cast_row_types has a broad except-and-keep-original fallback for
    values that fail float() conversion."""
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "voltage_min": "not-a-number",
        "source": "raw_parsed", "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/battery-voltage?registration_number=MH12AB1234")
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["voltage_min"] == "not-a-number"


def test_vendor_and_spv_normalized_in_query(client, mock_athena):
    """Regression: previously vendor/spv went through a loose validator that
    did NOT lowercase/uppercase them, causing case-sensitive query mismatches."""
    mock_athena.return_value = []
    client.get("/api/v1/analytics/battery-voltage?vendor=INTANGLES&spv=ultratech")
    query = mock_athena.call_args[0][0]
    assert "vendor = 'intangles'" in query
    assert "spv = 'ULTRATECH'" in query


def test_default_source_applied_from_vendor_and_spv(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/battery-voltage?vendor=eka&spv=umt")
    query = mock_athena.call_args[0][0]
    assert "source = 'raw_parsed'" in query


def test_explicit_source_overrides_default(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/battery-voltage?vendor=eka&spv=umt&source=custom")
    query = mock_athena.call_args[0][0]
    assert "source = 'custom'" in query


def test_limit_over_max_rejected(client):
    response = client.get("/api/v1/analytics/battery-voltage?limit=5000")
    assert response.status_code == 422


def test_pagination_cursor_uses_last_shown_row_not_lookahead_row(client, mock_athena):
    """Regression test for the off-by-one pagination bug."""
    mock_athena.return_value = [
        {"registration_number": "AAA1111", "voltage_min": "1", "dt": "2026-06-30",
         "source": "raw_parsed", "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "BBB2222", "voltage_min": "2", "dt": "2026-06-29",
         "source": "raw_parsed", "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "CCC3333", "voltage_min": "3", "dt": "2026-06-28",
         "source": "raw_parsed", "vendor": "intangles", "spv": "ULTRATECH"},
    ]
    response = client.get("/api/v1/analytics/battery-voltage?limit=2")
    assert response.status_code == 200
    data = response.json()
    assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
    assert data["pagination"]["has_next"] is True

    decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
    dt, reg = decoded.split("|")
    assert reg == "BBB2222"
    assert dt == "2026-06-29"


def test_pagination_no_next_cursor_when_all_rows_fit(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "AAA1111", "voltage_min": "1", "dt": "2026-06-30",
        "source": "raw_parsed", "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/battery-voltage?limit=5")
    data = response.json()
    assert data["pagination"]["has_next"] is False
    assert data["pagination"]["next_cursor"] is None
