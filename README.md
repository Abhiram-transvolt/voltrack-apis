# Voltrack APIs Documentation

## Overview

Voltrack APIs provide access to vehicle telemetry data including GPS location tracking and Battery Management System (BMS) metrics. The APIs query data from AWS Athena for scalable analytics.

**Base URL:** `http://your-server:port/api/v1`

**Version:** 1.0.0

---

## Authentication

All API endpoints (except `/`, `/docs`, `/redoc`) require authentication using an API key.

### API Key Header

Include your API key in every request:

```http
x-api-key: YOUR_API_KEY_HERE
```

### API Key Validation

- API key must exist in the authentication database
- API key must not be expired (TTL check)
- Returns `401 Unauthorized` if invalid or expired

---

## Endpoints

### 1. Combined Telemetry Data

Get both location and BMS data for a vehicle in a single request. Queries run in parallel for optimal performance.

**Endpoint:** `GET /api/v1/telemetry`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `registration_number` | string | Yes | Vehicle registration number |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `spv` | string | Yes | SPV name (e.g., ULTRATECH) |
| `vendor` | string | Yes | Data vendor name (e.g., intangles) |
| `limit` | integer | No | Max records per query (default: 5000, max: 10000) |


`to Fetch the 1 daya data then start date and end date must me same`

**Example Request:**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/telemetry?registration_number=MH01AB1234&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles&limit=500"
```

**Success Response (200 OK):**

```json
{
  "registration_number": "MH01AB1234",
  "start_date": "2026-01-27",
  "end_date": "2026-01-28",
  "location": {
    "data": [
      {
        "registration_number": "MH01AB1234",
        "gps_time": "1738022400000",
        "event_datetime": "2026-01-27 12:00:00",
        "latitude": "19.0760",
        "longitude": "72.8777",
        "altitude": "14",
        "head": "180",
        "speed": "45",
        "vendor": "intangles",
        "spv": "ULTRATECH"
      }
    ],
    "count": 1
  },
  "bms": {
    "data": [
      {
        "registration_number": "MH01AB1234",
        "gps_time": "1738022400000",
        "event_datetime": "2026-01-27 12:00:00",
        "voltage": "48.5",
        "current": "12.3",
        "spv": "ULTRATECH",
        "soh": "95.2",
        "vendor": "intangles",
        "charge_cycles": "150"
      }
    ],
    "count": 1
  }
}
```

**Error Responses:**

- **400 Bad Request** - Missing or invalid parameters:
  ```json
  {"detail": "registration_number is required and cannot be empty"}
  {"detail": "start_date is required and cannot be empty"}
  {"detail": "end_date is required and cannot be empty"}
  {"detail": "spv is required and cannot be empty"}
  {"detail": "vendor is required and cannot be empty"}
  {"detail": "Invalid date format. Use YYYY-MM-DD"}
  ```

- **401 Unauthorized** - Authentication failure (see Authentication section)

- **500 Internal Server Error** - Query execution failure:
  ```json
  {"detail": "Query execution failed: <error message>"}
  ```

---

### 2. Location Data Only

Get GPS location data for a vehicle.

**Endpoint:** `GET /api/v1/location`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `registration_number` | string | Yes | Vehicle registration number |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `spv` | string | Yes | SPV name |
| `vendor` | string | Yes | Data vendor name
| `limit` | integer | No | Max records (default: 1000, max: 10000) |

**Example Request:**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/location?registration_number=MH01AB1234&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles&limit=500"
```

**Success Response (200 OK):**

```json
{
  "registration_number": "MH01AB1234",
  "start_date": "2026-01-27",
  "end_date": "2026-01-28",
  "data": [
    {
      "registration_number": "MH01AB1234",
      "gps_time": "1738022400000",
      "event_datetime": "2026-01-27 12:00:00",
      "latitude": "19.0760",
      "longitude": "72.8777",
      "altitude": "14",
      "head": "180",
      "speed": "45",
      "vendor": "intangles",
      "spv": "ULTRATECH"
    }
  ],
  "count": 1
}
```

**Location Fields:**

- `registration_number`: Vehicle registration
- `gps_time`: Unix timestamp in milliseconds
- `event_datetime`: Human-readable timestamp
- `latitude`: GPS latitude
- `longitude`: GPS longitude
- `altitude`: Altitude in meters
- `head`: Heading/direction in degrees
- `speed`: Speed in km/h
- `vendor`: Data vendor name
- `spv`: SPV name

**Error Responses:**

