"""
Deep test suite for voltrack_job_apis/soc_jump_drop_apis.py

Covers all four endpoints:
- GET /soc-jump-drop                 (cursor pagination)
- GET /soc-jump-drop/vehicle-history  (cursor pagination)
- GET /soc-jump-drop/fleet-summary
- GET /soc-jump-drop/extreme-events

Regression emphasis: off-by-one cursor pagination fix on the two
paginated endpoints.
"""
import base64
from datetime import date, timedelta

import pytest


# ---------------------------------------------------------------------------
# /soc-jump-drop
# ---------------------------------------------------------------------------
class TestSocJumpDrop:
    def test_invalid_registration_number(self, client):
        response = client.get("/api/v1/analytics/soc-jump-drop?registration_number=bad!")
        assert response.status_code == 400

    def test_invalid_vendor(self, client):
        response = client.get("/api/v1/analytics/soc-jump-drop?vendor=nope")
        assert response.status_code == 400

    def test_invalid_cursor(self, client):
        response = client.get("/api/v1/analytics/soc-jump-drop?cursor=not-valid!!")
        assert response.status_code == 400

    def test_only_start_date_rejected(self, client):
        response = client.get("/api/v1/analytics/soc-jump-drop?start_date=2026-06-01")
        assert response.status_code == 400

    def test_future_date_rejected(self, client):
        future = (date.today() + timedelta(days=3)).isoformat()
        response = client.get(f"/api/v1/analytics/soc-jump-drop?start_date={future}&end_date={future}")
        assert response.status_code == 400

    def test_no_data(self, client, mock_athena):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/soc-jump-drop?registration_number=MH12AB1234")
        assert response.status_code == 200
        assert response.json()["data"] == []

    def test_valid_data(self, client, mock_athena):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234", "event_type": "DROP",
            "soc_before": "80.0", "soc_after": "64.5", "soc_change": "-15.5",
            "rate_per_minute": "1.2", "time_before": "2026-06-30 10:00:00",
            "time_after": "2026-06-30 10:05:00", "gps_time_before": "1234567890",
            "gps_time_after": "1234567900", "time_delta_seconds": "300",
            "charging_status": "0", "source": "raw_parsed", "dt": "2026-06-30",
            "vendor": "intangles", "spv": "ULTRATECH",
        }]
        response = client.get("/api/v1/analytics/soc-jump-drop?registration_number=MH12AB1234")
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["event_type"] == "DROP"
        assert item["soc_change"] == -15.5
        assert item["time_delta_seconds"] == 300

    def test_event_type_filter(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/soc-jump-drop?event_type=JUMP")
        query = mock_athena.call_args[0][0]
        assert "event_type = 'JUMP'" in query

    def test_default_source_from_vendor_spv(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/soc-jump-drop?vendor=eka&spv=nagpur")
        query = mock_athena.call_args[0][0]
        assert "source = 'raw_parsed'" in query

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_athena):
        mock_athena.return_value = [
            {"registration_number": "AAA1111", "event_type": "DROP", "soc_before": "80", "soc_after": "70",
             "soc_change": "-10", "rate_per_minute": "1", "time_before": "2026-06-30 09:55:00",
             "time_after": "2026-06-30 10:00:00", "gps_time_before": "1", "gps_time_after": "2",
             "time_delta_seconds": "300", "charging_status": "0", "source": "raw_parsed",
             "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "BBB2222", "event_type": "DROP", "soc_before": "80", "soc_after": "70",
             "soc_change": "-10", "rate_per_minute": "1", "time_before": "2026-06-29 09:55:00",
             "time_after": "2026-06-29 10:00:00", "gps_time_before": "1", "gps_time_after": "2",
             "time_delta_seconds": "300", "charging_status": "0", "source": "raw_parsed",
             "dt": "2026-06-29", "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "CCC3333", "event_type": "DROP", "soc_before": "80", "soc_after": "70",
             "soc_change": "-10", "rate_per_minute": "1", "time_before": "2026-06-28 09:55:00",
             "time_after": "2026-06-28 10:00:00", "gps_time_before": "1", "gps_time_after": "2",
             "time_delta_seconds": "300", "charging_status": "0", "source": "raw_parsed",
             "dt": "2026-06-28", "vendor": "intangles", "spv": "ULTRATECH"},
        ]
        response = client.get("/api/v1/analytics/soc-jump-drop?limit=2")
        data = response.json()
        assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        time_after, reg = decoded.split("|")
        assert reg == "BBB2222"
        assert time_after == "2026-06-29 10:00:00"

    def test_limit_over_max_rejected(self, client):
        response = client.get("/api/v1/analytics/soc-jump-drop?limit=2500")
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# /soc-jump-drop/vehicle-history
# ---------------------------------------------------------------------------
class TestVehicleHistory:
    def test_missing_registration_number_422(self, client):
        response = client.get("/api/v1/analytics/soc-jump-drop/vehicle-history")
        assert response.status_code == 422

    def test_invalid_registration_number(self, client):
        response = client.get("/api/v1/analytics/soc-jump-drop/vehicle-history?registration_number=bad!")
        assert response.status_code == 400

    def test_valid_data(self, client, mock_athena):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234", "event_type": "JUMP",
            "soc_before": "40.0", "soc_after": "55.0", "soc_change": "15.0",
            "rate_per_minute": "1.0", "time_before": "2026-06-30 10:00:00",
            "time_after": "2026-06-30 10:05:00", "time_delta_seconds": "300",
            "charging_status": "1", "dt": "2026-06-30", "vendor": "intangles",
            "spv": "ULTRATECH", "source": "raw_parsed",
        }]
        response = client.get(
            "/api/v1/analytics/soc-jump-drop/vehicle-history?registration_number=MH12AB1234"
        )
        assert response.status_code == 200
        assert response.json()["data"][0]["soc_change"] == 15.0

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_athena):
        mock_athena.return_value = [
            {"registration_number": "MH12AB1234", "event_type": "DROP", "soc_before": "1", "soc_after": "1",
             "soc_change": "1", "rate_per_minute": "1", "time_before": "2026-06-30 09:00:00",
             "time_after": "2026-06-30 10:00:00", "time_delta_seconds": "1", "charging_status": "0",
             "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH", "source": "raw_parsed"},
            {"registration_number": "MH12AB1234", "event_type": "DROP", "soc_before": "1", "soc_after": "1",
             "soc_change": "1", "rate_per_minute": "1", "time_before": "2026-06-29 09:00:00",
             "time_after": "2026-06-29 10:00:00", "time_delta_seconds": "1", "charging_status": "0",
             "dt": "2026-06-29", "vendor": "intangles", "spv": "ULTRATECH", "source": "raw_parsed"},
        ]
        response = client.get(
            "/api/v1/analytics/soc-jump-drop/vehicle-history?registration_number=MH12AB1234&limit=1"
        )
        data = response.json()
        assert len(data["data"]) == 1
        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        time_after, _ = decoded.split("|")
        assert time_after == "2026-06-30 10:00:00"


