import pytest

def test_daily_soh_integration(client):
    response = client.get("/api/v1/analytics/daily-soh?registration_number=MH12AB1234&start_date=2026-06-29&end_date=2026-06-29")
    assert response.status_code == 200
    data = response.json()
    assert len(data.get("data", [])) == 1
    
    item = data["data"][0]
    # In DuckDB we get a float, but our python cast logic should handle it or it stays float
    assert item["registration_number"] == "MH12AB1234"
    assert item["spv"] == "ULTRATECH"
    assert item["vendor"] == "intangles"
    assert item["source"] == "raw_parsed"
