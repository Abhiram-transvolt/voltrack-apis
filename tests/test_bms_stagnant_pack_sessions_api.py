import base64


ENDPOINT = "/api/v1/analytics/bms-stagnant-pack-sessions"


def test_no_data(client, mock_athena):
    mock_athena.return_value = []

    response = client.get(f"{ENDPOINT}?registration_number=MH12AB1234")

    assert response.status_code == 200
    assert response.json()["data"] == []


def test_invalid_registration_number(client):
    response = client.get(f"{ENDPOINT}?registration_number=bad!")

    assert response.status_code == 400


def test_data_includes_schema_fields_and_converts_types(client, mock_athena):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234",
        "start_time": "2026-06-30 10:00:00",
        "end_time": "2026-06-30 11:00:00",
        "duration_seconds": "3600",
        "bms_soc_gain": "0",
        "pack_a_start": "20.0",
        "pack_a_end": "21.0",
        "pack_a_gain": "1.0",
        "pack_a_readings": "10",
        "pack_b_start": "30.0",
        "pack_b_end": "31.0",
        "pack_b_gain": "1.0",
        "pack_b_readings": "10",
        "pack_c_start": "40.0",
        "pack_c_end": "41.0",
        "pack_c_gain": "1.0",
        "pack_c_readings": "10",
        "stagnant_packs": "A",
        "pack_gains_range": "0",
        "high_imbalance": "false",
        "stagnant_pack_duration_seconds": "1800",
        "dt": "2026-06-30",
        "vendor": "intangles",
        "spv": "ULTRATECH",
    }]

    response = client.get(f"{ENDPOINT}?registration_number=MH12AB1234")

    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["duration_seconds"] == 3600
    assert item["bms_soc_gain"] == 0.0
    assert item["pack_a_readings"] == 10
    assert item["pack_gains_range"] == 0.0
    assert item["stagnant_pack_duration_seconds"] == 1800
    assert item["start_time"] == "2026-06-30T10:00:00"
    assert item["end_time"] == "2026-06-30T11:00:00"
    schema_fields = {
        "registration_number",
        "start_time",
        "end_time",
        "duration_seconds",
        "bms_soc_gain",
        "pack_a_start",
        "pack_a_end",
        "pack_a_gain",
        "pack_a_readings",
        "pack_b_start",
        "pack_b_end",
        "pack_b_gain",
        "pack_b_readings",
        "pack_c_start",
        "pack_c_end",
        "pack_c_gain",
        "pack_c_readings",
        "stagnant_packs",
        "pack_gains_range",
        "high_imbalance",
        "stagnant_pack_duration_seconds",
        "dt",
        "vendor",
        "spv",
    }
    assert set(item) == schema_fields
    query = mock_athena.call_args[0][0]
    assert all(field in query for field in schema_fields)


def test_invalid_numeric_values_are_null_and_high_imbalance_is_boolean(
    client, mock_athena
):
    mock_athena.return_value = [{
        "registration_number": "MH12AB1234",
        "duration_seconds": "3600.0",
        "pack_a_start": "NaN",
        "high_imbalance": "false",
    }]

    response = client.get(f"{ENDPOINT}?registration_number=MH12AB1234")

    assert response.status_code == 200
    item = response.json()["data"][0]
    assert item["duration_seconds"] == 3600
    assert item["pack_a_start"] is None
    assert item["high_imbalance"] is False


def test_pagination_cursor_uses_last_returned_row(client, mock_athena):
    mock_athena.return_value = [
        {
            "registration_number": "AA1111AA11",
            "start_time": "2026-06-30 10:00:00.123456",
            "dt": "2026-06-30",
        },
        {
            "registration_number": "BB2222BB22",
            "start_time": "2026-06-29 10:00:00",
            "dt": "2026-06-29",
        },
    ]

    response = client.get(f"{ENDPOINT}?limit=1")

    assert response.status_code == 200
    data = response.json()
    assert data["pagination"]["has_next"] is True
    decoded_cursor = base64.b64decode(data["pagination"]["next_cursor"]).decode()
    assert decoded_cursor == "2026-06-30T10:00:00.123456|AA1111AA11|2026-06-30"
    assert "FROM \"voltrack_jobs\".bms_stagnant_pack_sessions" in mock_athena.call_args[0][0]

    mock_athena.return_value = []
    next_page = client.get(
        ENDPOINT, params={"cursor": data["pagination"]["next_cursor"]}
    )
    assert next_page.status_code == 200
    query = mock_athena.call_args[0][0]
    assert "start_time < TIMESTAMP '2026-06-30 10:00:00.123456'" in query
    assert "registration_number = 'AA1111AA11'" in query
    assert "dt < DATE '2026-06-30'" in query
