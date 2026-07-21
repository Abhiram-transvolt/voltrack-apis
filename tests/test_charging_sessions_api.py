"""
Deep test suite for voltrack_job_apis/charging_sessions_apis.py (GET /charging-sessions)
"""
import base64

import pytest
from datetime import date, timedelta


def test_invalid_registration_number(client):
    response = client.get("/api/v1/analytics/charging-sessions?registration_number=bad!")
    assert response.status_code == 400
    assert "Invalid registration_number" in response.json()["detail"]


def test_invalid_vendor(client):
    response = client.get("/api/v1/analytics/charging-sessions?vendor=nope")
    assert response.status_code == 400


def test_invalid_spv(client):
    response = client.get("/api/v1/analytics/charging-sessions?spv=nope")
    assert response.status_code == 400


def test_invalid_cursor(client):
    response = client.get("/api/v1/analytics/charging-sessions?cursor=not-base64!!")
    assert response.status_code == 400
    assert "Invalid cursor" in response.json()["detail"]


def test_invalid_source_characters_rejected(client):
    response = client.get("/api/v1/analytics/charging-sessions?vendor=eka&spv=umt&source=bad;source")
    assert response.status_code == 400


def test_only_start_date_rejected(client):
    response = client.get("/api/v1/analytics/charging-sessions?start_date=2026-06-01")
    assert response.status_code == 400
    assert "must be provided together" in response.json()["detail"]


def test_future_date_rejected(client):
    future = (date.today() + timedelta(days=3)).isoformat()
    response = client.get(f"/api/v1/analytics/charging-sessions?start_date={future}&end_date={future}")
    assert response.status_code == 400


def test_start_after_end_rejected(client):
    response = client.get(
        "/api/v1/analytics/charging-sessions?start_date=2026-06-10&end_date=2026-06-01"
    )
    assert response.status_code == 400


def test_no_data(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/charging-sessions?registration_number=MH12AB1234")
    assert response.status_code == 200
    data = response.json()
    assert len(data.get("data", [])) == 0


def test_valid_data(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234",
        "start_time": "2026-06-30 10:00:00",
        "end_time": "2026-06-30 11:00:00",
        "duration_seconds": "3600",
        "start_soc": "20.5",
        "end_soc": "80.5",
        "soc_gain": "60.0",
        "max_soc": "82.0",
        "readings_count": "10",
        "merged_sessions_count": "1",
        "source": "raw_parsed",
        "dt": "2026-06-30",
        "vendor": "intangles",
        "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/charging-sessions?registration_number=MH12AB1234")
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["start_soc"] == 20.5
    assert item["end_soc"] == 80.5
    assert item["soc_gain"] == 60.0
    assert item["duration_seconds"] == 3600
    assert item["readings_count"] == 10


def test_string_zero_values_are_preserved(client, mock_athena):
    """Athena returns numeric fields as strings, and "0" is truthy in Python,
    so a real zero value round-trips correctly (unlike a genuinely empty
    string or None, which convert_row_types maps to None)."""
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "start_time": "2026-06-30 10:00:00",
        "end_time": "2026-06-30 11:00:00", "duration_seconds": "0", "start_soc": "0",
        "end_soc": "0", "soc_gain": "0", "max_soc": "0", "readings_count": "0",
        "merged_sessions_count": "0", "source": None, "dt": "2026-06-30",
        "vendor": None, "spv": None,
    }]
    response = client.get("/api/v1/analytics/charging-sessions?registration_number=MH12AB1234")
    item = response.json()["data"][0]
    assert item["duration_seconds"] == 0
    assert item["start_soc"] == 0.0


def test_empty_string_and_none_values_become_none(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "start_time": "2026-06-30 10:00:00",
        "end_time": "2026-06-30 11:00:00", "duration_seconds": "", "start_soc": None,
        "end_soc": None, "soc_gain": None, "max_soc": None, "readings_count": None,
        "merged_sessions_count": None, "source": None, "dt": "2026-06-30",
        "vendor": None, "spv": None,
    }]
    response = client.get("/api/v1/analytics/charging-sessions?registration_number=MH12AB1234")
    item = response.json()["data"][0]
    assert item["duration_seconds"] is None
    assert item["start_soc"] is None


def test_vendor_spv_normalized(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/charging-sessions?vendor=INTANGLES&spv=vecv")
    query = mock_athena.call_args[0][0]
    assert "vendor = 'intangles'" in query
    assert "spv = 'VECV'" in query


def test_default_source_from_vendor_spv(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/charging-sessions?vendor=intangles&spv=vecv")
    query = mock_athena.call_args[0][0]
    assert "source = 'translated'" in query


def test_explicit_source_overrides_default(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/charging-sessions?vendor=intangles&spv=vecv&source=raw_parsed")
    query = mock_athena.call_args[0][0]
    assert "source = 'raw_parsed'" in query


def test_limit_over_max_rejected(client):
    response = client.get("/api/v1/analytics/charging-sessions?limit=2500")
    assert response.status_code == 422


def test_pagination_cursor_uses_last_shown_row(client, mock_athena):
    mock_athena.return_value = [
        {"registration_number": "AAA1111", "start_time": "2026-06-30 10:00:00", "end_time": None,
         "duration_seconds": "1", "start_soc": "1", "end_soc": "2", "soc_gain": "1", "max_soc": "2",
         "readings_count": "1", "merged_sessions_count": "1", "source": "raw_parsed",
         "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "BBB2222", "start_time": "2026-06-29 10:00:00", "end_time": None,
         "duration_seconds": "1", "start_soc": "1", "end_soc": "2", "soc_gain": "1", "max_soc": "2",
         "readings_count": "1", "merged_sessions_count": "1", "source": "raw_parsed",
         "dt": "2026-06-29", "vendor": "intangles", "spv": "ULTRATECH"},
        {"registration_number": "CCC3333", "start_time": "2026-06-28 10:00:00", "end_time": None,
         "duration_seconds": "1", "start_soc": "1", "end_soc": "2", "soc_gain": "1", "max_soc": "2",
         "readings_count": "1", "merged_sessions_count": "1", "source": "raw_parsed",
         "dt": "2026-06-28", "vendor": "intangles", "spv": "ULTRATECH"},
    ]
    response = client.get("/api/v1/analytics/charging-sessions?limit=2")
    data = response.json()
    assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
    assert data["pagination"]["has_next"] is True

    decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
    start_time, reg = decoded.split("|")
    assert reg == "BBB2222"
    assert start_time == "2026-06-29 10:00:00"
