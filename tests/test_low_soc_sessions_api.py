"""
Deep test suite for voltrack_job_apis/low_soc_sessions_apis.py

Regression emphasis:
- The `SOURCE_DEFAULTS` NameError crash: /fleet-summary, /count-per-spv, and
  /vehicles-per-spv used to raise a 500 whenever `source` was omitted. They
  now use build_default_source_filter(), which is also more precise (keyed
  by vendor+spv pair, not spv alone -- UMT belongs to both eka and intangles
  with different default sources).
- Off-by-one cursor pagination fix (both the dt/registration_number cursor on
  the main endpoint, and the spv/registration_number cursor on
  /vehicles-per-spv).
"""
import base64
from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest


def _empty_depot(mock_db_session):
    mock_result = MagicMock()
    mock_result.mappings().all.return_value = []
    mock_db_session.execute.return_value = mock_result


# ---------------------------------------------------------------------------
# /low-soc-sessions
# ---------------------------------------------------------------------------
class TestLowSocSessions:
    def test_invalid_registration_number(self, client):
        response = client.get("/api/v1/analytics/low-soc-sessions?registration_number=bad!")
        assert response.status_code == 400

    def test_invalid_vendor(self, client):
        response = client.get("/api/v1/analytics/low-soc-sessions?vendor=nope")
        assert response.status_code == 400

    def test_invalid_cursor_returns_400_not_500(self, client):
        response = client.get("/api/v1/analytics/low-soc-sessions?cursor=not-valid!!")
        assert response.status_code == 400
        assert "Invalid cursor" in response.json()["detail"]

    def test_no_data(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/low-soc-sessions?registration_number=MH12AB1234")
        assert response.status_code == 200
        assert response.json()["data"] == []

    def test_valid_data_with_depot(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234", "start_time": "2026-06-30 10:00:00",
            "end_time": "2026-06-30 11:00:00", "lowest_soc_time": "2026-06-30 10:30:00",
            "start_soc": "80.5", "min_soc": "15.5", "duration": "60.0",
            "readings_count": "5", "charging_status": "0", "source": "raw_parsed",
            "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH",
        }]
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = [{"registration_number": "MH12AB1234", "depot": "Depot X"}]
        mock_db_session.execute.return_value = mock_result

        response = client.get("/api/v1/analytics/low-soc-sessions?registration_number=MH12AB1234")
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["min_soc"] == 15.5
        assert item["depot"] == "Depot X"

    def test_empty_string_depot_becomes_none(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234", "start_time": "2026-06-30 10:00:00",
            "end_time": None, "lowest_soc_time": None, "start_soc": "80.5", "min_soc": "15.5",
            "duration": "60.0", "readings_count": "5", "charging_status": "0",
            "source": "raw_parsed", "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH",
        }]
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = [{"registration_number": "MH12AB1234", "depot": ""}]
        mock_db_session.execute.return_value = mock_result

        response = client.get("/api/v1/analytics/low-soc-sessions?registration_number=MH12AB1234")
        item = response.json()["data"][0]
        assert item["depot"] is None

    def test_vendor_spv_normalized_in_query(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/low-soc-sessions?vendor=INTANGLES&spv=vecv")
        query = mock_athena.call_args[0][0]
        assert "vendor = 'intangles'" in query
        assert "spv = 'VECV'" in query

    def test_default_source_from_vendor_spv(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/low-soc-sessions?vendor=intangles&spv=ultratech")
        query = mock_athena.call_args[0][0]
        assert "source = 'translated'" in query

    def test_partial_date_range_allowed(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/low-soc-sessions?start_date=2026-06-01")
        query = mock_athena.call_args[0][0]
        assert "dt >= DATE '2026-06-01'" in query
        assert "dt <=" not in query

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [
            {"registration_number": "AAA1111", "start_time": "2026-06-30 10:00:00", "end_time": None,
             "lowest_soc_time": None, "start_soc": "80", "min_soc": "15", "duration": "1",
             "readings_count": "1", "charging_status": "0", "source": "raw_parsed",
             "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "BBB2222", "start_time": "2026-06-29 10:00:00", "end_time": None,
             "lowest_soc_time": None, "start_soc": "80", "min_soc": "15", "duration": "1",
             "readings_count": "1", "charging_status": "0", "source": "raw_parsed",
             "dt": "2026-06-29", "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "CCC3333", "start_time": "2026-06-28 10:00:00", "end_time": None,
             "lowest_soc_time": None, "start_soc": "80", "min_soc": "15", "duration": "1",
             "readings_count": "1", "charging_status": "0", "source": "raw_parsed",
             "dt": "2026-06-28", "vendor": "intangles", "spv": "ULTRATECH"},
        ]
        _empty_depot(mock_db_session)

        response = client.get("/api/v1/analytics/low-soc-sessions?limit=2")
        data = response.json()
        assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        start_time, reg = decoded.split("|")
        assert reg == "BBB2222"
        assert start_time == "2026-06-29 10:00:00"


# ---------------------------------------------------------------------------
# /low-soc-sessions/fleet-summary
# ---------------------------------------------------------------------------
class TestFleetSummary:
    def test_no_source_param_does_not_crash(self, client, mock_athena, mock_db_session):
        """Regression: SOURCE_DEFAULTS was referenced but never defined,
        causing a guaranteed 500 whenever `source` was omitted."""
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/low-soc-sessions/fleet-summary")
        assert response.status_code == 200

    def test_default_source_filter_is_precise_per_vendor_spv(self, client, mock_athena, mock_db_session):
        """Regression: the old (crashing) implementation grouped by spv alone,
        which would have applied the same default source to both
        eka+umt and intangles+umt even though they need different sources."""
        mock_athena.return_value = []
        client.get("/api/v1/analytics/low-soc-sessions/fleet-summary")
        query = mock_athena.call_args[0][0]
        assert "(spv = 'UMT' AND vendor = 'eka' AND source = 'raw_parsed')" in query
        assert "(spv = 'UMT' AND vendor = 'intangles' AND source = 'translated')" in query

    def test_explicit_source_overrides_default(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/low-soc-sessions/fleet-summary?source=custom")
        query = mock_athena.call_args[0][0]
        assert "source = 'custom'" in query

    def test_only_start_date_rejected(self, client):
        response = client.get("/api/v1/analytics/low-soc-sessions/fleet-summary?start_date=2026-06-01")
        assert response.status_code == 400
        assert "must be provided together" in response.json()["detail"]

    def test_future_date_rejected(self, client):
        future = (date.today() + timedelta(days=3)).isoformat()
        response = client.get(
            f"/api/v1/analytics/low-soc-sessions/fleet-summary?start_date={future}&end_date={future}"
        )
        assert response.status_code == 400

    def test_top_n_boundaries(self, client):
        assert client.get("/api/v1/analytics/low-soc-sessions/fleet-summary?top_n=0").status_code == 422
        assert client.get("/api/v1/analytics/low-soc-sessions/fleet-summary?top_n=21").status_code == 422

    def test_grouped_response_with_depot(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [
            {"spv": "ULTRATECH", "vendor": "intangles", "total_sessions": "10",
             "vehicle_count": "2", "registration_number": "MH12AB1234", "worst_soc": "12.5",
             "vehicle_sessions": "5"},
        ]
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = [{"registration_number": "MH12AB1234", "depot": "  Depot Y  "}]
        mock_db_session.execute.return_value = mock_result

        response = client.get("/api/v1/analytics/low-soc-sessions/fleet-summary")
        assert response.status_code == 200
        data = response.json()["data"][0]
        assert data["spv"] == "ULTRATECH"
        assert data["total_low_soc_sessions"] == 10
        assert data["worst_vehicles"][0]["depot"] == "Depot Y"  # stripped


# ---------------------------------------------------------------------------
# /low-soc-sessions/vehicle-history
# ---------------------------------------------------------------------------
class TestVehicleHistory:
    def test_missing_registration_number_422(self, client):
        response = client.get("/api/v1/analytics/low-soc-sessions/vehicle-history")
        assert response.status_code == 422

    def test_invalid_registration_number(self, client):
        response = client.get("/api/v1/analytics/low-soc-sessions/vehicle-history?registration_number=bad!")
        assert response.status_code == 400

    def test_valid_data(self, client, mock_athena):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234", "start_time": "2026-06-30 10:00:00",
            "end_time": None, "start_soc": "80", "min_soc": "15", "duration": "60",
            "readings_count": "5", "vendor": "intangles", "spv": "ULTRATECH", "source": "raw_parsed",
        }]
        response = client.get(
            "/api/v1/analytics/low-soc-sessions/vehicle-history?registration_number=MH12AB1234"
        )
        assert response.status_code == 200
        assert response.json()["data"][0]["min_soc"] == 15

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_athena):
        mock_athena.return_value = [
            {"registration_number": "MH12AB1234", "start_time": "2026-06-30 10:00:00", "end_time": None,
             "start_soc": "1", "min_soc": "1", "duration": "1", "readings_count": "1",
             "vendor": "intangles", "spv": "ULTRATECH", "source": "raw_parsed"},
            {"registration_number": "MH12AB1234", "start_time": "2026-06-29 10:00:00", "end_time": None,
             "start_soc": "1", "min_soc": "1", "duration": "1", "readings_count": "1",
             "vendor": "intangles", "spv": "ULTRATECH", "source": "raw_parsed"},
            {"registration_number": "MH12AB1234", "start_time": "2026-06-28 10:00:00", "end_time": None,
             "start_soc": "1", "min_soc": "1", "duration": "1", "readings_count": "1",
             "vendor": "intangles", "spv": "ULTRATECH", "source": "raw_parsed"},
        ]
        response = client.get(
            "/api/v1/analytics/low-soc-sessions/vehicle-history?registration_number=MH12AB1234&limit=2"
        )
        data = response.json()
        assert len(data["data"]) == 2
        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        start_time, _ = decoded.split("|")
        assert start_time == "2026-06-29 10:00:00"


# ---------------------------------------------------------------------------
# /low-soc-sessions/count-per-spv
# ---------------------------------------------------------------------------
class TestCountPerSpv:
    def test_no_source_param_does_not_crash(self, client, mock_athena):
        """Regression: same SOURCE_DEFAULTS crash as fleet-summary."""
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/low-soc-sessions/count-per-spv")
        assert response.status_code == 200

    def test_grouped_summary(self, client, mock_athena):
        mock_athena.return_value = [{"spv": "ULTRATECH", "vehicle_count": "4"}]
        response = client.get("/api/v1/analytics/low-soc-sessions/count-per-spv")
        assert response.status_code == 200
        assert response.json()["spv_summary"]["ULTRATECH"] == 4

    def test_only_end_date_rejected(self, client):
        response = client.get("/api/v1/analytics/low-soc-sessions/count-per-spv?end_date=2026-06-01")
        assert response.status_code == 400


# ---------------------------------------------------------------------------
# /low-soc-sessions/vehicles-per-spv
# ---------------------------------------------------------------------------
class TestVehiclesPerSpv:
    def test_no_source_param_does_not_crash(self, client, mock_athena, mock_db_session):
        """Regression: same SOURCE_DEFAULTS crash as fleet-summary/count-per-spv."""
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/low-soc-sessions/vehicles-per-spv")
        assert response.status_code == 200

    def test_invalid_cursor_returns_400(self, client):
        response = client.get(
            "/api/v1/analytics/low-soc-sessions/vehicles-per-spv?cursor=not-valid-base64!!"
        )
        assert response.status_code == 400
        assert "Invalid cursor" in response.json()["detail"]

    def test_grouped_data_with_depot(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [
            {"spv": "ULTRATECH", "vendor": "intangles", "registration_number": "MH12AB1234", "session_count": "3"},
        ]
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = [{"registration_number": "MH12AB1234", "depot": "Depot Z"}]
        mock_db_session.execute.return_value = mock_result

        response = client.get("/api/v1/analytics/low-soc-sessions/vehicles-per-spv")
        assert response.status_code == 200
        data = response.json()
        assert data["spv_totals"]["ULTRATECH"] == 3
        assert data["data"]["ULTRATECH"][0]["depot"] == "Depot Z"

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_athena, mock_db_session):
        """Regression test for the spv/registration_number cursor off-by-one bug."""
        mock_athena.return_value = [
            {"spv": "ULTRATECH", "vendor": "intangles", "registration_number": "AAA1111", "session_count": "5"},
            {"spv": "ULTRATECH", "vendor": "intangles", "registration_number": "BBB2222", "session_count": "3"},
            {"spv": "ULTRATECH", "vendor": "intangles", "registration_number": "CCC3333", "session_count": "1"},
        ]
        _empty_depot(mock_db_session)

        response = client.get("/api/v1/analytics/low-soc-sessions/vehicles-per-spv?limit=2")
        data = response.json()
        assert data["pagination"]["has_next"] is True
        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        spv, reg = decoded.split("|")
        assert reg == "BBB2222"  # not CCC3333 (would have been dropped)
        assert spv == "ULTRATECH"

    def test_limit_over_max_rejected(self, client):
        response = client.get("/api/v1/analytics/low-soc-sessions/vehicles-per-spv?limit=6000")
        assert response.status_code == 422
