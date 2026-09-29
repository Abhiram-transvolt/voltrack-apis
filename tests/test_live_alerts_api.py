"""
Deep test suite for voltrack_job_apis/live_alerts_apis.py (GET /livealerts)
"""
from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest


def test_invalid_vendor(client):
    response = client.get("/api/v1/analytics/livealerts?vendor=nope")
    assert response.status_code == 400


def test_invalid_spv(client):
    response = client.get("/api/v1/analytics/livealerts?spv=nope")
    assert response.status_code == 400


def test_invalid_start_date_format(client):
    response = client.get("/api/v1/analytics/livealerts?start_date=not-a-date")
    assert response.status_code == 400
    assert "start_date must be in YYYY-MM-DD format" in response.json()["detail"]


def test_invalid_end_date_format(client):
    response = client.get("/api/v1/analytics/livealerts?end_date=06-30-2026")
    assert response.status_code == 400
    assert "end_date must be in YYYY-MM-DD format" in response.json()["detail"]


def test_no_data(client, mock_db_session):
    mock_db_session.execute.return_value = []
    response = client.get("/api/v1/analytics/livealerts?registration_number=MH12AB1234")
    assert response.status_code == 200
    assert response.json()["data"] == []


def test_valid_data(client, mock_db_session):
    mock_db_session.execute.return_value = [
        ("intangles", "ULTRATECH", "MH12AB1234", "Overspeed", 123456789, 123456790, "{}")
    ]
    response = client.get("/api/v1/analytics/livealerts?registration_number=MH12AB1234")
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["registration_number"] == "MH12AB1234"
    assert item["vendor"] == "intangles"
    assert item["rule"] == "Overspeed"


def test_registration_number_invalid_chars_rejected(client, mock_db_session):
    """registration_number now goes through validate_registration_number(),
    which rejects non-alphanumeric input outright instead of silently
    stripping it via sanitize()."""
    response = client.get("/api/v1/analytics/livealerts?registration_number=MH12'AB1234")
    assert response.status_code == 400


def test_vendor_and_spv_normalized(client, mock_db_session):
    captured = {}

    def fake_execute(query, params):
        captured["params"] = params
        return []

    mock_db_session.execute.side_effect = fake_execute
    client.get("/api/v1/analytics/livealerts?vendor=INTANGLES&spv=ultratech")
    assert captured["params"]["vendor"] == "intangles"
    assert captured["params"]["spv"] == "ULTRATECH"


def test_rule_filter_applied(client, mock_db_session):
    captured = {}

    def fake_execute(query, params):
        captured["query"] = query
        captured["params"] = params
        return []

    mock_db_session.execute.side_effect = fake_execute
    client.get("/api/v1/analytics/livealerts?rule=Overspeed")
    assert captured["params"]["rule"] == "Overspeed"
    assert "rule = :rule" in str(captured["query"])


def test_date_range_converted_to_epoch_ms(client, mock_db_session):
    captured = {}

    def fake_execute(query, params):
        captured["params"] = params
        return []

    mock_db_session.execute.side_effect = fake_execute
    client.get("/api/v1/analytics/livealerts?start_date=2026-06-01&end_date=2026-06-02")
    assert "start_date" in captured["params"]
    assert "end_date" in captured["params"]
    assert isinstance(captured["params"]["start_date"], int)
    assert isinstance(captured["params"]["end_date"], int)
    # end_date's epoch must represent end-of-day (23:59:59), so it must be
    # greater than start_date's epoch (start-of-day) by nearly a full day.
    assert captured["params"]["end_date"] > captured["params"]["start_date"]


def test_limit_over_max_rejected(client):
    response = client.get("/api/v1/analytics/livealerts?limit=5000")
    assert response.status_code == 422

def test_default_limit_applied(client, mock_db_session):
    captured = {}

    def fake_execute(query, params):
        captured["params"] = params
        return []

    mock_db_session.execute.side_effect = fake_execute
    client.get("/api/v1/analytics/livealerts")
    assert captured["params"]["limit"] == 100


def test_end_date_before_start_date_returns_400(client):
    """Regression test: this endpoint had no ordering check at all — an
    inverted range silently returned 200 with an empty/wrong result set."""
    response = client.get(
        "/api/v1/analytics/livealerts?start_date=2026-08-15&end_date=2026-08-01"
    )
    assert response.status_code == 400
    assert "end_date" in response.json()["detail"]


def test_end_date_after_start_date_is_allowed(client, mock_db_session):
    mock_db_session.execute.return_value = []
    response = client.get(
        "/api/v1/analytics/livealerts?start_date=2026-08-01&end_date=2026-08-15"
    )
    assert response.status_code == 200
