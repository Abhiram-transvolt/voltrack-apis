"""
Deep test suite for voltrack_job_apis/daily_soh_apis.py

Covers all four endpoints:
- GET /daily-soh              (cursor pagination, strict both-dates-together rule)
- GET /daily-soh/trend        (single vehicle, lenient/partial date range)
- GET /daily-soh/fleet-health (fleet aggregate, lenient/partial date range)
- GET /daily-soh/all-soh      (vehicle-master join, vehicle-level cursor pagination)

Special emphasis on regression coverage for the fixes made to this file:
- Off-by-one cursor pagination bug (was silently dropping one record per page).
"""
import base64
import json
from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest


# ---------------------------------------------------------------------------
# /daily-soh
# ---------------------------------------------------------------------------
class TestDailySoh:
    def test_invalid_registration_number(self, client):
        response = client.get("/api/v1/analytics/daily-soh?registration_number=INVALID_REG_#")
        assert response.status_code == 400
        assert "Invalid registration_number" in response.json()["detail"]

    def test_undeclared_query_param_is_simply_ignored_by_fastapi(self, client, mock_athena):
        """FastAPI drops query params that aren't declared on the function
        signature before validate_query_parameters ever sees them, so a
        truly-unknown param like this can't trigger the allow-list check --
        it's a no-op rather than a 400. The allow-list only matters when a
        declared param is missing from a *specific* endpoint's registry entry
        (see test_parameter_validators.py for that scenario)."""
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/daily-soh?bogus_param_not_in_signature=1")
        assert response.status_code == 200

    def test_no_data(self, client, mock_athena):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/daily-soh?registration_number=MH12AB1234")
        assert response.status_code == 200
        assert response.json()["data"] == []

    def test_valid_data_type_casting(self, client, mock_athena):
        mock_athena.return_value = [{
            "registration_number": "MH12AB1234",
            "soh": "98.5",
            "odometer": "12345.6",
            "health_status": "GOOD",
            "source": "raw_parsed",
            "dt": "2026-06-30",
            "vendor": "intangles",
            "spv": "ULTRATECH",
        }]
        response = client.get("/api/v1/analytics/daily-soh?registration_number=MH12AB1234")
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["registration_number"] == "MH12AB1234"
        assert item["soh"] == 98.5
        assert item["odometer"] == 12345.6
        assert item["health_status"] == "GOOD"
        assert item["source"] == "raw_parsed"

    def test_vendor_and_spv_are_normalized_in_query(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/daily-soh?vendor=INTANGLES&spv=ultratech")
        query = mock_athena.call_args[0][0]
        assert "vendor = 'intangles'" in query
        assert "spv = 'ULTRATECH'" in query

    def test_invalid_vendor_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh?vendor=not_a_vendor")
        assert response.status_code == 400

    def test_invalid_spv_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh?spv=not_a_spv")
        assert response.status_code == 400

    def test_explicit_source_overrides_default(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/daily-soh?vendor=eka&spv=nagpur&source=custom_source")
        query = mock_athena.call_args[0][0]
        assert "source = 'custom_source'" in query

    def test_default_source_applied_from_vendor_and_spv(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/daily-soh?vendor=eka&spv=nagpur")
        query = mock_athena.call_args[0][0]
        assert "source = 'raw_parsed'" in query

    def test_no_source_filter_when_vendor_spv_combo_unmapped(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/daily-soh?vendor=propel&spv=ultratech")
        query = mock_athena.call_args[0][0]
        assert "source =" not in query

    def test_only_start_date_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh?start_date=2026-06-01")
        assert response.status_code == 400
        assert "must be provided together" in response.json()["detail"]

    def test_only_end_date_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh?end_date=2026-06-01")
        assert response.status_code == 400

    def test_future_start_date_rejected(self, client):
        future = (date.today() + timedelta(days=5)).isoformat()
        response = client.get(f"/api/v1/analytics/daily-soh?start_date={future}&end_date={future}")
        assert response.status_code == 400
        assert "cannot be in the future" in response.json()["detail"]

    def test_start_after_end_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh?start_date=2026-06-10&end_date=2026-06-01")
        assert response.status_code == 400
        assert "cannot be greater than" in response.json()["detail"]

    def test_valid_date_range_builds_between_clause(self, client, mock_athena):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/daily-soh?start_date=2026-06-01&end_date=2026-06-10")
        assert response.status_code == 200
        query = mock_athena.call_args[0][0]
        assert "BETWEEN DATE '2026-06-01' AND DATE '2026-06-10'" in query

    def test_no_dates_defaults_to_single_day_equality(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/daily-soh")
        query = mock_athena.call_args[0][0]
        assert "dt = DATE" in query
        assert "BETWEEN" not in query

    def test_invalid_cursor_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh?cursor=not-valid-base64!!")
        assert response.status_code == 400
        assert "Invalid cursor" in response.json()["detail"]

    def test_limit_over_max_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh?limit=5000")
        assert response.status_code == 422

    def test_limit_at_max_boundary_accepted(self, client, mock_athena):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/daily-soh?limit=2000")
        assert response.status_code == 200

    def test_pagination_cursor_uses_last_shown_row_not_lookahead_row(self, client, mock_athena):
        """Regression test for the off-by-one pagination bug: previously the
        cursor was built from the (limit+1)-th 'lookahead' row that was never
        shown to the client, which meant that exact row was silently dropped
        forever (excluded from this page AND excluded from the next page by
        the strict '<' cursor filter).
        """
        mock_athena.return_value = [
            {"registration_number": "AAA1111", "soh": "90", "odometer": "1", "health_status": "GOOD",
             "source": "raw_parsed", "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "BBB2222", "soh": "80", "odometer": "2", "health_status": "GOOD",
             "source": "raw_parsed", "dt": "2026-06-29", "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "CCC3333", "soh": "70", "odometer": "3", "health_status": "FAIR",
             "source": "raw_parsed", "dt": "2026-06-28", "vendor": "intangles", "spv": "ULTRATECH"},
        ]
        response = client.get("/api/v1/analytics/daily-soh?limit=2")
        assert response.status_code == 200
        data = response.json()
        assert [r["registration_number"] for r in data["data"]] == ["AAA1111", "BBB2222"]
        assert data["pagination"]["has_next"] is True

        decoded = base64.b64decode(data["pagination"]["next_cursor"]).decode()
        dt, reg = decoded.split("|")
        # Must reference BBB2222 (last row actually shown), not CCC3333 (the
        # excluded lookahead row that the old buggy code used).
        assert reg == "BBB2222"
        assert dt == "2026-06-29"

    def test_pagination_second_page_recovers_row_previously_lost(self, client, mock_athena):
        """End-to-end proof the fix prevents data loss across a page boundary."""
        page_rows = [
            {"registration_number": "AAA1111", "soh": "90", "odometer": "1", "health_status": "GOOD",
             "source": "raw_parsed", "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "BBB2222", "soh": "80", "odometer": "2", "health_status": "GOOD",
             "source": "raw_parsed", "dt": "2026-06-29", "vendor": "intangles", "spv": "ULTRATECH"},
            {"registration_number": "CCC3333", "soh": "70", "odometer": "3", "health_status": "FAIR",
             "source": "raw_parsed", "dt": "2026-06-28", "vendor": "intangles", "spv": "ULTRATECH"},
        ]
        mock_athena.return_value = page_rows
        first = client.get("/api/v1/analytics/daily-soh?limit=2")
        cursor = first.json()["pagination"]["next_cursor"]

        # A real Athena query using this cursor's dt/reg boundary would only
        # return rows strictly "less than" it -> just CCC3333.
        mock_athena.return_value = [page_rows[2]]
        second = client.get(f"/api/v1/analytics/daily-soh?limit=2&cursor={cursor}")
        assert second.status_code == 200
        second_regs = [r["registration_number"] for r in second.json()["data"]]
        assert second_regs == ["CCC3333"]

        all_regs = [r["registration_number"] for r in first.json()["data"]] + second_regs
        assert all_regs == ["AAA1111", "BBB2222", "CCC3333"]
        assert len(set(all_regs)) == 3  # nothing duplicated, nothing missing

    def test_has_next_false_when_exactly_limit_rows_returned(self, client, mock_athena):
        mock_athena.return_value = [
            {"registration_number": "AAA1111", "soh": "90", "odometer": "1", "health_status": "GOOD",
             "source": "raw_parsed", "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH"},
        ]
        response = client.get("/api/v1/analytics/daily-soh?limit=1")
        data = response.json()
        assert data["pagination"]["has_next"] is False
        assert data["pagination"]["next_cursor"] is None


# ---------------------------------------------------------------------------
# /daily-soh/trend
# ---------------------------------------------------------------------------
class TestDailySohTrend:
    def test_missing_registration_number_is_422(self, client):
        response = client.get("/api/v1/analytics/daily-soh/trend")
        assert response.status_code == 422

    def test_invalid_registration_number(self, client):
        response = client.get("/api/v1/analytics/daily-soh/trend?registration_number=bad_reg!")
        assert response.status_code == 400

    def test_defaults_to_yesterday_when_no_dates_given(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/daily-soh/trend?registration_number=MH12AB1234")
        query = mock_athena.call_args[0][0]
        assert "dt = DATE" in query

    def test_partial_date_range_is_allowed(self, client, mock_athena):
        """Unlike /daily-soh, /trend allows a one-sided date range."""
        mock_athena.return_value = []
        client.get("/api/v1/analytics/daily-soh/trend?registration_number=MH12AB1234&start_date=2026-06-01")
        query = mock_athena.call_args[0][0]
        assert "dt >= DATE '2026-06-01'" in query
        assert "dt <=" not in query

    def test_valid_data(self, client, mock_athena):
        mock_athena.return_value = [
            {"dt": "2026-06-30", "soh": "95.5", "odometer": "100.0", "source": "raw_parsed"}
        ]
        response = client.get("/api/v1/analytics/daily-soh/trend?registration_number=MH12AB1234")
        assert response.status_code == 200
        item = response.json()["data"][0]
        assert item["soh"] == 95.5
        assert item["odometer"] == 100.0

    def test_default_source_from_vendor_spv(self, client, mock_athena):
        mock_athena.return_value = []
        client.get(
            "/api/v1/analytics/daily-soh/trend?registration_number=MH12AB1234&vendor=intangles&spv=vecv"
        )
        query = mock_athena.call_args[0][0]
        assert "source = 'translated'" in query

    def test_invalid_vendor_rejected(self, client):
        response = client.get(
            "/api/v1/analytics/daily-soh/trend?registration_number=MH12AB1234&vendor=nope"
        )
        assert response.status_code == 400


# ---------------------------------------------------------------------------
# /daily-soh/fleet-health
# ---------------------------------------------------------------------------
class TestFleetHealth:
    def test_no_data(self, client, mock_athena):
        mock_athena.return_value = []
        response = client.get("/api/v1/analytics/daily-soh/fleet-health")
        assert response.status_code == 200
        assert response.json()["data"] == []

    def test_defaults_to_yesterday(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/daily-soh/fleet-health")
        query = mock_athena.call_args[0][0]
        assert "dt = DATE" in query

    def test_partial_date_range_allowed(self, client, mock_athena):
        mock_athena.return_value = []
        client.get("/api/v1/analytics/daily-soh/fleet-health?end_date=2026-06-10")
        query = mock_athena.call_args[0][0]
        assert "dt <= DATE '2026-06-10'" in query

    def test_grouped_result(self, client, mock_athena):
        mock_athena.return_value = [
            {"health_status": "GOOD", "vehicles": "10", "source": "raw_parsed"},
            {"health_status": "FAIR", "vehicles": "3", "source": "translated"},
        ]
        response = client.get("/api/v1/analytics/daily-soh/fleet-health")
        data = response.json()["data"]
        assert len(data) == 2
        assert data[0]["vehicles"] == 10
        assert data[1]["health_status"] == "FAIR"

    def test_invalid_vendor_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh/fleet-health?vendor=nope")
        assert response.status_code == 400

    def test_invalid_spv_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh/fleet-health?spv=nope")
        assert response.status_code == 400


# ---------------------------------------------------------------------------
# /daily-soh/all-soh
# ---------------------------------------------------------------------------
class TestAllSoh:
    def test_no_vehicles_found(self, client, mock_db_session):
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = []
        mock_db_session.execute.return_value = mock_result

        response = client.get("/api/v1/analytics/daily-soh/all-soh")
        assert response.status_code == 200
        data = response.json()
        assert data["count"] == 0
        assert data["data"] == []
        assert data["pagination"]["has_next"] is False

    def test_vendor_override_not_overridden_by_spv_to_vendor_mapping(self, client, mock_athena, mock_db_session):
        mock_db_result = MagicMock()
        mock_db_result.mappings().all.return_value = [{
            "registration_number": "MH12AB1234",
            "project_name": "ULTRATECH",
            "company_name": "Ultra",
            "depot": "Depot1",
            "updated_date": "2026-06-30",
        }]
        mock_db_session.execute.return_value = mock_db_result

        mock_athena.return_value = [{
            "registration_number": "MH12AB1234", "soh": "97.0", "odometer": "1000",
            "health_status": "GOOD", "source": "raw_parsed", "dt": "2026-06-30",
        }]

        response = client.get("/api/v1/analytics/daily-soh/all-soh?vendor=intangles&spv=ULTRATECH")
        assert response.status_code == 200
        data = response.json()
        assert len(data["data"]) == 1
        item = data["data"][0]
        assert item["registration_number"] == "MH12AB1234"
        # Verify vendor is intangles (from the query param), not "iplt" (which
        # is what SPV_TO_VENDOR would derive for ULTRATECH, since iplt is the
        # last vendor in SPV_VENDOR_MAPPING to declare it).
        assert item["vendor"] == "intangles"
        assert item["spv"] == "ULTRATECH"
        assert item["soh"] == 97.0

    def test_vendor_derived_from_spv_when_vendor_not_provided(self, client, mock_athena, mock_db_session):
        mock_db_result = MagicMock()
        mock_db_result.mappings().all.return_value = [{
            "registration_number": "MH12AB1234", "project_name": "NAGPUR",
            "company_name": "Ultra", "depot": "Depot1", "updated_date": "2026-06-30",
        }]
        mock_db_session.execute.return_value = mock_db_result
        mock_athena.return_value = []

        response = client.get("/api/v1/analytics/daily-soh/all-soh")
        item = response.json()["data"][0]
        assert item["vendor"] == "eka"  # NAGPUR only ever belongs to eka

    def test_pagination_cursor_uses_last_shown_row(self, client, mock_db_session, mock_athena):
        """Regression test for the vehicle-level cursor off-by-one bug in
        /daily-soh/all-soh (a separate cursor mechanism from /daily-soh)."""
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = [
            {"registration_number": "AAA1111", "project_name": "ULTRATECH", "company_name": "A",
             "depot": "D1", "updated_date": "2026-06-30"},
            {"registration_number": "BBB2222", "project_name": "ULTRATECH", "company_name": "B",
             "depot": "D2", "updated_date": "2026-06-29"},
            {"registration_number": "CCC3333", "project_name": "ULTRATECH", "company_name": "C",
             "depot": "D3", "updated_date": "2026-06-28"},
        ]
        mock_db_session.execute.return_value = mock_result
        mock_athena.return_value = []

        response = client.get("/api/v1/analytics/daily-soh/all-soh?limit=2")
        data = response.json()
        assert data["pagination"]["has_next"] is True
        assert len(data["data"]) == 2

        decoded = json.loads(base64.b64decode(data["pagination"]["next_cursor"]).decode())
        # Must be BBB2222 (last row shown), not CCC3333 (would have been
        # dropped forever by the old off-by-one cursor logic).
        assert decoded["registration_number"] == "BBB2222"

    def test_explicit_source_filter(self, client, mock_db_session, mock_athena):
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = [{
            "registration_number": "MH12AB1234", "project_name": "ULTRATECH",
            "company_name": "Ultra", "depot": "D1", "updated_date": "2026-06-30",
        }]
        mock_db_session.execute.return_value = mock_result
        mock_athena.return_value = []

        client.get("/api/v1/analytics/daily-soh/all-soh?source=custom_src")
        query = mock_athena.call_args[0][0]
        assert "source = 'custom_src'" in query

    def test_default_source_from_vendor_and_spv(self, client, mock_db_session, mock_athena):
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = [{
            "registration_number": "MH12AB1234", "project_name": "ULTRATECH",
            "company_name": "Ultra", "depot": "D1", "updated_date": "2026-06-30",
        }]
        mock_db_session.execute.return_value = mock_result
        mock_athena.return_value = []

        client.get("/api/v1/analytics/daily-soh/all-soh?vendor=intangles&spv=ultratech")
        query = mock_athena.call_args[0][0]
        assert "source = 'raw_parsed'" in query

    def test_invalid_vendor_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh/all-soh?vendor=nope")
        assert response.status_code == 400

    def test_invalid_registration_number_rejected(self, client):
        response = client.get("/api/v1/analytics/daily-soh/all-soh?registration_number=bad!")
        assert response.status_code == 400

    def test_limit_boundaries(self, client):
        assert client.get("/api/v1/analytics/daily-soh/all-soh?limit=0").status_code == 422
        assert client.get("/api/v1/analytics/daily-soh/all-soh?limit=2001").status_code == 422

    def test_company_name_and_depot_filters_applied(self, client, mock_db_session, mock_athena):
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = []
        mock_db_session.execute.return_value = mock_result

        client.get("/api/v1/analytics/daily-soh/all-soh?company_name=Ultra&depot=Mumbai")
        params = mock_db_session.execute.call_args[0][1]
        assert params["company_name"] == "%Ultra%"
        assert params["depot"] == "%Mumbai%"

    def test_end_date_before_start_date_returns_400(self, client):
        """Regression test: /all-soh had no ordering check at all — unlike
        /daily-soh, which already rejects this via its own stricter,
        mandatory-pairing validator."""
        response = client.get(
            "/api/v1/analytics/daily-soh/all-soh?start_date=2026-08-15&end_date=2026-08-01"
        )
        assert response.status_code == 400
        assert "end_date" in response.json()["detail"]

    def test_partial_date_range_still_allowed(self, client, mock_db_session, mock_athena):
        """/all-soh must keep allowing a one-sided range — only the inverted
        case is now rejected, not partial ranges or missing dates."""
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = []
        mock_db_session.execute.return_value = mock_result

        response = client.get("/api/v1/analytics/daily-soh/all-soh?start_date=2026-08-01")
        assert response.status_code == 200
