import sys
import os
import pytest
from unittest.mock import patch, MagicMock

# Add the parent directory to sys.path so we can import our modules
sys.path.append(os.path.join(os.path.dirname(__file__), '..'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'voltrack_job_apis'))

from fastapi.testclient import TestClient
from main import app
from api_auth_service import get_db
from voltrack_job_apis.db_connection import get_telemetry_db

# Mock AuthMiddleware dispatch to skip authentication in tests
@pytest.fixture(autouse=True, scope="session")
def disable_auth_middleware():
    with patch("api_auth_service.AuthMiddleware.dispatch") as mock_dispatch:
        # Just pass the request through to the next handler
        async def mock_dispatch_impl(request, call_next):
            # To simulate successful auth, set mock state
            request.state.client_id = "test_client_id"
            request.state.key_name = "test_key"
            return await call_next(request)
        
        mock_dispatch.side_effect = mock_dispatch_impl
        yield

# Mock the Postgres DB session
@pytest.fixture
def mock_db_session():
    mock_session = MagicMock()
    return mock_session

# Override the FastAPI dependency
@pytest.fixture(autouse=True)
def override_dependencies(mock_db_session):
    def override_get_db():
        yield mock_db_session
        
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_telemetry_db] = override_get_db
    yield
    app.dependency_overrides.clear()

# Mock AthenaService
@pytest.fixture
def mock_athena():
    with patch("aws_s3_service.AthenaService.execute_query") as mock_execute:
        yield mock_execute

@pytest.fixture
def client():
    return TestClient(app)