- **400 Bad Request** - Missing or invalid parameters:
  ```json
  {"detail": "registration_number is required and cannot be empty"}
  {"detail": "start_date is required and cannot be empty"}
  {"detail": "end_date is required and cannot be empty"}
  {"detail": "spv is required and cannot be empty"}
  {"detail": "vendor is required and cannot be empty"}
  {"detail": "Invalid date format. Use YYYY-MM-DD"}
  ```

- **401 Unauthorized** - Authentication failure (see Authentication section)

- **500 Internal Server Error** - Query execution failure:
  ```json
  {"detail": "Query execution failed: <error message>"}
  ```

---

### 3. BMS Data Only

Get Battery Management System data for a vehicle.

**Endpoint:** `GET /api/v1/bms`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `registration_number` | string | Yes | Vehicle registration number |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `spv` | string | Yes | SPV name |
| `vendor` | string | Yes | Data vendor name |
| `limit` | integer | No | Max records (default: 1000, max: 10000) |

**Example Request:**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/bms?registration_number=MH01AB1234&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles&limit=500"
```

**Success Response (200 OK):**

```json
{
  "registration_number": "MH01AB1234",
  "start_date": "2026-01-27",
  "end_date": "2026-01-28",
  "data": [
    {
      "registration_number": "MH01AB1234",
      "gps_time": "1738022400000",
      "event_datetime": "2026-01-27 12:00:00",
      "voltage": "48.5",
      "current": "12.3",
      "spv": "ULTRATECH",
      "soh": "95.2",
      "vendor": "intangles",
      "charge_cycles": "150"
    }
  ],
  "count": 1
}
```

**BMS Fields:**

- `registration_number`: Vehicle registration
- `gps_time`: Unix timestamp in milliseconds
- `event_datetime`: Human-readable timestamp
- `voltage`: Battery voltage in volts
- `current`: Battery current in amps
- `soh`: State of Health percentage
- `charge_cycles`: Number of charge cycles
- `vendor`: Data vendor name
- `spv`: SPV name

**Error Responses:**

- **400 Bad Request** - Missing or invalid parameters:
  ```json
  {"detail": "registration_number is required and cannot be empty"}
  {"detail": "start_date is required and cannot be empty"}
  {"detail": "end_date is required and cannot be empty"}
  {"detail": "spv is required and cannot be empty"}
  {"detail": "vendor is required and cannot be empty"}
  {"detail": "Invalid date format. Use YYYY-MM-DD"}
  ```

- **401 Unauthorized** - Authentication failure (see Authentication section)

- **500 Internal Server Error** - Query execution failure:
  ```json
  {"detail": "Query execution failed: <error message>"}
  ```

---

## Error Responses Summary

All endpoints use standard HTTP status codes with JSON error responses.

### Status Code Reference

| Status Code | Description | When It Occurs |
|-------------|-------------|----------------|
| **200** | Success | Request processed successfully |
| **400** | Bad Request | Missing/empty required parameters or invalid date format |
| **401** | Unauthorized | Missing, invalid, or expired API key |
| **422** | Unprocessable Entity | Invalid parameter type (handled by FastAPI) |
| **500** | Internal Server Error | Query execution failure or server error |

---

### 400 Bad Request

**Scenario 1: Missing Required Parameter**

When a required query parameter is not provided in the URL.

```json
{
  "detail": [
    {
      "type": "missing",
      "loc": ["query", "registration_number"],
      "msg": "Field required",
      "input": null
    }
  ]
}
```

**Test Case Example:**
```bash
# Missing registration_number parameter
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/telemetry?start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles"
```

---

**Scenario 2: Empty Required Parameter**

When a required parameter is provided but is empty or contains only whitespace.

```json
{"detail": "registration_number is required and cannot be empty"}
```

**Possible Error Messages:**
- `"registration_number is required and cannot be empty"`
- `"start_date is required and cannot be empty"`
- `"end_date is required and cannot be empty"`
- `"spv is required and cannot be empty"`
- `"vendor is required and cannot be empty"`

**Test Case Examples:**
```bash
# Empty registration_number
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/telemetry?registration_number=&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles"

# Whitespace-only parameter
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/telemetry?registration_number=%20%20&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles"
```

---

**Scenario 3: Invalid Date Format**

When `start_date` or `end_date` is not in YYYY-MM-DD format.

```json
{"detail": "Invalid date format. Use YYYY-MM-DD"}
```

**Test Case Examples:**
```bash
# Wrong date format (DD-MM-YYYY)
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/telemetry?registration_number=MH01AB1234&start_date=27-01-2026&end_date=28-01-2026&spv=ULTRATECH&vendor=intangles"

# Invalid date
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/telemetry?registration_number=MH01AB1234&start_date=2026-13-45&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles"

