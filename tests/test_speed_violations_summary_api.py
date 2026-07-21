"""
Deep test suite for voltrack_job_apis/speed_violations_summary_apis.py
(GET /speed-violations)
"""
import base64

import pytest


def test_invalid_registration_number(client):
    response = client.get("/api/v1/analytics/speed-violations?registration_number=bad!")
    assert response.status_code == 400


def test_invalid_vendor(client):
    response = client.get("/api/v1/analytics/speed-violations?vendor=nope")
    assert response.status_code == 400


def test_invalid_source_characters(client):
    response = client.get("/api/v1/analytics/speed-violations?vendor=eka&spv=umt&source=bad;src")
    assert response.status_code == 400


def test_invalid_cursor(client):
    response = client.get("/api/v1/analytics/speed-violations?cursor=not-valid!!")
    assert response.status_code == 400
    assert "Invalid cursor" in response.json()["detail"]


def test_partial_date_range_allowed(client, mock_athena):
    """This endpoint's build_filters allows a one-sided date range."""
    mock_athena.return_value = []
    client.get("/api/v1/analytics/speed-violations?start_date=2026-06-01")
    query = mock_athena.call_args[0][0]
    assert "dt >= DATE '2026-06-01'" in query
    assert "dt <=" not in query


def test_no_dates_defaults_to_yesterday(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/speed-violations")
    query = mock_athena.call_args[0][0]
    assert "dt = DATE" in query


def test_no_data(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/speed-violations?registration_number=MH12AB1234")
    assert response.status_code == 200
    assert response.json()["data"] == []


def test_valid_data_numeric_duration(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "dt": "2026-06-30",
        "start_time": "2026-06-30 10:00:00", "end_time": "2026-06-30 10:02:00",
        "duration": "120", "start_speed": "45.0", "max_speed": "85.5",
        "max_speed_time": "2026-06-30 10:01:00", "latitude": "19.0760",
        "longitude": "72.8777", "gps_time": "1234567890", "readings_count": "5",
        "speed_threshold": "80.0", "source": "raw_parsed", "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/speed-violations?registration_number=MH12AB1234")
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["duration"] == 120.0
    assert item["start_speed"] == 45.0
    assert item["max_speed"] == 85.5
    assert item["readings_count"] == 5


def test_duration_parses_hh_mm_ss_format(client, mock_athena):
    """parse_duration also accepts HH:MM:SS strings and converts to seconds."""
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "dt": "2026-06-30",
        "start_time": "2026-06-30 10:00:00", "end_time": "2026-06-30 10:02:05",
        "duration": "00:02:05", "start_speed": "45.0", "max_speed": "85.5",
        "max_speed_time": None, "latitude": None, "longitude": None,
        "gps_time": None, "readings_count": "5", "speed_threshold": "80.0",
        "source": "raw_parsed", "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/speed-violations?registration_number=MH12AB1234")
    item = response.json()["data"][0]
    assert item["duration"] == 125  # 2*60 + 5


def test_non_numeric_safe_fields_become_none(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "dt": "2026-06-30",
        "start_time": "2026-06-30 10:00:00", "end_time": None, "duration": "not-a-duration",
        "start_speed": "not-a-number", "max_speed": None, "max_speed_time": None,
        "latitude": None, "longitude": None, "gps_time": None, "readings_count": "not-an-int",
        "speed_threshold": None, "source": "raw_parsed", "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/speed-violations?registration_number=MH12AB1234")
    item = response.json()["data"][0]
    assert item["duration"] is None
    assert item["start_speed"] is None
    assert item["readings_count"] is None


def test_vendor_spv_normalized(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/speed-violations?vendor=INTANGLES&spv=vecv")
    query = mock_athena.call_args[0][0]
    assert "vendor = 'intangles'" in query
    assert "spv = 'VECV'" in query


def test_default_source_from_vendor_spv(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/speed-violations?vendor=propel&spv=star_cement")
    query = mock_athena.call_args[0][0]
    assert "source = 'translated'" in query


def test_pagination_cursor_uses_last_shown_row(client, mock_athena):
    mock_athena.return_value = [
        {"registration_number": "AAA1111", "dt": "2026-06-30", "start_time": None, "end_time": None,
         "duration": "1", "start_speed": "1", "max_speed": "1", "max_speed_time": None,
         "latitude": None, "longitude": None, "gps_time": None, "readings_count": "1",
         "speed_threshold": None, "source": "raw_parsed", "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "BBB2222", "dt": "2026-06-29", "start_time": None, "end_time": None,
         "duration": "1", "start_speed": "1", "max_speed": "1", "max_speed_time": None,
         "latitude": None, "longitude": None, "gps_time": None, "readings_count": "1",
         "speed_threshold": None, "source": "raw_parsed", "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "CCC3333", "dt": "2026-06-28", "start_time": None, "end_time": None,
         "duration": "1", "start_speed": "1", "max_speed": "1", "max_speed_time": None,
         "latitude": None, "longitude": None, "gps_time": None, "readings_count": "1",
         "speed_threshold": None, "source": "raw_parsed", "vendor": "intangles", "spv": "ULTRATECH"},
    ]
    response = client.get("/api/v1/analytics/speed-violations?limit=2")
    data = response.json()
    assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
    decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
    dt, reg = decoded.split("|")
    assert reg == "BBB2222"
    assert dt == "2026-06-29"


def test_limit_over_max_rejected(client):
    response = client.get("/api/v1/analytics/speed-violations?limit=2500")
    assert response.status_code == 422
