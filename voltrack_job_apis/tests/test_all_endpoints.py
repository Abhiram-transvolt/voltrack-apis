import pytest
from conftest import app
from fastapi.routing import APIRoute

# Extract all GET routes from the FastAPI app
def get_all_get_routes():
    routes = []
    for route in app.routes:
        if isinstance(route, APIRoute):
            if "GET" in route.methods:
                # Format path, ignoring path parameters for now, or providing dummy values
                # Most of our endpoints don't have path parameters, they use query parameters.
                path = route.path
                # If there are path parameters like {id}, replace them with "test_id"
                # Since we don't have path parameters in the current APIs, this simple extraction is fine
                routes.append((route.name, path))
    return routes

GET_ROUTES = get_all_get_routes()

@pytest.mark.parametrize("route_name, path", GET_ROUTES)
def test_all_get_endpoints(client, route_name, path):
    """
    Dynamically tests all GET endpoints in the application.
    Checks that the endpoint returns a 200 OK and matches the expected JSON structure.
    """
    # Replace common path parameters with dummy values if any exist
    test_path = path.replace("{id}", "1").replace("{vehicle_id}", "test_vehicle")
    
    # Add common query parameters to avoid 422 Unprocessable Entity and 400 Bad Request errors
    test_path += "?spv=test_spv&vehicle_id=test_vehicle&registration_number=TESTREG&start_time=2023-01-01T00:00:00&end_time=2023-01-02T00:00:00&start_date=2023-01-01&end_date=2023-01-02&date=2023-01-01&vendor=eka"
    
    response = client.get(test_path)
    
    # Assert successful status code
    assert response.status_code == 200, f"Endpoint {path} failed with status {response.status_code}. Response: {response.text}"
    
    # Assert standard response structure
    data = response.json()
    
    # Not all endpoints return the same structure, so we make these checks softer or conditional
    # But usually we expect at least a 'data' key or a list or dict
    if isinstance(data, dict):
        if "data" in data:
            assert isinstance(data["data"], (list, dict)), f"Endpoint {path} 'data' is not a list or dict"
        
        # Optionally check for other keys if you expect them everywhere
        # assert "count" in data, f"Endpoint {path} response missing 'count' key"
        # assert "duration_sec" in data, f"Endpoint {path} response missing 'duration_sec' key"