# Text instead of date
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/telemetry?registration_number=MH01AB1234&start_date=invalid&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles"
```

---

### 401 Unauthorized

**Scenario 1: Missing API Key**

When `x-api-key` header is not included in the request.

```json
{"detail": "Missing API key header (x-api-key)"}
```

**Test Case Example:**
```bash
# No API key header
curl "http://localhost:9099/api/v1/telemetry?registration_number=MH01AB1234&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles"
```

---

**Scenario 2: Invalid API Key**

When the API key does not exist in the authentication database.

```json
{"detail": "Invalid API key"}
```

**Test Case Example:**
```bash
# Invalid/non-existent API key
curl -H "x-api-key: INVALID_KEY_12345" \
  "http://localhost:9099/api/v1/telemetry?registration_number=MH01AB1234&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles"
```

---

**Scenario 3: Expired API Key**

When the API key's TTL (Time To Live) has expired.

```json
{"detail": "API key has expired"}
```

**Test Case Example:**
```bash
# Use an API key with expired TTL
curl -H "x-api-key: EXPIRED_KEY" \
  "http://localhost:9099/api/v1/telemetry?registration_number=MH01AB1234&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles"
```

---

### 422 Unprocessable Entity

**Scenario: Invalid Parameter Type**

When a parameter value cannot be converted to the expected type (handled automatically by FastAPI).

```json
{
  "detail": [
    {
      "type": "int_parsing",
      "loc": ["query", "limit"],
      "msg": "Input should be a valid integer, unable to parse string as an integer",
      "input": "abc"
    }
  ]
}
```

**Test Case Examples:**
```bash
# Non-integer limit value
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/telemetry?registration_number=MH01AB1234&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles&limit=abc"

# Limit exceeds maximum (10000)
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/telemetry?registration_number=MH01AB1234&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&vendor=intangles&limit=50000"
```

---

### 500 Internal Server Error

**Scenario: Query Execution Failure**

When AWS Athena query fails or there's a database connection issue.

```json
{"detail": "Query execution failed: <specific error message>"}
```

**Possible Causes:**
- AWS credentials invalid or expired
- Athena database/table does not exist
- S3 bucket access denied
- Network connectivity issues
- SQL syntax errors (though SQL is validated)
- Athena service unavailable

**Test Case Example:**
```bash
# This would require simulating AWS failures
# Cannot be easily tested without modifying backend configuration
```

---

## Setup & Installation

### Prerequisites

- Python 3.8+
- PostgreSQL (for authentication database)
- AWS Account with Athena access
- AWS credentials with permissions to query Athena

### Installation Steps

1. **Clone the repository:**

```bash
git clone <repository-url>
cd voltrack-apis
```

2. **Install dependencies:**

```bash
pip install -r requirements.txt
```

3. **Configure environment variables:**

Create a `.env` file:

```env
# AWS Athena Configuration
AWS_REGION=us-east-1
ATHENA_DATABASE=unified
ATHENA_OUTPUT_S3=s3://your-bucket/athena-results/
ACCESS_KEY=your_aws_access_key
SECRET_KEY=your_aws_secret_key

