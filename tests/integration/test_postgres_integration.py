import pytest

def test_vehicle_master_integration(client):
    # This hits the Postgres container and should return the fake data we seeded
    response = client.get("/api/v1/vehicle-master?registration_number=MH12AB1234")
    assert response.status_code == 200
    
    data = response.json()
    assert data["count"] == 1
    
    item = data["data"][0]
    assert item["registration_number"] == "MH12AB1234"
    assert item["project_name"] == "ULTRATECH"
    assert item["company_name"] == "Ultra"

def test_live_alerts_integration(client):
    # Live alerts also hits Postgres
    response = client.get("/api/v1/analytics/livealerts?registration_number=MH12AB1234")
    assert response.status_code == 200
    
    data = response.json()
    assert len(data["data"]) == 1
    
    item = data["data"][0]
    assert item["registration_number"] == "MH12AB1234"
    assert item["vendor"] == "intangles"
    assert item["spv"] == "ULTRATECH"
    assert item["rule"] == "Overspeed"
