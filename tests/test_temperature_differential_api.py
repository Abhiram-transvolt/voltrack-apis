"""
Deep test suite for voltrack_job_apis/temperature_differential_apis.py
(GET /temperature-differential)
"""
import base64
from datetime import date, timedelta

import pytest


def test_invalid_registration_number(client):
    response = client.get("/api/v1/analytics/temperature-differential?registration_number=bad!")
    assert response.status_code == 400


def test_invalid_vendor(client):
    response = client.get("/api/v1/analytics/temperature-differential?vendor=nope")
    assert response.status_code == 400


def test_invalid_spv(client):
    response = client.get("/api/v1/analytics/temperature-differential?spv=nope")
    assert response.status_code == 400


def test_invalid_source_characters(client):
    response = client.get(
        "/api/v1/analytics/temperature-differential?vendor=eka&spv=umt&source=bad;src"
    )
    assert response.status_code == 400


def test_invalid_cursor(client):
    response = client.get("/api/v1/analytics/temperature-differential?cursor=not-valid-base64!!")
    assert response.status_code == 400
    assert "Invalid cursor" in response.json()["detail"]


def test_only_start_date_rejected(client):
    response = client.get("/api/v1/analytics/temperature-differential?start_date=2026-06-01")
    assert response.status_code == 400
    assert "must be provided together" in response.json()["detail"]


def test_future_date_rejected(client):
    future = (date.today() + timedelta(days=3)).isoformat()
    response = client.get(
        f"/api/v1/analytics/temperature-differential?start_date={future}&end_date={future}"
    )
    assert response.status_code == 400


def test_start_after_end_rejected(client):
    response = client.get(
        "/api/v1/analytics/temperature-differential?start_date=2026-06-10&end_date=2026-06-01"
    )
    assert response.status_code == 400


def test_no_dates_defaults_to_yesterday(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/temperature-differential")
    query = mock_athena.call_args[0][0]
    assert "dt = DATE" in query


def test_no_data(client, mock_athena):
    mock_athena.return_value = []
    response = client.get(
        "/api/v1/analytics/temperature-differential?registration_number=MH12AB1234"
    )
    assert response.status_code == 200
    assert response.json()["data"] == []


def test_valid_data(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234",
        "pack_a_highest_temp": "45.5", "pack_a_lowest_temp": "35.0", "pack_a_diff": "10.5",
        "pack_a_diff_time": "2026-06-30T10:00:00.000",
        "pack_b_highest_temp": None, "pack_b_lowest_temp": None, "pack_b_diff": None,
        "pack_b_diff_time": None,
        "pack_c_highest_temp": None, "pack_c_lowest_temp": None, "pack_c_diff": None,
        "pack_c_diff_time": None,
        "source": "raw_parsed", "high_diff_count": "2", "dt": "2026-06-30",
        "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get(
        "/api/v1/analytics/temperature-differential?registration_number=MH12AB1234"
    )
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["pack_a_diff"] == 10.5
    assert item["high_diff_count"] == 2.0


def test_vendor_spv_normalized(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/temperature-differential?vendor=INTANGLES&spv=umt")
    query = mock_athena.call_args[0][0]
    assert "vendor = 'intangles'" in query
    assert "spv = 'UMT'" in query


def test_default_source_from_vendor_spv(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/temperature-differential?vendor=eka&spv=umt")
    query = mock_athena.call_args[0][0]
    assert "source = 'raw_parsed'" in query


def test_pagination_cursor_uses_last_shown_row(client, mock_athena):
    mock_athena.return_value = [
        {"registration_number": "AAA1111", "pack_a_highest_temp": "1", "pack_a_lowest_temp": "1",
         "pack_a_diff": "1", "pack_a_diff_time": None, "pack_b_highest_temp": None,
         "pack_b_lowest_temp": None, "pack_b_diff": None, "pack_b_diff_time": None,
         "pack_c_highest_temp": None, "pack_c_lowest_temp": None, "pack_c_diff": None,
         "pack_c_diff_time": None, "source": "raw_parsed", "high_diff_count": "1",
         "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "BBB2222", "pack_a_highest_temp": "1", "pack_a_lowest_temp": "1",
         "pack_a_diff": "1", "pack_a_diff_time": None, "pack_b_highest_temp": None,
         "pack_b_lowest_temp": None, "pack_b_diff": None, "pack_b_diff_time": None,
         "pack_c_highest_temp": None, "pack_c_lowest_temp": None, "pack_c_diff": None,
         "pack_c_diff_time": None, "source": "raw_parsed", "high_diff_count": "1",
         "dt": "2026-06-29", "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "CCC3333", "pack_a_highest_temp": "1", "pack_a_lowest_temp": "1",
         "pack_a_diff": "1", "pack_a_diff_time": None, "pack_b_highest_temp": None,
         "pack_b_lowest_temp": None, "pack_b_diff": None, "pack_b_diff_time": None,
         "pack_c_highest_temp": None, "pack_c_lowest_temp": None, "pack_c_diff": None,
         "pack_c_diff_time": None, "source": "raw_parsed", "high_diff_count": "1",
         "dt": "2026-06-28", "vendor": "intangles", "spv": "ULTRATECH"},
    ]
    response = client.get("/api/v1/analytics/temperature-differential?limit=2")
    data = response.json()
    assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
    decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
    dt, reg = decoded.split("|")
    assert reg == "BBB2222"
    assert dt == "2026-06-29"


def test_limit_over_max_rejected(client):
    response = client.get("/api/v1/analytics/temperature-differential?limit=2500")
    assert response.status_code == 422