# Authentication Database
AUTH_DB_URL=postgresql://user:password@host:port/database
```

4. **Database Setup:**

Create the authentication tables:

```sql
CREATE TABLE tmpl_api_auth (
    id SERIAL PRIMARY KEY,
    username VARCHAR(255) NOT NULL,
    access_key VARCHAR(255) UNIQUE NOT NULL,
    ttl TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
```

5. **Run the server:**

```bash
uvicorn main:app --reload --port 9099
```

6. **Access API documentation:**

- Swagger UI: `http://localhost:9099/docs`
- ReDoc: `http://localhost:9099/redoc`

---

## Architecture

### Components

1. **FastAPI Application** (`main.py`)
   - Handles HTTP requests
   - Authentication middleware integration
   - Route management

2. **API Routes** (`apis.py`)
   - Three endpoints: `/telemetry`, `/location`, `/bms`
   - Query parameter validation
   - Parallel query execution for `/telemetry`

3. **Athena Service** (`aws_s3_service.py`)
   - AWS Athena query execution
   - Result pagination handling
   - Connection pooling with singleton pattern

4. **Auth Middleware** (`api_auth_service.py`)
   - API key validation
   - TTL expiration checking
   - Database session management

### Data Flow

```
Client Request
    ↓
[Authentication Middleware]
    ↓ (validates API key)
[API Route Handler]
    ↓ (validates parameters)
[Athena Service]
    ↓ (executes SQL queries)
[AWS Athena]
    ↓ (scans S3 data)
[Response] → Client
```

---

## Performance Considerations

### Query Execution Time

- **Cold queries:** 30-60 seconds (Athena scans S3 data)
- **Cached queries:** 2-3 seconds (Athena query result cache, 24-hour TTL)
- **Parallel execution:** `/telemetry` endpoint runs both queries simultaneously

### Optimization Tips

1. **Use specific date ranges** - Smaller ranges scan less data
2. **Limit result sets** - Use the `limit` parameter appropriately
3. **Partition tables** - Ensure Athena tables are partitioned by date
4. **Cache results** - Implement application-level caching for frequently accessed data
5. **Same query = cached** - Athena caches identical queries for 24 hours

### Rate Limiting

Currently no rate limiting is implemented. Consider adding:
- Redis-based rate limiting
- Per-API-key quotas
- Concurrent request limits

---

## Timezone Handling

- **Location queries:** Use `Asia/Kolkata` timezone for timestamps
- **BMS queries:** Use UTC timezone
- **Response times:** Unix timestamps in milliseconds

---

## Development

### Running Tests

```bash
pytest tests/
```

### Test Cases Checklist

For each endpoint (`/telemetry`, `/location`, `/bms`), test the following scenarios:

#### Success Cases (200 OK)
- [ ] Valid request with all required parameters
- [ ] Valid request with optional `limit` parameter
- [ ] Valid request with `limit=10000` (maximum allowed)
- [ ] Valid request with case-insensitive vendor name
- [ ] Valid date range spanning multiple days
- [ ] Valid single-day date range (start_date == end_date)

#### Parameter Validation (400 Bad Request)
- [ ] Missing `registration_number` parameter
- [ ] Empty `registration_number` parameter
- [ ] Whitespace-only `registration_number` parameter
- [ ] Missing `start_date` parameter
- [ ] Empty `start_date` parameter
- [ ] Missing `end_date` parameter
- [ ] Empty `end_date` parameter
- [ ] Missing `spv` parameter
- [ ] Empty `spv` parameter
- [ ] Missing `vendor` parameter
- [ ] Empty `vendor` parameter
- [ ] Invalid `start_date` format (DD-MM-YYYY)
- [ ] Invalid `end_date` format (MM/DD/YYYY)
- [ ] Invalid date value (e.g., 2026-13-45)
- [ ] Non-date string for start_date (e.g., "invalid")

#### Parameter Type Validation (422 Unprocessable Entity)
- [ ] Non-integer `limit` value (e.g., "abc")
- [ ] Negative `limit` value
- [ ] `limit` exceeds maximum (e.g., 50000)

#### Authentication (401 Unauthorized)
- [ ] Request without `x-api-key` header
- [ ] Request with invalid/non-existent API key
- [ ] Request with expired API key (TTL exceeded)
- [ ] Request with empty API key header

#### Server Errors (500 Internal Server Error)
- [ ] AWS credentials invalid/expired
- [ ] Athena database unavailable
- [ ] Network connectivity issues (mock)

#### Edge Cases
- [ ] Very long registration number (1000+ characters)
- [ ] Special characters in registration number
- [ ] SQL injection attempts in parameters
- [ ] Date range in far future
- [ ] Date range in far past
- [ ] `limit=0`
- [ ] `limit=1`

### Code Structure

```
voltrack-apis/
├── main.py                 # FastAPI application
├── apis.py                 # API route handlers
├── aws_s3_service.py       # Athena service
├── api_auth_service.py     # Authentication middleware
├── .env                    # Environment variables
├── requirements.txt        # Python dependencies
└── README.md              # This file
```

### Adding New Endpoints

1. Define route in `apis.py`
2. Add query logic using `AthenaService`
3. Update this documentation
4. Test with valid API key

---

## Security Best Practices

1. **Never commit `.env` file** - Contains sensitive credentials
2. **Rotate API keys regularly** - Set appropriate TTL values
3. **Use HTTPS in production** - Encrypt API key transmission
4. **Monitor API usage** - Track suspicious patterns
5. **Validate all inputs** - Prevent SQL injection
6. **Use prepared statements** - Currently using parameterized queries

---

## Support & Contact

For issues, questions, or feature requests:
- Create an issue in the repository
- Contact: [Your contact information]

---

## License

[Your License Information]

---

## Changelog

### Version 1.0.1 (2026-01-30)
- Added comprehensive parameter validation
- Empty parameter detection for all required fields
- Improved error messages with specific field names
- Updated documentation with complete status code reference
- Added test case examples for all error scenarios

### Version 1.0.0 (2026-01-29)
- Initial release
- Three endpoints: `/telemetry`, `/location`, `/bms`
- API key authentication
- AWS Athena integration
- Parallel query execution
