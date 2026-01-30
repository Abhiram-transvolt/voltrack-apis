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
| `limit` | integer | No | Max records per query (default: 1000, max: 10000) |

**Example Request:**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/telemetry?registration_number=MH01AB1234&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH&limit=500"
```

**Example Response:**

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
  ```http://127.0.0.1:8889/api/v1/bms?registration_number=MH18BZ3034&start_date=2026-01-27&end_date=2026-01-28& spv=ULTRATECH&vendor=intangles```

**Example Response:**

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
| `limit` | integer | No | Max records (default: 1000, max: 10000) |

**Example Request:**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/bms?registration_number=MH01AB1234&start_date=2026-01-27&end_date=2026-01-28&spv=ULTRATECH"
```

**Example Response:**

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

---

## Error Responses

### 400 Bad Request

Invalid date format or missing required parameters.

```json
{
  "detail": "Invalid date format. Use YYYY-MM-DD"
}
```

### 401 Unauthorized

Missing or invalid API key.

```json
{
  "detail": "Missing API key header (x-api-key)"
}
```

```json
{
  "detail": "Invalid API key"
}
```

```json
{
  "detail": "API key has expired"
}
```

### 500 Internal Server Error

Query execution or server error.

```json
{
  "detail": "Query execution failed: <error message>"
}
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

### Version 1.0.0 (2026-01-29)
- Initial release
- Three endpoints: `/telemetry`, `/location`, `/bms`
- API key authentication
- AWS Athena integration
- Parallel query execution
