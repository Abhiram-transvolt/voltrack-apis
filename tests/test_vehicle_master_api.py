import pytest
from unittest.mock import MagicMock

def test_vehicle_master_invalid_reg(client):
    response = client.get("/api/v1/vehicle-master?registration_number=INVALID#")
    assert response.status_code == 400  # invalid charset/length is now rejected up front


def test_vehicle_master_registration_number_partial_rejected(client):
    # A partial plate (e.g. "MH40D") must be reported as invalid, not
    # silently treated as valid/empty.
    response = client.get("/api/v1/vehicle-master?registration_number=MH40D")
    assert response.status_code == 400


def test_vehicle_master_spv_not_in_allowed_list_rejected(client):
    # spv now goes straight through validate_spv_strict (no more min_length
    # query constraint short-circuiting into a raw pydantic 422): a value
    # that isn't one of the fixed SPVs is reported as a single, consistent
    # 400 "spv is not supported" instead.
    response = client.get("/api/v1/vehicle-master/basic-details?spv=U")
    assert response.status_code == 400


def test_vehicle_master_vehicle_type_too_short_422(client):
    response = client.get("/api/v1/vehicle-master/basic-details?vehicle_type=A")
    assert response.status_code == 422


def test_vehicle_master_vehicle_type_unknown_value_rejected(client):
    response = client.get("/api/v1/vehicle-master/basic-details?vehicle_type=Diesel")
    assert response.status_code == 400


def test_vehicle_master_vehicle_type_exact_match_not_substring(client, mock_db_session):
    """AC used to be matched with ILIKE, which also matches "Non AC" (since
    "AC" is a substring of it) -- and vice versa. Both queries must now
    build an exact (case-insensitive) equality filter, not LIKE."""
    captured = {}

    def fake_execute(query, params):
        captured["query"] = str(query)
        captured["params"] = params
        mock_result = MagicMock()
        mock_result.mappings().all.return_value = []
        return mock_result

    mock_db_session.execute.side_effect = fake_execute

    client.get("/api/v1/vehicle-master/basic-details?vehicle_type=AC")
    assert "ILIKE" not in captured["query"]
    assert captured["params"]["vehicle_type"] == "AC"

    client.get("/api/v1/vehicle-master/basic-details?vehicle_type=Non AC")
    assert "ILIKE" not in captured["query"]
    assert captured["params"]["vehicle_type"] == "NON AC"


def test_vehicle_master_no_data(client, mock_db_session):
    mock_db_result = MagicMock()
    mock_db_result.mappings().all.return_value = []
    mock_db_session.execute.return_value = mock_db_result
    
    response = client.get("/api/v1/vehicle-master?registration_number=MH12AB1234")
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 0

def test_vehicle_master_valid_data(client, mock_db_session):
    mock_db_result = MagicMock()
    mock_db_result.mappings().all.return_value = [{
        "registration_number": "MH12AB1234",
        "project_name": "ULTRATECH",
        "company_name": "Ultra",
        "location": "Pune",
        "depot": "Depot 1",
        "chassis_number": "CH123",
        "motor_no": "M123",
        "mac_id": "MAC123",
        "vehicle_type": "EV",
        "vehicle_category": "Truck",
        "seating_capacity": 2,
        "length": "10m",
        "vehicle_registration_date": "2026-06-30",
        "battery_type": "LFP",
        "battery_capacity": "250kWh",
        "model_number": "MODEL123",
        "category": "Heavy",
        "vendor_name": "intangles",
        "specs": "Good"
    }]
    mock_db_session.execute.return_value = mock_db_result
    
    response = client.get("/api/v1/vehicle-master?registration_number=MH12AB1234")
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    
    item = data["data"][0]
    assert item["registration_number"] == "MH12AB1234"
    assert item["project_name"] == "ULTRATECH"
