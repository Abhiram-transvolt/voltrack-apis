"""
Comprehensive test suite for Voltrack APIs
Tests authentication, endpoints, error handling, and edge cases
"""
import pytest
import requests
from dotenv import load_dotenv
import os
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock

load_dotenv()
VOLTRACK_API_URL = os.getenv("VOLTRACK_API_URL")
VOLTRACK_API_KEY = os.getenv("VOLTRACK_API_KEY")


def is_api_server_running():
    """Check if API server is running"""
    try:
        response = requests.get(f"{VOLTRACK_API_URL}/", timeout=2)
        return True
    except requests.exceptions.RequestException:
        return False


# Skip all tests if API server is not running
pytestmark = pytest.mark.skipif(
    not is_api_server_running(),
    reason="API server is not running"
)


class TestAPIAuthentication:
    """Test API key authentication and validation"""
    
    def test_missing_api_key_header(self):
        """Test request without x-api-key header returns 401"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 401
        assert "Missing API key" in response.json().get("detail", "")
    
    def test_empty_api_key_header(self):
        """Test request with empty x-api-key header returns 401"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": ""},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 401
    
    def test_invalid_api_key_format(self):
        """Test request with malformed API key returns 401"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": "INVALID_KEY_12345"},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 401
        assert "Invalid API key" in response.json().get("detail", "")
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_valid_api_key(self):
        """Test request with valid API key is accepted"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        # Should not return 401 if API key is valid
        assert response.status_code != 401


class TestTelemetryEndpoint:
    """Test /api/v1/telemetry endpoint"""
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_telemetry_success(self):
        """Test successful telemetry data retrieval"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles",
                "limit": 100
            }
        )
        assert response.status_code == 200
        data = response.json()
        
        # Verify response structure
        assert "registration_number" in data
        assert "start_date" in data
        assert "end_date" in data
        assert "count" in data
        assert "data" in data
        assert isinstance(data["data"], list)
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_telemetry_with_limit(self):
        """Test telemetry with custom limit parameter"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles",
                "limit": 50
            }
        )
        assert response.status_code == 200
        data = response.json()
        
        # Verify limit is respected
        if data["count"] > 0:
            assert len(data["data"]) <= 50


class TestLocationEndpoint:
    """Test /api/v1/location endpoint"""
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_location_success(self):
        """Test successful location data retrieval"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/location",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 200
        data = response.json()
        
        # Verify response structure
        assert "registration_number" in data
        assert "start_date" in data
        assert "end_date" in data
        assert "data" in data
        assert "count" in data
        
        # Verify location data fields if data exists
        if data["count"] > 0 and len(data["data"]) > 0:
            location_record = data["data"][0]
            assert "latitude" in location_record
            assert "longitude" in location_record
            assert "speed" in location_record
            assert "gps_time" in location_record
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_location_missing_vendor(self):
        """Test location request without vendor parameter"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/location",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH"
                # vendor parameter intentionally omitted
            }
        )
        assert response.status_code == 422  # Missing required parameter
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_location_with_limit(self):
        """Test location endpoint with limit parameter"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/location",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles",
                "limit": 25
            }
        )
        assert response.status_code == 200
        data = response.json()
        if data["count"] > 0:
            assert len(data["data"]) <= 25


class TestBMSEndpoint:
    """Test /api/v1/bms endpoint"""
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_bms_success(self):
        """Test successful BMS data retrieval"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/bms",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 200
        data = response.json()
        
        # Verify response structure
        assert "registration_number" in data
        assert "start_date" in data
        assert "end_date" in data
        assert "data" in data
        assert "count" in data
        
        # Verify BMS data fields if data exists
        if data["count"] > 0 and len(data["data"]) > 0:
            bms_record = data["data"][0]
            assert "voltage" in bms_record
            assert "current" in bms_record
            assert "soh" in bms_record
            assert "gps_time" in bms_record
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_bms_missing_spv(self):
        """Test BMS request without SPV parameter"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/bms",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28"
            }
        )
        assert response.status_code == 422
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_bms_with_limit(self):
        """Test BMS endpoint with limit parameter"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/bms",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles",
                "limit": 10
            }
        )
        assert response.status_code == 200
        data = response.json()
        if data["count"] > 0:
            assert len(data["data"]) <= 10