# ---------------------------------------------------------------------------
# /soc-jump-drop/fleet-summary
# ---------------------------------------------------------------------------
class TestFleetSummary:
    def test_no_data(self, client, mock_athena):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/soc-jump-drop/fleet-summary")
        assert response.status_code == 200
        assert response.json()["data"] == []

    def test_grouped_by_event_type(self, client, mock_athena):
        mock_athena.return_value = [
            {"event_type": "DROP", "events": "10", "avg_soc_change": "-12.5"},
            {"event_type": "JUMP", "events": "3", "avg_soc_change": "18.0"},
        ]
        response = client.get("/api/v1/analytics/soc-jump-drop/fleet-summary")
        assert response.status_code == 200
        data = response.json()["data"]
        assert data[0]["events"] == 10
        assert data[0]["avg_soc_change"] == -12.5


# ---------------------------------------------------------------------------
# /soc-jump-drop/extreme-events
# ---------------------------------------------------------------------------
class TestExtremeEvents:
    def test_default_threshold(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/soc-jump-drop/extreme-events")
        query = mock_athena.call_args[0][0]
        assert "ABS(soc_change) >= 20" in query

    def test_custom_threshold(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/soc-jump-drop/extreme-events?threshold=35")
        query = mock_athena.call_args[0][0]
        assert "ABS(soc_change) >= 35" in query

    def test_zero_threshold_rejected(self, client):
        # ABS(soc_change) >= 0 is always true -- this would silently return
        # every row instead of erroring, so it's rejected outright.
        response = client.get("/api/v1/analytics/soc-jump-drop/extreme-events?threshold=0")
        assert response.status_code == 422

    def test_negative_threshold_rejected(self, client):
        # Same failure mode as threshold=0: ABS(x) >= -5 is always true.
        response = client.get("/api/v1/analytics/soc-jump-drop/extreme-events?threshold=-5")
        assert response.status_code == 422

    def test_valid_data(self, client, mock_athena):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234", "event_type": "DROP",
            "soc_before": "80.0", "soc_after": "30.0", "soc_change": "-50.0",
            "rate_per_minute": "5.0", "time_after": "2026-06-30 10:00:00",
            "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH", "source": "raw_parsed",
        }]
        response = client.get("/api/v1/analytics/soc-jump-drop/extreme-events")
        assert response.status_code == 200
        assert response.json()["data"][0]["soc_change"] == -50.0
