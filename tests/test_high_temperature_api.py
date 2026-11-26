"""
Deep test suite for voltrack_job_apis/high_temperature_apis.py

Covers all six endpoints:
- GET /high-temperature               (cursor pagination + depot join)
- GET /high-temperature/trend
- GET /high-temperature/severe-events  (cursor pagination + depot join)
- GET /high-temperature/count-per-spv
- GET /high-temperature/vehicles-per-spv (separate spv/reg cursor + depot join)
- GET /high-temperature/min-max        (cursor pagination + depot join)

Regression emphasis:
- /high-temperature's own validate_query_parameters call now includes
  source/status (previously silently excluded).
- /trend, /severe-events, /count-per-spv, /vehicles-per-spv now validate
  vendor/spv/source instead of interpolating raw query params.
- Off-by-one cursor pagination fix across all paginated endpoints here.
- All 6 endpoints now correctly propagate 400s instead of swallowing them
  into a 500 (this file's endpoints previously lacked the HTTPException guard
  except for /trend).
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
# /high-temperature
# ---------------------------------------------------------------------------
class TestHighTemperature:
    def test_no_data(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/high-temperature?registration_number=MH12AB1234")
        assert response.status_code == 200
        assert response.json()["data"] == []

    def test_invalid_registration_number_returns_400(self, client):
        response = client.get("/api/v1/analytics/high-temperature?registration_number=bad!")
        assert response.status_code == 400

    def test_invalid_vendor_returns_400(self, client):
        response = client.get("/api/v1/analytics/high-temperature?vendor=nope")
        assert response.status_code == 400

    def test_invalid_cursor_returns_400_not_500(self, client):
        """Regression: this endpoint's whole body used to run inside a bare
        `except Exception`, converting this legitimate 400 into a 500."""
        response = client.get("/api/v1/analytics/high-temperature?cursor=not-valid!!")
        assert response.status_code == 400
        assert "Invalid cursor" in response.json()["detail"]

    def test_status_param_now_accepted(self, client, mock_athena, mock_db_session):
        """Regression: 'status' used to be silently excluded from the
        allow-list check for this endpoint (and missing from the registry)."""
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/high-temperature?status=CRITICAL")
        assert response.status_code == 200
        query = mock_athena.call_args[0][0]
        assert "status = 'CRITICAL'" in query

    def test_valid_data_with_depot_join(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234",
            "max_temperature": "65.5",
            "min_temperature": "20.0",
            "max_temp_pack_a": "60.0",
            "max_temp_time": "2026-06-30 10:00:00",
            "source": "raw_parsed",
            "dt": "2026-06-30",
        }]
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = [
            {"registration_number": "MH12AB1234", "depot": "Mumbai Depot"}
        ]
        mock_db_session.execute.return_value = mock_result

        response = client.get("/api/v1/analytics/high-temperature?registration_number=MH12AB1234")
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["max_temperature"] == 65.5
        assert item["depot"] == "Mumbai Depot"

    def test_schema_columns_are_returned_with_numeric_durations_converted(
        self, client, mock_athena, mock_db_session
    ):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234",
            "max_temperature": "65.5",
            "min_temperature": "20.0",
            "max_temp_pack_a": "60.0",
            "max_temp_pack_b": "61.0",
            "max_temp_pack_c": "62.0",
            "min_temp_pack_a": "18.0",
            "min_temp_pack_b": "19.0",
            "min_temp_pack_c": "20.0",
            "max_temp_time": "2026-06-30 10:00:00",
            "max_temp_time_pack_a": "2026-06-30 10:00:00",
            "max_temp_time_pack_b": "2026-06-30 10:01:00",
            "max_temp_time_pack_c": "2026-06-30 10:02:00",
            "status": "CRITICAL",
            "high_temp_readings_count": "3",
            "high_temp_duration": "12.5",
            "source": "raw_parsed",
            "battery_id": "BAT123",
            "high_temp_longest_session_min": "8.5",
            "high_temp_longest_session_start": "2026-06-30 10:00:00",
            "high_temp_longest_session_end": "2026-06-30 10:08:30",
            "high_temp_longest_session_status": "CRITICAL",
            "dt": "2026-06-30",
            "vendor": "intangles",
            "spv": "ULTRATECH",
        }]
        _empty_depot(mock_db_session)

        response = client.get("/api/v1/analytics/high-temperature?registration_number=MH12AB1234")

        assert response.status_code == 200
        item = response.json()["data"][0]
        expected_columns = {
            "registration_number", "max_temperature", "min_temperature",
            "max_temp_pack_a", "max_temp_pack_b", "max_temp_pack_c",
            "min_temp_pack_a", "min_temp_pack_b", "min_temp_pack_c",
            "max_temp_time", "max_temp_time_pack_a", "max_temp_time_pack_b",
            "max_temp_time_pack_c", "status", "high_temp_readings_count",
            "high_temp_duration", "source", "battery_id",
            "high_temp_longest_session_min", "high_temp_longest_session_start",
            "high_temp_longest_session_end", "high_temp_longest_session_status",
            "dt", "vendor", "spv",
        }
        assert expected_columns.issubset(item)
        assert item["high_temp_duration"] == 12.5
        assert item["high_temp_longest_session_min"] == 8.5
        assert type(item["high_temp_readings_count"]) is int

    def test_bad_numeric_values_do_not_fail_the_page(
        self, client, mock_athena, mock_db_session
    ):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234",
            "max_temperature": "NaN",
            "high_temp_readings_count": "3.0",
            "high_temp_duration": "",
        }]
        _empty_depot(mock_db_session)

        response = client.get(
            "/api/v1/analytics/high-temperature?registration_number=MH12AB1234"
        )

        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["max_temperature"] is None
        assert item["high_temp_readings_count"] == 3
        assert item["high_temp_duration"] is None

    def test_default_source_from_vendor_spv(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/high-temperature?vendor=eka&spv=nagpur")
        query = mock_athena.call_args[0][0]
        assert "source = 'raw_parsed'" in query

    def test_partial_date_range_is_allowed(self, client, mock_athena, mock_db_session):
        """Unlike battery-voltage/charging-sessions, this endpoint's
        build_filters allows a one-sided date range (no strict
        both-required-together enforcement)."""
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/high-temperature?start_date=2026-06-01")
        assert response.status_code == 200
        query = mock_athena.call_args[0][0]
        assert "dt >= DATE '2026-06-01'" in query
        assert "dt <=" not in query

    def test_limit_over_max_rejected(self, client):
        response = client.get("/api/v1/analytics/high-temperature?limit=5000")
        assert response.status_code == 422

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [
            {"registration_number": "AAA1111", "max_temperature": "60", "min_temperature": "20",
             "max_temp_time": "2026-06-30 10:00:00", "source": "raw_parsed", "dt": "2026-06-30"},
            {"registration_number": "BBB2222", "max_temperature": "55", "min_temperature": "20",
             "max_temp_time": "2026-06-29 10:00:00", "source": "raw_parsed", "dt": "2026-06-29"},
            {"registration_number": "CCC3333", "max_temperature": "50", "min_temperature": "20",
             "max_temp_time": "2026-06-28 10:00:00", "source": "raw_parsed", "dt": "2026-06-28"},
        ]
        _empty_depot(mock_db_session)

        response = client.get("/api/v1/analytics/high-temperature?limit=2")
        data = response.json()
        assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
        assert data["pagination"]["has_next"] is True

        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        max_temp_time, reg = decoded.split("|")
        assert reg == "BBB2222"
        assert max_temp_time == "2026-06-29 10:00:00"


# ---------------------------------------------------------------------------
# /high-temperature/trend
# ---------------------------------------------------------------------------
class TestHighTemperatureTrend:
    def test_missing_registration_number_422(self, client):
        response = client.get("/api/v1/analytics/high-temperature/trend")
        assert response.status_code == 422

    def test_invalid_registration_number(self, client):
        response = client.get("/api/v1/analytics/high-temperature/trend?registration_number=bad!")
        assert response.status_code == 400

    def test_invalid_vendor_now_rejected(self, client):
        """Regression: /trend used to accept raw, unvalidated vendor/spv."""
        response = client.get(
            "/api/v1/analytics/high-temperature/trend?registration_number=MH12AB1234&vendor=nope"
        )
        assert response.status_code == 400

    def test_invalid_spv_now_rejected(self, client):
        response = client.get(
            "/api/v1/analytics/high-temperature/trend?registration_number=MH12AB1234&spv=nope"
        )
        assert response.status_code == 400

    def test_invalid_source_now_rejected(self, client):
        response = client.get(
            "/api/v1/analytics/high-temperature/trend?registration_number=MH12AB1234&source=bad;src"
        )
        assert response.status_code == 400

    def test_valid_data(self, client, mock_athena):
        mock_athena.return_value = [{"dt": "2026-06-30", "max_temperature": "70.0", "source": "raw_parsed"}]
        response = client.get(
            "/api/v1/analytics/high-temperature/trend?registration_number=MH12AB1234"
        )
        assert response.status_code == 200
        assert response.json()["data"][0]["max_temperature"] == 70.0

    def test_vendor_normalized_in_query(self, client, mock_athena):
        mock_athena.return_value = []
        client.get(
            "/api/v1/analytics/high-temperature/trend?registration_number=MH12AB1234&vendor=INTANGLES"
        )
        query = mock_athena.call_args[0][0]
        assert "vendor = 'intangles'" in query


# ---------------------------------------------------------------------------
# /high-temperature/severe-events
# ---------------------------------------------------------------------------
class TestSevereEvents:
    def test_invalid_spv_now_rejected(self, client):
        response = client.get("/api/v1/analytics/high-temperature/severe-events?spv=nope")
        assert response.status_code == 400

    def test_invalid_source_now_rejected(self, client):
        response = client.get("/api/v1/analytics/high-temperature/severe-events?source=bad;src")
        assert response.status_code == 400

    def test_invalid_cursor_returns_400_not_500(self, client):
        response = client.get("/api/v1/analytics/high-temperature/severe-events?cursor=not-valid!!")
        assert response.status_code == 400

    def test_valid_data_with_depot(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [
            {"registration_number": "MH12AB1234", "dt": "2026-06-30", "max_temperature": "45.0", "source": "raw_parsed"}
        ]
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = [{"registration_number": "MH12AB1234", "depot": "Depot A"}]
        mock_db_session.execute.return_value = mock_result

        response = client.get("/api/v1/analytics/high-temperature/severe-events")
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["max_temperature"] == 45.0
        assert item["depot"] == "Depot A"

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [
            {"registration_number": "AAA1111", "dt": "2026-06-30", "max_temperature": "80", "source": "raw_parsed"},
            {"registration_number": "BBB2222", "dt": "2026-06-30", "max_temperature": "70", "source": "raw_parsed"},
            {"registration_number": "CCC3333", "dt": "2026-06-30", "max_temperature": "60", "source": "raw_parsed"},
        ]
        _empty_depot(mock_db_session)

        response = client.get("/api/v1/analytics/high-temperature/severe-events?limit=2")
        data = response.json()
        assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        temp, reg = decoded.split("|")
        assert reg == "BBB2222"
        assert temp == "70.0"


# ---------------------------------------------------------------------------
# /high-temperature/count-per-spv
# ---------------------------------------------------------------------------
class TestCountPerSpv:
    def test_invalid_source_now_rejected(self, client):
        response = client.get("/api/v1/analytics/high-temperature/count-per-spv?source=bad;src")
        assert response.status_code == 400

    def test_no_data(self, client, mock_athena):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/high-temperature/count-per-spv")
        assert response.status_code == 200
        assert response.json()["spv_summary"] == {}

    def test_grouped_summary(self, client, mock_athena):
        mock_athena.return_value = [
            {"spv": "ULTRATECH", "total_high_temp_events": "12"},
            {"spv": "VECV", "total_high_temp_events": "3"},
        ]
        response = client.get("/api/v1/analytics/high-temperature/count-per-spv")
        assert response.status_code == 200
        summary = response.json()["spv_summary"]
        assert summary["ULTRATECH"] == 12
        assert summary["VECV"] == 3

    def test_spv_vendor_filter_applied(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/high-temperature/count-per-spv")
        query = mock_athena.call_args[0][0]
        assert "spv = 'ULTRATECH' AND vendor = 'intangles'" in query


# ---------------------------------------------------------------------------
# /high-temperature/vehicles-per-spv
# ---------------------------------------------------------------------------
class TestVehiclesPerSpv:
    def test_invalid_cursor_returns_400(self, client):
        response = client.get("/api/v1/analytics/high-temperature/vehicles-per-spv?cursor=not-valid-base64!!")
        assert response.status_code == 400
        assert "Invalid cursor" in response.json()["detail"]

    def test_no_data(self, client, mock_athena):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/high-temperature/vehicles-per-spv")
        assert response.status_code == 200
        assert response.json()["data"] == {}

    def test_valid_grouped_data(self, client, mock_athena):
        mock_athena.return_value = [
            {"spv": "ULTRATECH", "registration_number": "MH12AB1234", "high_temp_event_count": "5"},
        ]
        response = client.get("/api/v1/analytics/high-temperature/vehicles-per-spv")
        assert response.status_code == 200
        data = response.json()
        assert data["spv_totals"]["ULTRATECH"] == 5
        assert data["data"]["ULTRATECH"][0]["registration_number"] == "MH12AB1234"

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_athena):
        """Regression test for the spv/reg cursor off-by-one bug."""
        mock_athena.return_value = [
            {"spv": "ULTRATECH", "registration_number": "AAA1111", "high_temp_event_count": "5"},
            {"spv": "ULTRATECH", "registration_number": "BBB2222", "high_temp_event_count": "3"},
            {"spv": "ULTRATECH", "registration_number": "CCC3333", "high_temp_event_count": "1"},
        ]
        response = client.get("/api/v1/analytics/high-temperature/vehicles-per-spv?limit=2")
        data = response.json()
        assert data["pagination"]["has_next"] is True
        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        spv, reg = decoded.split("|")
        # Must be BBB2222 (last row shown), not CCC3333
        assert reg == "BBB2222"
        assert spv == "ULTRATECH"


# ---------------------------------------------------------------------------
# /high-temperature/min-max
# ---------------------------------------------------------------------------
class TestMinMax:
    def test_invalid_vendor_returns_400(self, client):
        response = client.get("/api/v1/analytics/high-temperature/min-max?vendor=nope")
        assert response.status_code == 400

    def test_invalid_cursor_returns_400_not_500(self, client):
        response = client.get("/api/v1/analytics/high-temperature/min-max?cursor=not-valid!!")
        assert response.status_code == 400

    def test_empty_string_non_numeric_field_becomes_none(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234", "max_temperature": "15.0", "min_temperature": "10.0",
            "max_temp_time": "2026-06-30 10:00:00", "source": "", "dt": "2026-06-30",
            "vendor": "intangles", "spv": "ULTRATECH",
        }]
        _empty_depot(mock_db_session)
        response = client.get("/api/v1/analytics/high-temperature/min-max")
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["source"] is None
        assert item["min_temperature"] == 10.0

    def test_no_depot_found_is_none(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234", "max_temperature": "10.0", "min_temperature": "5.0",
            "max_temp_time": "2026-06-30 10:00:00", "source": "raw_parsed", "dt": "2026-06-30",
            "vendor": "intangles", "spv": "ULTRATECH",
        }]
        _empty_depot(mock_db_session)
        response = client.get("/api/v1/analytics/high-temperature/min-max")
        item = response.json()["data"][0]
        assert item["depot"] is None

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_athena, mock_db_session):
        mock_athena.return_value = [
            {"registration_number": "AAA1111", "max_temperature": "10", "min_temperature": "1",
             "max_temp_time": "2026-06-30 10:00:00", "source": "raw_parsed", "dt": "2026-06-30",
             "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "BBB2222", "max_temperature": "10", "min_temperature": "1",
             "max_temp_time": "2026-06-29 10:00:00", "source": "raw_parsed", "dt": "2026-06-29",
             "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "CCC3333", "max_temperature": "10", "min_temperature": "1",
             "max_temp_time": "2026-06-28 10:00:00", "source": "raw_parsed", "dt": "2026-06-28",
             "vendor": "intangles", "spv": "ULTRATECH"},
        ]
        _empty_depot(mock_db_session)

        response = client.get("/api/v1/analytics/high-temperature/min-max?limit=2")
        data = response.json()
        assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        _, reg = decoded.split("|")
        assert reg == "BBB2222"
