"""
Deep test suite for voltrack_job_apis/voltage_differential_apis.py (GET /voltage-differential)
"""
import base64
from datetime import date, timedelta

import pytest


def test_invalid_registration_number(client):
    response = client.get("/api/v1/analytics/voltage-differential?registration_number=bad!")
    assert response.status_code == 400


def test_registration_number_partial_rejected(client):
    # BFI-1768: a partial value like "MP" used to slip through with no
    # error/info message. Registration numbers must be the full 10-char
    # plate now.
    response = client.get("/api/v1/analytics/voltage-differential?registration_number=MP")
    assert response.status_code == 400


def test_invalid_vendor(client):
    response = client.get("/api/v1/analytics/voltage-differential?vendor=nope")
    assert response.status_code == 400


def test_invalid_spv(client):
    response = client.get("/api/v1/analytics/voltage-differential?spv=nope")
    assert response.status_code == 400


def test_invalid_source_characters(client):
    response = client.get(
        "/api/v1/analytics/voltage-differential?vendor=eka&spv=umt&source=bad;src"
    )
    assert response.status_code == 400


def test_invalid_cursor(client):
    response = client.get("/api/v1/analytics/voltage-differential?cursor=not-valid-base64!!")
    assert response.status_code == 400
    assert "Invalid cursor" in response.json()["detail"]


def test_only_start_date_rejected(client):
    response = client.get("/api/v1/analytics/voltage-differential?start_date=2026-06-01")
    assert response.status_code == 400
    assert "must be provided together" in response.json()["detail"]


def test_future_date_rejected(client):
    future = (date.today() + timedelta(days=3)).isoformat()
    response = client.get(
        f"/api/v1/analytics/voltage-differential?start_date={future}&end_date={future}"
    )
    assert response.status_code == 400


def test_start_after_end_rejected(client):
    response = client.get(
        "/api/v1/analytics/voltage-differential?start_date=2026-06-10&end_date=2026-06-01"
    )
    assert response.status_code == 400


def test_no_dates_defaults_to_yesterday(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/voltage-differential")
    query = mock_athena.call_args[0][0]
    assert "dt = DATE" in query


def test_no_data(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/voltage-differential?registration_number=MH12AB1234")
    assert response.status_code == 200
    assert response.json()["data"] == []


def test_valid_data(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "max_imbalance_pack": "A",
        "pack_a_max_cell_volt": "4.2", "pack_a_min_cell_volt": "4.0", "pack_a_diff": "0.2",
        "pack_a_diff_time": "2026-06-30T10:00:00",
        "pack_b_max_cell_volt": None, "pack_b_min_cell_volt": None, "pack_b_diff": None,
        "pack_b_diff_time": None,
        "pack_c_max_cell_volt": None, "pack_c_min_cell_volt": None, "pack_c_diff": None,
        "pack_c_diff_time": None,
        "high_diff_count": "3", "high_diff_duration_min": "15.5",
        "high_diff_longest_session_min": "12.5",
        "high_diff_longest_session_start": "2026-06-30T10:00:00",
        "high_diff_longest_session_end": "2026-06-30T10:12:30",
        "high_diff_longest_session_status": "completed", "source": "raw_parsed",
        "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/voltage-differential?registration_number=MH12AB1234")
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["pack_a_diff"] == 0.2
    assert item["pack_a_diff_time"] == "2026-06-30T10:00:00"
    assert item["high_diff_count"] == 3.0
    assert item["high_diff_longest_session_min"] == 12.5
    assert item["high_diff_longest_session_start"] == "2026-06-30T10:00:00"
    assert item["high_diff_longest_session_end"] == "2026-06-30T10:12:30"
    assert item["high_diff_longest_session_status"] == "completed"
    query = mock_athena.call_args[0][0]
    for field in (
        "pack_a_diff_time",
        "pack_b_diff_time",
        "pack_c_diff_time",
        "high_diff_longest_session_min",
        "high_diff_longest_session_start",
        "high_diff_longest_session_end",
        "high_diff_longest_session_status",
    ):
        assert field in query


def test_vendor_spv_normalized(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/voltage-differential?vendor=INTANGLES&spv=mbmt")
    query = mock_athena.call_args[0][0]
    assert "vendor = 'intangles'" in query
    assert "spv = 'MBMT'" in query


def test_default_source_from_vendor_spv(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/voltage-differential?vendor=intangles&spv=mbmt")
    query = mock_athena.call_args[0][0]
    assert "source = 'translated'" in query


def test_pagination_cursor_uses_last_shown_row(client, mock_athena):
    mock_athena.return_value = [
        {"registration_number": "AAA1111", "max_imbalance_pack": "A", "pack_a_max_cell_volt": "1",
         "pack_a_min_cell_volt": "1", "pack_a_diff": "1", "pack_b_max_cell_volt": None,
         "pack_b_min_cell_volt": None, "pack_b_diff": None, "pack_c_max_cell_volt": None,
         "pack_c_min_cell_volt": None, "pack_c_diff": None, "high_diff_count": "1",
         "high_diff_duration_min": "1", "source": "raw_parsed", "dt": "2026-06-30",
         "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "BBB2222", "max_imbalance_pack": "A", "pack_a_max_cell_volt": "1",
         "pack_a_min_cell_volt": "1", "pack_a_diff": "1", "pack_b_max_cell_volt": None,
         "pack_b_min_cell_volt": None, "pack_b_diff": None, "pack_c_max_cell_volt": None,
         "pack_c_min_cell_volt": None, "pack_c_diff": None, "high_diff_count": "1",
         "high_diff_duration_min": "1", "source": "raw_parsed", "dt": "2026-06-29",
         "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "CCC3333", "max_imbalance_pack": "A", "pack_a_max_cell_volt": "1",
         "pack_a_min_cell_volt": "1", "pack_a_diff": "1", "pack_b_max_cell_volt": None,
         "pack_b_min_cell_volt": None, "pack_b_diff": None, "pack_c_max_cell_volt": None,
         "pack_c_min_cell_volt": None, "pack_c_diff": None, "high_diff_count": "1",
         "high_diff_duration_min": "1", "source": "raw_parsed", "dt": "2026-06-28",
         "vendor": "intangles", "spv": "ULTRATECH"},
    ]
    response = client.get("/api/v1/analytics/voltage-differential?limit=2")
    data = response.json()
    assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
    decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
    dt, reg = decoded.split("|")
    assert reg == "BBB2222"
    assert dt == "2026-06-29"


def test_limit_over_max_rejected(client):
    response = client.get("/api/v1/analytics/voltage-differential?limit=2500")
    assert response.status_code == 422
