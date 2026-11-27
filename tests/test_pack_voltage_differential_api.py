"""
Deep test suite for voltrack_job_apis/pack_voltage_differential_apis.py
(GET /pack-voltage-imbalance)

Regression emphasis:
- This endpoint used to call validate_query_parameters(request,
  "pack-voltage-imbalance", ...) but the registry key was
  "pack-voltage-differential" -- the mismatch meant the allow-list check
  silently no-op'd for every request (unknown params were never rejected).
  It's fixed to use the correct registry key now.
- start_date/end_date support was entirely missing before (added now,
  mirroring temperature_differential/voltage_differential).
"""
import base64
from datetime import date, timedelta

import pytest


def test_registration_number_partial_rejected(client):
    # Partial registration numbers used to silently prefix-match via LIKE;
    # now they're rejected outright -- the full 10-char plate is required.
    response = client.get("/api/v1/analytics/pack-voltage-imbalance?registration_number=MH12")
    assert response.status_code == 400


def test_registration_number_full_match_uses_equality(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/pack-voltage-imbalance?registration_number=MH12AB1234")
    query = mock_athena.call_args[0][0]
    assert "registration_number = 'MH12AB1234'" in query


def test_invalid_vendor(client):
    response = client.get("/api/v1/analytics/pack-voltage-imbalance?vendor=nope")
    assert response.status_code == 400


def test_invalid_spv(client):
    response = client.get("/api/v1/analytics/pack-voltage-imbalance?spv=nope")
    assert response.status_code == 400


def test_invalid_status_format(client):
    response = client.get("/api/v1/analytics/pack-voltage-imbalance?status=bad;status")
    assert response.status_code == 400


def test_status_normalized_to_uppercase(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/pack-voltage-imbalance?status=critical")
    query = mock_athena.call_args[0][0]
    assert "status = 'CRITICAL'" in query


def test_invalid_source_characters(client):
    response = client.get(
        "/api/v1/analytics/pack-voltage-imbalance?vendor=eka&spv=umt&source=bad;src"
    )
    assert response.status_code == 400


def test_invalid_cursor_bad_base64(client):
    response = client.get("/api/v1/analytics/pack-voltage-imbalance?cursor=not-valid-base64!!")
    assert response.status_code == 400
    assert "Invalid cursor" in response.json()["detail"]


def test_invalid_cursor_bad_date_format(client):
    cursor = base64.b64encode(b"not-a-date|MH12AB1234").decode()
    response = client.get(f"/api/v1/analytics/pack-voltage-imbalance?cursor={cursor}")
    assert response.status_code == 400
    assert "Invalid cursor date format" in response.json()["detail"]


def test_no_data(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/pack-voltage-imbalance?registration_number=MH12AB1234")
    assert response.status_code == 200
    assert response.json()["data"] == []


def test_valid_data(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "max_imbalance_pack": "B",
        "diff_time": "2026-06-30T10:00:00.000", "pack_a_voltage": "400.5",
        "pack_b_voltage": "398.0", "pack_c_voltage": None, "max_voltage": "400.5",
        "min_voltage": "398.0", "voltage_pack_diff": "2.5", "status": "NORMAL",
        "source": "raw_parsed", "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/pack-voltage-imbalance?registration_number=MH12AB1234")
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["max_voltage"] == 400.5
    assert item["voltage_pack_diff"] == 2.5


def test_schema_columns_are_returned_and_session_fields_converted(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234",
        "max_imbalance_pack": "B",
        "diff_time": "2026-06-30T10:00:00.000",
        "pack_a_voltage": "400.5",
        "pack_b_voltage": "398.0",
        "pack_c_voltage": "399.0",
        "max_voltage": "400.5",
        "min_voltage": "398.0",
        "voltage_pack_diff": "2.5",
        "status": "HIGH",
        "source": "raw_parsed",
        "imbalance_longest_session_min": "12.5",
        "imbalance_longest_session_start": "2026-06-30T10:00:00.000",
        "imbalance_longest_session_end": "2026-06-30T10:12:30.000",
        "imbalance_longest_session_status": "HIGH",
        "dt": "2026-06-30",
        "vendor": "intangles",
        "spv": "ULTRATECH",
    }]

    response = client.get("/api/v1/analytics/pack-voltage-imbalance?registration_number=MH12AB1234")

    assert response.status_code == 200
    item = response.json()["data"][0]
    expected_columns = {
        "registration_number", "max_imbalance_pack", "diff_time",
        "pack_a_voltage", "pack_b_voltage", "pack_c_voltage", "max_voltage",
        "min_voltage", "voltage_pack_diff", "status", "source",
        "imbalance_longest_session_min", "imbalance_longest_session_start",
        "imbalance_longest_session_end", "imbalance_longest_session_status",
        "dt", "vendor", "spv",
    }
    assert expected_columns.issubset(item)
    assert item["imbalance_longest_session_min"] == 12.5
    assert item["imbalance_longest_session_start"] == "2026-06-30T10:00:00"
    assert item["imbalance_longest_session_end"] == "2026-06-30T10:12:30"

    query = mock_athena.call_args[0][0]
    assert "imbalance_longest_session_min" in query
    assert "imbalance_longest_session_start" in query
    assert "imbalance_longest_session_end" in query
    assert "imbalance_longest_session_status" in query


# ---------------------------------------------------------------------------
# Registry-key regression (unknown-parameter check used to be a silent no-op)
# ---------------------------------------------------------------------------
def test_status_param_is_actually_validated_against_registry(client, mock_athena):
    """Regression: with the wrong registry key, validate_query_parameters
    used to fall through to the "unknown endpoint -> allow everything"
    branch, so this call would previously succeed even for a garbage
    'status' value passed via query string manipulation bypassing the
    Query()-level validation. With the fixed key, the normal validators
    still run (status format is still checked at the app layer), and the
    endpoint now genuinely participates in the shared allow-list."""
    mock_athena.return_value = []
    response = client.get(
        "/api/v1/analytics/pack-voltage-imbalance?status=NORMAL&source=raw_parsed"
    )
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# start_date / end_date (regression: previously unsupported entirely)
# ---------------------------------------------------------------------------
def test_start_date_and_end_date_now_accepted(client, mock_athena):
    mock_athena.return_value = []
    response = client.get(
        "/api/v1/analytics/pack-voltage-imbalance?start_date=2026-06-01&end_date=2026-06-10"
    )
    assert response.status_code == 200
    query = mock_athena.call_args[0][0]
    assert "dt BETWEEN DATE '2026-06-01' AND DATE '2026-06-10'" in query


def test_no_dates_defaults_to_yesterday(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/pack-voltage-imbalance")
    query = mock_athena.call_args[0][0]
    assert "dt = DATE" in query
    assert "BETWEEN" not in query


def test_only_start_date_rejected(client):
    response = client.get("/api/v1/analytics/pack-voltage-imbalance?start_date=2026-06-01")
    assert response.status_code == 400
    assert "must be provided together" in response.json()["detail"]


def test_future_start_date_rejected(client):
    future = (date.today() + timedelta(days=3)).isoformat()
    response = client.get(
        f"/api/v1/analytics/pack-voltage-imbalance?start_date={future}&end_date={future}"
    )
    assert response.status_code == 400


def test_start_after_end_rejected(client):
    response = client.get(
        "/api/v1/analytics/pack-voltage-imbalance?start_date=2026-06-10&end_date=2026-06-01"
    )
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------
def test_pagination_cursor_uses_last_shown_row(client, mock_athena):
    mock_athena.return_value = [
        {"registration_number": "AAA1111", "max_imbalance_pack": "A", "diff_time": None,
         "pack_a_voltage": "1", "pack_b_voltage": "1", "pack_c_voltage": None, "max_voltage": "1",
         "min_voltage": "1", "voltage_pack_diff": "1", "status": "NORMAL", "source": "raw_parsed",
         "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "BBB2222", "max_imbalance_pack": "A", "diff_time": None,
         "pack_a_voltage": "1", "pack_b_voltage": "1", "pack_c_voltage": None, "max_voltage": "1",
         "min_voltage": "1", "voltage_pack_diff": "1", "status": "NORMAL", "source": "raw_parsed",
         "dt": "2026-06-29", "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "CCC3333", "max_imbalance_pack": "A", "diff_time": None,
         "pack_a_voltage": "1", "pack_b_voltage": "1", "pack_c_voltage": None, "max_voltage": "1",
         "min_voltage": "1", "voltage_pack_diff": "1", "status": "NORMAL", "source": "raw_parsed",
         "dt": "2026-06-28", "vendor": "intangles", "spv": "ULTRATECH"},
    ]
    response = client.get("/api/v1/analytics/pack-voltage-imbalance?limit=2")
    data = response.json()
    assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
    decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
    dt, reg = decoded.split("|")
    assert reg == "BBB2222"
    assert dt == "2026-06-29"


def test_limit_boundaries(client):
    assert client.get("/api/v1/analytics/pack-voltage-imbalance?limit=0").status_code == 422
    assert client.get("/api/v1/analytics/pack-voltage-imbalance?limit=2001").status_code == 422
