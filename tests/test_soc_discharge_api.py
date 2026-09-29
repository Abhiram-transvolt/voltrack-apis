"""
Deep test suite for voltrack_job_apis/soc_discharge_apis.py

Covers all four endpoints:
- GET /soc-discharge                 (cursor pagination)
- GET /soc-discharge/efficiency-trend
- GET /soc-discharge/fleet-efficiency
- GET /soc-discharge/vehicle-summary  (separate dt-only cursor)

Regression emphasis:
- Off-by-one cursor pagination fix on /soc-discharge and
  /soc-discharge/vehicle-summary (the previous test asserted the *old*,
  buggy cursor value -- it has been corrected here).
"""
import base64
from datetime import date, timedelta

import pytest


# ---------------------------------------------------------------------------
# /soc-discharge
# ---------------------------------------------------------------------------
class TestSocDischarge:
    def test_invalid_cursor(self, client):
        response = client.get("/api/v1/analytics/soc-discharge?cursor=INVALIDBASE64$$$")
        assert response.status_code == 400

    def test_invalid_vendor(self, client):
        response = client.get("/api/v1/analytics/soc-discharge?vendor=nope")
        assert response.status_code == 400

    def test_invalid_source_characters(self, client):
        response = client.get("/api/v1/analytics/soc-discharge?vendor=eka&spv=umt&source=bad;src")
        assert response.status_code == 400

    def test_only_start_date_rejected(self, client):
        response = client.get("/api/v1/analytics/soc-discharge?start_date=2026-06-01")
        assert response.status_code == 400
        assert "must be provided together" in response.json()["detail"]

    def test_future_date_rejected(self, client):
        future = (date.today() + timedelta(days=3)).isoformat()
        response = client.get(f"/api/v1/analytics/soc-discharge?start_date={future}&end_date={future}")
        assert response.status_code == 400

    def test_no_data(self, client, mock_athena):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/soc-discharge?registration_number=MH12AB1234")
        assert response.status_code == 200
        assert response.json()["data"] == []

    def test_vendor_spv_normalized(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/soc-discharge?vendor=INTANGLES&spv=vecv")
        query = mock_athena.call_args[0][0]
        assert "vendor = 'intangles'" in query
        assert "spv = 'VECV'" in query

    def test_default_source_from_vendor_spv(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/soc-discharge?vendor=intangles&spv=vecv")
        query = mock_athena.call_args[0][0]
        assert "source = 'translated'" in query

    def test_valid_data_and_type_casting(self, client, mock_athena):
        mock_athena.return_value = [
            {
                "registration_number": "MH12AB1234",
                "source": "raw_parsed",
                "dt": "2026-06-30",
                "start_time_ist": "2026-06-30 10:00:00",
                "energy_consumed_kwh_soh": "10.5",
                "efficiency_kwh_per_km_soh": "1.2",
                "energy_idle_kwh": "2.0",
                "energy_moving_kwh": "8.5",
            },
        ]
        response = client.get(
            "/api/v1/analytics/soc-discharge?registration_number=MH12AB1234&limit=1"
        )
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["energy_consumed_kwh_soh"] == 10.5
        assert item["efficiency_kwh_per_km_soh"] == 1.2
        assert item["dt"] == "2026-06-30"

    def test_pagination_cursor_uses_last_shown_row_not_lookahead_row(self, client, mock_athena):
        """Regression test for the off-by-one pagination bug: the cursor must
        be built from the last row actually shown to the client, not the
        (limit+1)-th lookahead row that gets sliced off."""
        mock_athena.return_value = [
            {
                "registration_number": "MH12AB1234", "source": "raw_parsed", "dt": "2026-06-30",
                "start_time_ist": "2026-06-30 10:00:00", "energy_consumed_kwh_soh": "10.5",
                "efficiency_kwh_per_km_soh": "1.2", "energy_idle_kwh": "2.0", "energy_moving_kwh": "8.5",
            },
            {
                "registration_number": "MH12AB1234", "source": "raw_parsed", "dt": "2026-06-29",
                "start_time_ist": "2026-06-29 10:00:00", "energy_consumed_kwh_soh": "11.0",
                "efficiency_kwh_per_km_soh": "1.3", "energy_idle_kwh": "1.5", "energy_moving_kwh": "9.5",
            },
        ]

        response = client.get("/api/v1/analytics/soc-discharge?registration_number=MH12AB1234&limit=1")
        assert response.status_code == 200
        data = response.json()
        assert len(data["data"]) == 1
        assert data["pagination"]["next_cursor"] is not None

        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        # Must reference the row actually shown (2026-06-30), not the
        # excluded lookahead row (2026-06-29) that the old buggy code used.
        assert decoded.startswith("2026-06-30")

    def test_limit_over_max_rejected(self, client):
        response = client.get("/api/v1/analytics/soc-discharge?limit=2500")
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# /soc-discharge/efficiency-trend
# ---------------------------------------------------------------------------
class TestEfficiencyTrend:
    def test_missing_registration_number_422(self, client):
        response = client.get("/api/v1/analytics/soc-discharge/efficiency-trend")
        assert response.status_code == 422

    def test_valid_data(self, client, mock_athena):
        mock_athena.return_value = [{
            "dt": "2026-06-30", "efficiency_kwh_per_km": "0.5",
            "soc_efficiency_pct_per_km": "1.1", "distance_km": "100.0", "source": "raw_parsed",
        }]
        response = client.get(
            "/api/v1/analytics/soc-discharge/efficiency-trend?registration_number=MH12AB1234"
        )
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["efficiency_kwh_per_km"] == 0.5
        assert item["distance_km"] == 100.0

    def test_registration_number_lowercase_normalized(self, client, mock_athena):
        """This endpoint now goes through validate_registration_number(),
        which uppercases and strictly validates -- same as every other
        endpoint."""
        mock_athena.return_value = []
        response = client.get(
            "/api/v1/analytics/soc-discharge/efficiency-trend?registration_number=mh12ab1234"
        )
        assert response.status_code == 200
        query = mock_athena.call_args[0][0]
        assert "registration_number = 'MH12AB1234'" in query

    def test_registration_number_invalid_chars_rejected(self, client):
        response = client.get(
            "/api/v1/analytics/soc-discharge/efficiency-trend?registration_number=mh12'ab1234"
        )
        assert response.status_code == 400

    def test_date_filters_applied(self, client, mock_athena):
        mock_athena.return_value = []
        client.get(
            "/api/v1/analytics/soc-discharge/efficiency-trend"
            "?registration_number=MH12AB1234&start_date=2026-06-01&end_date=2026-06-10"
        )
        query = mock_athena.call_args[0][0]
        assert "dt >= DATE '2026-06-01'" in query
        assert "dt <= DATE '2026-06-10'" in query


# ---------------------------------------------------------------------------
# /soc-discharge/fleet-efficiency
# ---------------------------------------------------------------------------
class TestFleetEfficiency:
    def test_no_data(self, client, mock_athena):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/soc-discharge/fleet-efficiency")
        assert response.status_code == 200
        assert response.json()["data"] == []

    def test_grouped_by_vendor(self, client, mock_athena):
        mock_athena.return_value = [
            {"vendor": "intangles", "avg_efficiency": "0.5", "avg_distance": "120.0", "avg_energy": "60.0"},
        ]
        response = client.get("/api/v1/analytics/soc-discharge/fleet-efficiency")
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["avg_efficiency"] == 0.5
        assert item["avg_distance"] == 120.0


# ---------------------------------------------------------------------------
# /soc-discharge/vehicle-summary
# ---------------------------------------------------------------------------
class TestVehicleSummary:
    def test_missing_registration_number_422(self, client):
        response = client.get("/api/v1/analytics/soc-discharge/vehicle-summary")
        assert response.status_code == 422

    def test_invalid_source_rejected(self, client):
        response = client.get(
            "/api/v1/analytics/soc-discharge/vehicle-summary?registration_number=MH12AB1234&source=bad;src"
        )
        assert response.status_code == 400

    def test_valid_data(self, client, mock_athena):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234", "dt": "2026-06-30",
            "total_discharge_pct": "20.0", "distance_km": "100.5",
            "energy_consumed_kwh": "50.5", "efficiency_kwh_per_km": "0.5",
            "soc_efficiency_pct_per_km": "0.2", "energy_consumed_kwh_soh": "50.0",
            "efficiency_kwh_per_km_soh": "0.5", "energy_idle_kwh": "5.0",
            "energy_moving_kwh": "45.0", "start_time_ist": "2026-06-30 10:00:00",
            "end_time_ist": "2026-06-30 11:00:00", "source": "raw_parsed",
            "vendor": "intangles", "spv": "ULTRATECH",
        }]
        response = client.get(
            "/api/v1/analytics/soc-discharge/vehicle-summary?registration_number=MH12AB1234"
        )
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["distance_km"] == 100.5
        assert item["efficiency_kwh_per_km_soh"] == 0.5
        assert item["energy_idle_kwh"] == 5.0

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_athena):
        """Regression test for this endpoint's separate dt-only cursor."""
        mock_athena.return_value = [
            {"registration_number": "MH12AB1234", "dt": "2026-06-30", "total_discharge_pct": "1",
             "distance_km": "1", "energy_consumed_kwh": "1", "efficiency_kwh_per_km": "1",
             "soc_efficiency_pct_per_km": "1", "energy_consumed_kwh_soh": "1",
             "efficiency_kwh_per_km_soh": "1", "energy_idle_kwh": "1", "energy_moving_kwh": "1",
             "start_time_ist": None, "end_time_ist": None, "source": "raw_parsed",
             "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "MH12AB1234", "dt": "2026-06-29", "total_discharge_pct": "1",
             "distance_km": "1", "energy_consumed_kwh": "1", "efficiency_kwh_per_km": "1",
             "soc_efficiency_pct_per_km": "1", "energy_consumed_kwh_soh": "1",
             "efficiency_kwh_per_km_soh": "1", "energy_idle_kwh": "1", "energy_moving_kwh": "1",
             "start_time_ist": None, "end_time_ist": None, "source": "raw_parsed",
             "vendor": "intangles", "spv": "ULTRATECH"},
        ]
        response = client.get(
            "/api/v1/analytics/soc-discharge/vehicle-summary?registration_number=MH12AB1234&limit=1"
        )
        data = response.json()
        assert len(data["data"]) == 1
        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        # Must reference the shown row's dt (2026-06-30), not the excluded one.
        assert decoded == "2026-06-30"
