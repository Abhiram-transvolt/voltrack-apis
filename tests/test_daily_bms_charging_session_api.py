"""
Deep test suite for voltrack_job_apis/daily_bms_charging_session_apis.py
(GET /daily-distance-baseline)

No test file previously existed for this endpoint.
"""
import base64


def _daily_distance_row(registration_number, dt, full_count):
    return {
        "registration_number": registration_number,
        "haversine_distance_km": 10.0,
        "odometer_distance_km": 11.0,
        "distance_km": 11.0,
        "distance_source": "odometer",
        "start_odometer": 100.0,
        "end_odometer": 111.0,
        "dt": dt,
        "vendor": "intangles",
        "spv": "ULTRATECH",
        "full_count": full_count,
    }


def test_invalid_registration_number(client):
    response = client.get("/api/v1/analytics/daily-distance-baseline?registration_number=bad!")
    assert response.status_code == 400


def test_invalid_vendor(client):
    response = client.get("/api/v1/analytics/daily-distance-baseline?vendor=nope")
    assert response.status_code == 400


def test_invalid_spv(client):
    response = client.get("/api/v1/analytics/daily-distance-baseline?spv=nope")
    assert response.status_code == 400


def test_no_data(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/daily-distance-baseline")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert data["data"] == []
    assert data["metadata"]["total_records"] == 0
    assert data["pagination"]["has_more"] is False
    assert data["pagination"]["next_cursor"] is None


def test_cursor_pagination_returns_next_cursor_and_filters_after_last_row(client, mock_athena):
    mock_athena.side_effect = [
        [
            _daily_distance_row("MH12AB1234", "2026-06-30", 3),
            _daily_distance_row("MH12AB5678", "2026-06-30", 3),
            _daily_distance_row("MH12AB9999", "2026-06-29", 3),
        ],
        [_daily_distance_row("MH12AB9999", "2026-06-29", 3)],
    ]

    first_response = client.get(
        "/api/v1/analytics/daily-distance-baseline?limit=2"
    )
    first_data = first_response.json()
    assert first_response.status_code == 200
    assert len(first_data["data"]) == 2
    assert first_data["pagination"]["has_more"] is True
    next_cursor = first_data["pagination"]["next_cursor"]
    assert base64.urlsafe_b64decode(next_cursor).decode() == "2026-06-30|MH12AB5678"

    second_response = client.get(
        f"/api/v1/analytics/daily-distance-baseline?limit=2&page=7&cursor={next_cursor}"
    )
    second_data = second_response.json()
    assert second_response.status_code == 200
    assert len(second_data["data"]) == 1
    assert second_data["pagination"]["has_more"] is False
    assert second_data["pagination"]["next_cursor"] is None
    assert second_data["metadata"]["page"] is None

    second_query = mock_athena.call_args[0][0]
    assert "dt < DATE '2026-06-30'" in second_query
    assert "registration_number > 'MH12AB5678'" in second_query
    assert "OFFSET 0 LIMIT 3" in second_query


def test_invalid_cursor_returns_400_without_querying_athena(client, mock_athena):
    response = client.get("/api/v1/analytics/daily-distance-baseline?cursor=invalid")
    assert response.status_code == 400
    mock_athena.assert_not_called()


def test_valid_data_type_casting(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234",
        "haversine_distance_km": "105.5", "odometer_distance_km": "110.2",
        "distance_km": "108.0", "distance_source": "odometer",
        "start_odometer": "1000.0", "end_odometer": "1108.0",
        "dt": "2026-06-30", "vendor": "intangles", "spv": "ULTRATECH",
    }]
    response = client.get("/api/v1/analytics/daily-distance-baseline")
    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["haversine_distance_km"] == 105.5
    assert item["distance_km"] == 108.0


def test_null_numeric_fields_stay_none(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234", "haversine_distance_km": None,
        "odometer_distance_km": None, "distance_km": None, "distance_source": None,
        "start_odometer": None, "end_odometer": None, "dt": "2026-06-30",
        "vendor": None, "spv": None,
    }]
    response = client.get("/api/v1/analytics/daily-distance-baseline")
    item = response.json()["data"][0]
    assert item["haversine_distance_km"] is None
    assert item["distance_km"] is None


def test_vendor_spv_normalized_in_query(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/daily-distance-baseline?vendor=INTANGLES&spv=vecv")
    query = mock_athena.call_args[0][0]
    assert "vendor = 'intangles'" in query
    assert "spv = 'VECV'" in query


def test_no_filters_at_all_uses_1_equals_1(client, mock_athena):
    mock_athena.return_value = []
    client.get("/api/v1/analytics/daily-distance-baseline")
    query = mock_athena.call_args[0][0]
    assert "WHERE 1=1" in query


def test_date_filters_applied(client, mock_athena):
    mock_athena.return_value = []
    client.get(
        "/api/v1/analytics/daily-distance-baseline?start_date=2026-06-01&end_date=2026-06-10"
    )
    query = mock_athena.call_args[0][0]
    assert "dt >= DATE '2026-06-01'" in query
    assert "dt <= DATE '2026-06-10'" in query


def test_metadata_reflects_applied_filters(client, mock_athena):
    mock_athena.return_value = []
    response = client.get(
        "/api/v1/analytics/daily-distance-baseline?vendor=eka&spv=nagpur&registration_number=MH12AB1234"
    )
    metadata = response.json()["metadata"]["filters_applied"]
    assert metadata["vendor"] == "eka"
    assert metadata["spv"] == "nagpur"
    assert metadata["registration_number"] == "MH12AB1234"
    assert "distance_source" not in metadata


def test_query_failure_returns_500(client, mock_athena):
    mock_athena.side_effect = Exception("boom")
    response = client.get("/api/v1/analytics/daily-distance-baseline")
    assert response.status_code == 500


# --------------------------------------------------
# start_date / end_date ordering
# --------------------------------------------------
def test_end_date_before_start_date_returns_400(client, mock_athena):
    """Regression test: this used to return 200 with an empty result set
    (an unsatisfiable dt >= ... AND dt <= ... range) instead of being
    rejected as invalid input."""
    response = client.get(
        "/api/v1/analytics/daily-distance-baseline?start_date=2026-08-01&end_date=2026-07-01"
    )
    assert response.status_code == 400
    assert "end_date" in response.json()["detail"]
    mock_athena.assert_not_called()  # rejected before ever reaching Athena


def test_end_date_equal_to_start_date_is_allowed(client, mock_athena):
    mock_athena.return_value = []
    response = client.get(
        "/api/v1/analytics/daily-distance-baseline?start_date=2026-08-01&end_date=2026-08-01"
    )
    assert response.status_code == 200


def test_end_date_after_start_date_is_allowed(client, mock_athena):
    mock_athena.return_value = []
    response = client.get(
        "/api/v1/analytics/daily-distance-baseline?start_date=2026-08-01&end_date=2026-08-10"
    )
    assert response.status_code == 200


def test_start_date_alone_is_allowed(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/daily-distance-baseline?start_date=2026-08-01")
    assert response.status_code == 200


def test_end_date_alone_is_allowed(client, mock_athena):
    mock_athena.return_value = []
    response = client.get("/api/v1/analytics/daily-distance-baseline?end_date=2026-08-01")
    assert response.status_code == 200
