import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from unittest.mock import MagicMock
import sys
import os

# Ensure the root directory is in the path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../../')))

# Import the DB dependency
from api_auth_service import get_db

# Import all routers
from voltrack_job_apis.vehicle_master_api import router as vehicle_master_router
from voltrack_job_apis.live_alerts_apis import router as live_alerts_router
from voltrack_job_apis.soc_discharge_apis import router as soc_discharge_router
from voltrack_job_apis.soc_jump_drop_apis import router as soc_jump_drop_router
from voltrack_job_apis.battery_voltage_apis import router as battery_voltage_router
from voltrack_job_apis.charging_sessions_apis import router as charging_sessions_router
from voltrack_job_apis.daily_soh_apis import router as daily_soh_router
from voltrack_job_apis.high_temperature_apis import router as high_temperature_router
from voltrack_job_apis.motor_temperature_apis import router as motor_temperature_router
from voltrack_job_apis.speed_violations_summary_apis import router as speed_violations_router
from voltrack_job_apis.temperature_differential_apis import router as temperature_differential_router
from voltrack_job_apis.voltage_differential_apis import router as voltage_differential_router
from voltrack_job_apis.low_soc_sessions_apis import router as low_soc_sessions_router
from voltrack_job_apis.voltrack_raw_db_apis import router as voltrack_raw_db_router
from voltrack_job_apis.voltrack_processed_apis import router as voltrack_processed_router
from voltrack_job_apis.voltrack_job_service import router as voltrack_job_service_router
from voltrack_job_apis.pack_voltage_differential_apis import router as pack_voltage_differential_router
from voltrack_job_apis.soc_differential_apis import router as soc_differential_router

# Create a FastAPI app instance for testing
app = FastAPI()

# Include all routers
app.include_router(vehicle_master_router)
app.include_router(live_alerts_router)
app.include_router(soc_discharge_router)
app.include_router(soc_jump_drop_router)
app.include_router(battery_voltage_router)
app.include_router(charging_sessions_router)
app.include_router(daily_soh_router)
app.include_router(high_temperature_router)
app.include_router(motor_temperature_router)
app.include_router(speed_violations_router)
app.include_router(temperature_differential_router)
app.include_router(voltage_differential_router)
app.include_router(low_soc_sessions_router)
app.include_router(voltrack_raw_db_router)
app.include_router(voltrack_processed_router)
app.include_router(voltrack_job_service_router)
app.include_router(pack_voltage_differential_router)
app.include_router(soc_differential_router)

# Mock DB Dependency Override
def override_get_db():
    # Mocking the SQLAlchemy Session
    mock_session = MagicMock()
    
    # Mock the execute method to return a chainable mock that mimics SQLAlchemy's ResultProxy
    # specifically to support: result = db.execute(...); rows = result.mappings().all()
    mock_result = MagicMock()
    mock_mappings = MagicMock()
    
    # For a generic return value, returning an empty list for rows
    # You can customize this in specific tests if needed using monkeypatch
    mock_mappings.all.return_value = []
    mock_result.mappings.return_value = mock_mappings
    
    mock_session.execute.return_value = mock_result
    
    yield mock_session

app.dependency_overrides[get_db] = override_get_db

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c