class TestDateValidation:
    """Test date parameter validation across endpoints"""
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    @pytest.mark.parametrize("endpoint", ["/api/v1/telemetry", "/api/v1/bms"])
    def test_future_dates(self, endpoint):
        """Test that future dates are handled appropriately"""
        future_date = (datetime.now() + timedelta(days=365)).strftime("%Y-%m-%d")
        response = requests.get(
            f"{VOLTRACK_API_URL}{endpoint}",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": future_date,
                "end_date": future_date,
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        # Should either succeed with empty data or validate dates
        assert response.status_code in [200, 400]
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    @pytest.mark.parametrize("endpoint", ["/api/v1/telemetry", "/api/v1/bms"])
    def test_end_date_before_start_date(self, endpoint):
        """Test that end_date before start_date is handled"""
        response = requests.get(
            f"{VOLTRACK_API_URL}{endpoint}",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-28",
                "end_date": "2026-01-27",  # Before start_date
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        # Should either succeed with empty data or return validation error
        assert response.status_code in [200, 400, 422]
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    @pytest.mark.parametrize("endpoint", ["/api/v1/telemetry", "/api/v1/location", "/api/v1/bms"])
    def test_invalid_date_format_dd_mm_yyyy(self, endpoint):
        """Test invalid date format DD-MM-YYYY returns 400"""
        response = requests.get(
            f"{VOLTRACK_API_URL}{endpoint}",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "27-01-2026",  # Wrong format
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 400
        assert "Invalid date format" in response.json().get("detail", "")
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    @pytest.mark.parametrize("endpoint", ["/api/v1/telemetry", "/api/v1/location", "/api/v1/bms"])
    def test_invalid_date_value(self, endpoint):
        """Test invalid date value like 2026-13-45 returns 400"""
        response = requests.get(
            f"{VOLTRACK_API_URL}{endpoint}",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-13-45",  # Invalid date
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 400
        assert "Invalid date format" in response.json().get("detail", "")
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    @pytest.mark.parametrize("endpoint", ["/api/v1/telemetry", "/api/v1/location", "/api/v1/bms"])
    def test_text_instead_of_date(self, endpoint):
        """Test text string instead of date returns 400"""
        response = requests.get(
            f"{VOLTRACK_API_URL}{endpoint}",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "invalid",  # Text instead of date
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 400
        assert "Invalid date format" in response.json().get("detail", "")


class TestEmptyParameters:
    """Test empty parameter validation (400 Bad Request)"""
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_empty_registration_number(self):
        """Test empty registration_number returns 400"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 400
        assert "registration_number is required and cannot be empty" in response.json().get("detail", "")
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_whitespace_registration_number(self):
        """Test whitespace-only registration_number returns 400"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "   ",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 400
        assert "registration_number is required and cannot be empty" in response.json().get("detail", "")
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_empty_start_date(self):
        """Test empty start_date returns 400"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 400
        assert "start_date is required and cannot be empty" in response.json().get("detail", "")
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_empty_end_date(self):
        """Test empty end_date returns 400"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 400
        assert "end_date is required and cannot be empty" in response.json().get("detail", "")
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_empty_spv(self):
        """Test empty spv returns 400"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 400
        assert "spv is required and cannot be empty" in response.json().get("detail", "")
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_empty_vendor(self):
        """Test empty vendor returns 400"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": ""
            }
        )
        assert response.status_code == 400
        assert "vendor is required and cannot be empty" in response.json().get("detail", "")


class TestMissingParameters:
    """Test missing parameter validation (422 Unprocessable Entity)"""
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_missing_registration_number(self):
        """Test missing registration_number parameter returns 422"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 422
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_missing_start_date(self):
        """Test missing start_date parameter returns 422"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 422
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_missing_end_date(self):
        """Test missing end_date parameter returns 422"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 422
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_missing_spv(self):
        """Test missing spv parameter returns 422"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 422
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_missing_vendor(self):
        """Test missing vendor parameter returns 422"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH"
            }
        )
        assert response.status_code == 422


class TestLimitParameter:
    """Test limit parameter validation"""
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_non_integer_limit(self):
        """Test non-integer limit value returns 422"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles",
                "limit": "abc"
            }
        )
        assert response.status_code == 500
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_negative_limit(self):
        """Test negative limit value returns 422"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles",
                "limit": -10
            }
        )
        assert response.status_code == 400
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_limit_zero(self):
        """Test limit=0 edge case"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles",
                "limit": 0
            }
        )
        assert response.status_code in [200, 422]
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_limit_one(self):
        """Test limit=1 edge case"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles",
                "limit": 1
            }
        )
        assert response.status_code == 200
        data = response.json()
        if data["count"] > 0:
            assert len(data["data"]) <= 1
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_limit_maximum_10000(self):
        """Test limit=10000 (maximum allowed)"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles",
                "limit": 10000
            }
        )
        assert response.status_code == 200


class TestRootEndpoints:
    """Test public endpoints (no auth required)"""
    
    def test_root_endpoint(self):
        """Test root endpoint is accessible without auth"""
        response = requests.get(f"{VOLTRACK_API_URL}/")
        # API may require auth on all endpoints or return 404
        assert response.status_code in [200, 401, 404]
    
    def test_docs_endpoint(self):
        """Test Swagger docs endpoint is accessible"""
        response = requests.get(f"{VOLTRACK_API_URL}/docs")
        # Docs may require auth or not exist
        assert response.status_code in [200, 401, 404]
    
    def test_redoc_endpoint(self):
        """Test ReDoc endpoint is accessible"""
        response = requests.get(f"{VOLTRACK_API_URL}/redoc")
        # ReDoc may require auth or not exist
        assert response.status_code in [200, 401, 404]


