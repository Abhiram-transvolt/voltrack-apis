"""
Deep test suite for voltrack_job_apis/soc_differential_apis.py (GET /soc-imbalance)

Regression emphasis:
- start_date/end_date support was entirely missing from this endpoint before
  (it's now added, mirroring temperature_differential/voltage_differential),
  and the parameter_validator registry now allows them.
"""
import base64
from datetime import date, timedelta

import pytest


def test_registration_number_partial_rejected(client):
    # BFI-1765 follow-up: a partial registration number (e.g. "MH40D") used
    # to silently prefix-match via LIKE and look like it "worked" even
    # though the full plate wasn't given. Now it's rejected outright.
    response = client.get("/api/v1/analytics/soc-imbalance?registration_number=MH12")
    assert response.status_code == 400


def test_registration_number_full_match_uses_equality(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/soc-imbalance?registration_number=MH12AB1234")
    query = mock_athena.call_args[0][0]
    assert "registration_number = 'MH12AB1234'" in query


def test_invalid_vendor(client):
    response = client.get("/api/v1/analytics/soc-imbalance?vendor=nope")
    assert response.status_code == 400


def test_invalid_spv(client):
    response = client.get("/api/v1/analytics/soc-imbalance?spv=nope")
    assert response.status_code == 400


def test_invalid_status_format(client):
    response = client.get("/api/v1/analytics/soc-imbalance?status=bad;status")
    assert response.status_code == 400
    assert "Invalid status format" in response.json()["detail"]


def test_status_normalized_to_uppercase(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/soc-imbalance?status=critical")
    query = mock_athena.call_args[0][0]
    assert "status = 'CRITICAL'" in query


def test_invalid_source_characters(client):
    response = client.get("/api/v1/analytics/soc-imbalance?vendor=eka&spv=umt&source=bad;src")
    assert response.status_code == 400


def test_invalid_cursor_bad_base64(client):
    response = client.get("/api/v1/analytics/soc-imbalance?cursor=not-valid-base64!!")
    assert response.status_code == 400
    assert "Invalid cursor" in response.json()["detail"]


def test_invalid_cursor_bad_date_format(client):
    cursor = base64.b64encode(b"not-a-date|MH12AB1234").decode()
    response = client.get(f"/api/v1/analytics/soc-imbalance?cursor={cursor}")
    assert response.status_code == 400
    assert "Invalid cursor date format" in response.json()["detail"]


def test_invalid_cursor_bad_registration_format(client):
    cursor = base64.b64encode(b"2026-06-30|bad_reg!").decode()
    response = client.get(f"/api/v1/analytics/soc-imbalance?cursor={cursor}")
    assert response.status_code == 400
    assert "Invalid cursor registration format" in response.json()["detail"]


def test_no_data(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/soc-imbalance?registration_number=MH12AB1234")
    assert response.status_code == 200
    assert response.json()["data"] == []


def test_valid_data(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "max_imbalance_pack": "A",
        "diff_time": "2026-06-30T10:00:00.000", "pack_a_soc": "50.5", "pack_b_soc": "48.0",
        "pack_c_soc": None, "max_soc": "50.5", "min_soc": "48.0", "soc_pack_diff": "2.5",
        "status": "NORMAL", "source": "raw_parsed", "dt": "2026-06-30",
        "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/soc-imbalance?registration_number=MH12AB1234")
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["max_soc"] == 50.5
    assert item["soc_pack_diff"] == 2.5
    assert item["dt"] == "2026-06-30"


def test_schema_columns_are_returned_and_session_fields_converted(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234",
        "max_imbalance_pack": "A",
        "diff_time": "2026-06-30T10:00:00.000",
        "pack_a_soc": "50.5",
        "pack_b_soc": "48.0",
        "pack_c_soc": "49.0",
        "max_soc": "50.5",
        "min_soc": "48.0",
        "soc_pack_diff": "2.5",
        "status": "HIGH",
        "source": "raw_parsed",
        "imbalance_duration_min": "15.0",
        "imbalance_longest_session_min": "12.5",
        "imbalance_longest_session_start": "2026-06-30T10:00:00.000",
        "imbalance_longest_session_end": "2026-06-30T10:12:30.000",
        "imbalance_longest_session_status": "HIGH",
        "dt": "2026-06-30",
        "vendor": "intangles",
        "spv": "ULTRATECH",
    }]

    response = client.get("/api/v1/analytics/soc-imbalance?registration_number=MH12AB1234")

    assert response.status_code == 200
    item = response.json()["data"][0]
    expected_columns = {
        "registration_number", "max_imbalance_pack", "diff_time",
        "pack_a_soc", "pack_b_soc", "pack_c_soc", "max_soc", "min_soc",
        "soc_pack_diff", "status", "source", "imbalance_duration_min",
        "imbalance_longest_session_min", "imbalance_longest_session_start",
        "imbalance_longest_session_end", "imbalance_longest_session_status",
        "dt", "vendor", "spv",
    }
    assert expected_columns.issubset(item)
    assert item["imbalance_duration_min"] == 15.0
    assert item["imbalance_longest_session_min"] == 12.5
    assert item["imbalance_longest_session_start"] == "2026-06-30T10:00:00"
    assert item["imbalance_longest_session_end"] == "2026-06-30T10:12:30"

    query = mock_athena.call_args[0][0]
    assert "imbalance_duration_min" in query
    assert "imbalance_longest_session_min" in query
    assert "imbalance_longest_session_start" in query
    assert "imbalance_longest_session_end" in query
    assert "imbalance_longest_session_status" in query


# ---------------------------------------------------------------------------
# start_date / end_date (regression: previously unsupported entirely)
# ---------------------------------------------------------------------------
def test_start_date_and_end_date_now_accepted(client, mock_athena):
    """Regression: this endpoint used to have no date-range support at all --
    passing these params used to be silently dropped by FastAPI (they weren't
    even declared on the function signature)."""
    mock_athena.return_value = []
    response = client.get(
        "/api/v1/analytics/soc-imbalance?start_date=2026-06-01&end_date=2026-06-10"
    )
    assert response.status_code == 200
    query = mock_athena.call_args[0][0]
    assert "dt BETWEEN DATE '2026-06-01' AND DATE '2026-06-10'" in query


def test_no_dates_defaults_to_yesterday(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/soc-imbalance")
    query = mock_athena.call_args[0][0]
    assert "dt = DATE" in query
    assert "BETWEEN" not in query


def test_only_start_date_rejected(client):
    response = client.get("/api/v1/analytics/soc-imbalance?start_date=2026-06-01")
    assert response.status_code == 400
    assert "must be provided together" in response.json()["detail"]


def test_only_end_date_rejected(client):
    response = client.get("/api/v1/analytics/soc-imbalance?end_date=2026-06-01")
    assert response.status_code == 400


def test_future_start_date_rejected(client):
    future = (date.today() + timedelta(days=3)).isoformat()
    response = client.get(f"/api/v1/analytics/soc-imbalance?start_date={future}&end_date={future}")
    assert response.status_code == 400
    assert "cannot be in the future" in response.json()["detail"]


def test_start_after_end_rejected(client):
    response = client.get(
        "/api/v1/analytics/soc-imbalance?start_date=2026-06-10&end_date=2026-06-01"
    )
    assert response.status_code == 400
    assert "cannot be greater than" in response.json()["detail"]


def test_date_params_registered_in_allow_list(client, mock_athena):
    """Regression: pack-voltage-differential/soc-differential registry
    entries now list start_date/end_date as allowed optional params."""
    mock_athena.return_value = []
    response = client.get(
        "/api/v1/analytics/soc-imbalance?start_date=2026-06-01&end_date=2026-06-02&status=NORMAL"
    )
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Pagination
# ---------------------------------------------------------------------------
def test_pagination_cursor_uses_last_shown_row(client, mock_athena):
    mock_athena.return_value = [
        {"registration_number": "AAA1111", "max_imbalance_pack": "A", "diff_time": None,
         "pack_a_soc": "1", "pack_b_soc": "1", "pack_c_soc": None, "max_soc": "1", "min_soc": "1",
         "soc_pack_diff": "1", "status": "NORMAL", "source": "raw_parsed", "dt": "2026-06-30",
         "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "BBB2222", "max_imbalance_pack": "A", "diff_time": None,
         "pack_a_soc": "1", "pack_b_soc": "1", "pack_c_soc": None, "max_soc": "1", "min_soc": "1",
         "soc_pack_diff": "1", "status": "NORMAL", "source": "raw_parsed", "dt": "2026-06-29",
         "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "CCC3333", "max_imbalance_pack": "A", "diff_time": None,
         "pack_a_soc": "1", "pack_b_soc": "1", "pack_c_soc": None, "max_soc": "1", "min_soc": "1",
         "soc_pack_diff": "1", "status": "NORMAL", "source": "raw_parsed", "dt": "2026-06-28",
         "vendor": "intangles", "spv": "ULTRATECH"},
    ]
    response = client.get("/api/v1/analytics/soc-imbalance?limit=2")
    data = response.json()
    assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
    decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
    dt, reg = decoded.split("|")
    assert reg == "BBB2222"
    assert dt == "2026-06-29"


def test_limit_boundaries(client):
    assert client.get("/api/v1/analytics/soc-imbalance?limit=0").status_code == 422
    assert client.get("/api/v1/analytics/soc-imbalance?limit=2001").status_code == 422
