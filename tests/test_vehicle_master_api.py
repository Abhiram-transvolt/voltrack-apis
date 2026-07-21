import pytest
from unittest.mock import MagicMock

def test_vehicle_master_invalid_reg(client):
    response = client.get("/api/v1/vehicle-master?registration_number=INVALID#")
    assert response.status_code == 200 # Note: vehicle master just does a DB query and may return empty if not found, unless validation fails
    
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