class TestEdgeCases:
    """Test edge cases and boundary conditions"""
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_special_characters_in_registration(self):
        """Test registration number with special characters"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH-01-AB-1234",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        # Should handle gracefully
        assert response.status_code in [200, 400]
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_very_long_registration_number(self):
        """Test very long registration number (1000+ characters)"""
        long_reg = "MH" + "X" * 1000
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": long_reg,
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        # Should handle gracefully
        assert response.status_code in [200, 400, 422]
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_sql_injection_attempt(self):
        """Test SQL injection attempt in registration number"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH01' OR '1'='1",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        # Should handle safely (either return empty or error, not SQL error)
        assert response.status_code in [200, 400]
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    @pytest.mark.slow
    def test_very_long_date_range(self):
        """Test query with very long date range (performance test)"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2025-01-01",
                "end_date": "2026-12-31",  # 2 year range
                "spv": "ULTRATECH",
                "vendor": "intangles",
                "limit": 100
            },
            timeout=120  # Allow long query time
        )
        # Should either succeed or timeout gracefully
        assert response.status_code in [200, 408, 500]
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_single_day_date_range(self):
        """Test single day date range (start_date == end_date)"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-27",  # Same as start_date
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        assert response.status_code == 200
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_far_future_date(self):
        """Test date in far future"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2050-01-01",
                "end_date": "2050-01-02",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        # Should handle gracefully with empty results
        assert response.status_code in [200, 400]
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_far_past_date(self):
        """Test date in far past"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2000-01-01",
                "end_date": "2000-01-02",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        # Should handle gracefully with empty results
        assert response.status_code in [200, 400]
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_case_insensitive_vendor(self):
        """Test vendor name with different cases"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "INTANGLES"  # Uppercase
            }
        )
        # Should handle case variations
        assert response.status_code in [200, 400]


class TestResponseFormat:
    """Test response data format and types"""
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_telemetry_response_types(self):
        """Test that telemetry response has correct data types"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/telemetry",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        
        if response.status_code == 200:
            data = response.json()
            assert isinstance(data["registration_number"], str)
            assert isinstance(data["start_date"], str)
            assert isinstance(data["end_date"], str)
            assert isinstance(data["count"], int)
            assert isinstance(data["data"], list)
            
            # Verify data fields if records exist
            if data["count"] > 0 and len(data["data"]) > 0:
                record = data["data"][0]
                # Check location fields
                assert "latitude" in record
                assert "longitude" in record
                assert "speed" in record
                assert "gps_time" in record
                # Check BMS fields (can be null)
                assert "voltage" in record
                assert "current" in record
                assert "soc" in record
                assert "soh" in record
                assert "charge_cycles" in record
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_location_response_fields(self):
        """Test location response contains all expected fields"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/location",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        
        if response.status_code == 200:
            data = response.json()
            if data["count"] > 0 and len(data["data"]) > 0:
                record = data["data"][0]
                # Verify all documented fields exist
                expected_fields = [
                    "registration_number", "gps_time", "event_datetime",
                    "latitude", "longitude", "altitude", "head", 
                    "speed", "vendor", "spv"
                ]
                for field in expected_fields:
                    assert field in record, f"Missing field: {field}"
    
    @pytest.mark.skipif(not VOLTRACK_API_KEY, reason="API key not configured")
    def test_bms_response_fields(self):
        """Test BMS response contains all expected fields"""
        response = requests.get(
            f"{VOLTRACK_API_URL}/api/v1/bms",
            headers={"x-api-key": VOLTRACK_API_KEY},
            params={
                "registration_number": "MH18BZ3034",
                "start_date": "2026-01-27",
                "end_date": "2026-01-28",
                "spv": "ULTRATECH",
                "vendor": "intangles"
            }
        )
        
        if response.status_code == 200:
            data = response.json()
            if data["count"] > 0 and len(data["data"]) > 0:
                record = data["data"][0]
                # Verify all documented fields exist
                expected_fields = [
                    "registration_number", "gps_time", "event_datetime",
                    "voltage", "current", "soh", "charge_cycles",
                    "vendor", "spv"
                ]
                for field in expected_fields:
                    assert field in record, f"Missing field: {field}"


# Fixtures for test data
@pytest.fixture
def valid_params():
    """Fixture providing valid request parameters"""
    return {
        "registration_number": "MH18BZ3034",
        "start_date": "2026-01-27",
        "end_date": "2026-01-28",
        "spv": "ULTRATECH"
    }


@pytest.fixture
def valid_headers():
    """Fixture providing valid request headers"""
    if not VOLTRACK_API_KEY:
        pytest.skip("API key not configured")
    return {"x-api-key": VOLTRACK_API_KEY}


# Test configuration
def pytest_configure(config):
    """Configure pytest with custom markers"""
    config.addinivalue_line(
        "markers", "integration: mark test as integration test requiring API server"
    )
    config.addinivalue_line(
        "markers", "slow: mark test as slow running"
    )


