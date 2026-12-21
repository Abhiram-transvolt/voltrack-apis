# Voltrack APIs Documentation

Voltrack APIs - REST APIs that serve vehicle GPS location and battery (BMS) telemetry data.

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

Validated keys are cached in Redis for one hour (`AUTH_CACHE_TTL_SECONDS`), so a
key is read from Postgres at most once per hour rather than once per request. A
cached entry never outlives the key's own `ttl`.

Because of this cache, revoking a key or changing its rate limit takes effect
within one hour. To apply a change immediately, delete the cached entry:

```python
import rate_limit_service
await rate_limit_service.invalidate_auth(api_key)
```

If Redis is unavailable, authentication falls back to Postgres and continues to
work normally.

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

Get GPS location data for a vehicle with **cursor-based pagination** for efficient data retrieval.

**Endpoint:** `GET /api/v1/location`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `registration_number` | string | Yes | Vehicle registration number |
| `vendor` | string | Yes | Data vendor name |
| `spv` | string | Yes | SPV name |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `cursor` | integer | No | Pagination cursor (gps_time from previous response) |
| `limit` | integer | No | Max records (default: 1000, max: 5000) |

**Example Request (First Page):**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/location?registration_number=MH01AB1234&vendor=intangles&spv=ULTRATECH&start_date=2026-01-27&end_date=2026-01-28&limit=1000"
```

**Example Request (Next Page):**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/location?registration_number=MH01AB1234&vendor=intangles&spv=ULTRATECH&start_date=2026-01-27&end_date=2026-01-28&cursor=1738022400000&limit=1000"
```

**Success Response (200 OK):**

```json
{
  "registration_number": "MH01AB1234",
  "start_date": "2026-01-27",
  "end_date": "2026-01-28",
  "count": 1000,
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
  "pagination": {
    "has_more": true,
    "next_cursor": 1738018800000,
    "limit": 1000
  }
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

**Pagination Fields:**

- `has_more`: Boolean indicating if more data is available
- `next_cursor`: The gps_time value to use for fetching the next page (pass as `cursor` parameter)
- `limit`: Number of records requested

**How Pagination Works:**

1. **First request**: Don't include `cursor` parameter
2. **Response**: Check `pagination.has_more`
3. **Next request**: If `has_more` is `true`, use `pagination.next_cursor` as the `cursor` parameter
4. **Repeat**: Continue until `has_more` is `false`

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

Get Battery Management System data for a vehicle with **cursor-based pagination** for efficient data retrieval.

**Endpoint:** `GET /api/v1/bms`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `registration_number` | string | Yes | Vehicle registration number |
| `vendor` | string | Yes | Data vendor name |
| `spv` | string | Yes | SPV name |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `cursor` | integer | No | Pagination cursor (gps_time from previous response) |
| `limit` | integer | No | Max records (default: 1000, max: 5000) |

**Example Request (First Page):**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/bms?registration_number=MH01AB1234&vendor=intangles&spv=ULTRATECH&start_date=2026-01-27&end_date=2026-01-28&limit=1000"
```

**Example Request (Next Page):**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/bms?registration_number=MH01AB1234&vendor=intangles&spv=ULTRATECH&start_date=2026-01-27&end_date=2026-01-28&cursor=1738022400000&limit=1000"
```

**Success Response (200 OK):**

```json
{
  "registration_number": "MH01AB1234",
  "start_date": "2026-01-27",
  "end_date": "2026-01-28",
  "count": 1000,
  "data": [
    {
      "registration_number": "MH01AB1234",
      "gps_time": "1738022400000",
      "event_datetime": "2026-01-27 12:00:00",
      "voltage": "48.5",
      "current": "12.3",
      "soc": "85.5",
      "spv": "ULTRATECH",
      "soh": "95.2",
      "vendor": "intangles",
      "charge_cycles": "150",
      "charger_gun_detected_2": "0"
    }
  ],
  "pagination": {
    "has_more": true,
    "next_cursor": 1738018800000,
    "limit": 1000
  }
}
```

**BMS Fields:**

- `registration_number`: Vehicle registration
- `gps_time`: Unix timestamp in milliseconds
- `event_datetime`: Human-readable timestamp
- `voltage`: Battery voltage in volts
- `current`: Battery current in amps
- `soc`: State of Charge percentage
- `soh`: State of Health percentage
- `charge_cycles`: Number of charge cycles
- `charger_gun_detected_2`: Charger connection status
- `vendor`: Data vendor name
- `spv`: SPV name

**Pagination**: Same as Location endpoint (see above)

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

### 4. MCU Data Only

Get Motor Control Unit data for a vehicle with **cursor-based pagination** for efficient data retrieval.

**Endpoint:** `GET /api/v1/mcu`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `registration_number` | string | Yes | Vehicle registration number |
| `vendor` | string | Yes | Data vendor name |
| `spv` | string | Yes | SPV name |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `cursor` | integer | No | Pagination cursor (gps_time from previous response) |
| `limit` | integer | No | Max records (default: 5000) |

**Example Request (First Page):**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/mcu?registration_number=MH01AB1234&vendor=intangles&spv=ULTRATECH&start_date=2026-01-27&end_date=2026-01-28&limit=1000"
```

**Success Response (200 OK):**

```json
{
  "registration_number": "MH01AB1234",
  "start_date": "2026-01-27",
  "end_date": "2026-01-28",
  "count": 1000,
  "data": [
    {
      "registration_number": "MH01AB1234",
      "gps_time": "1738022400000",
      "event_datetime": "2026-01-27 12:00:00",
      "motor_speed": "2500",
      "motor_temperature": "65.5",
      "mcu_temperature": "45.2",
      "mcu_high_power_voltage": "48.5",
      "vendor": "intangles",
      "spv": "ULTRATECH"
    }
  ],
  "pagination": {
    "has_more": true,
    "next_cursor": 1738018800000,
    "limit": 1000
  }
}
```

**MCU Fields:**

- `motor_speed`: Motor RPM
- `motor_temperature`: Motor temperature in °C
- `mcu_temperature`: MCU controller temperature
- `mcu_high_power_voltage`: High power bus voltage
- `mcu_high_power_current`: High power bus current
- `actual_motor_torque`: Actual motor torque
- `total_vehicle_distance`: Total distance traveled

**Pagination**: Same as Location/BMS endpoints

---

### 5. VCU Data Only

Get Vehicle Control Unit data for a vehicle with **cursor-based pagination** for efficient data retrieval.

**Endpoint:** `GET /api/v1/vcu`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `registration_number` | string | Yes | Vehicle registration number |
| `vendor` | string | Yes | Data vendor name |
| `spv` | string | Yes | SPV name |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `cursor` | integer | No | Pagination cursor (gps_time from previous response) |
| `limit` | integer | No | Max records (default: 5000) |

**Example Request (First Page):**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/vcu?registration_number=MH01AB1234&vendor=intangles&spv=ULTRATECH&start_date=2026-01-27&end_date=2026-01-28&limit=1000"
```

**Success Response (200 OK):**

```json
{
  "registration_number": "MH01AB1234",
  "start_date": "2026-01-27",
  "end_date": "2026-01-28",
  "count": 1000,
  "data": [
    {
      "registration_number": "MH01AB1234",
      "gps_time": "1738022400000",
      "event_datetime": "2026-01-27 12:00:00",
      "total_traction_energy": "125.5",
      "total_regeneration_energy": "15.2",
      "distance_to_empty": "85",
      "today_kms": "45.6",
      "ignition_sense": "1",
      "vendor": "intangles",
      "spv": "ULTRATECH"
    }
  ],
  "pagination": {
    "has_more": true,
    "next_cursor": 1738018800000,
    "limit": 1000
  }
}
```

**VCU Fields:**

- `total_traction_energy`: Total energy consumed for traction
- `total_regeneration_energy`: Total energy recovered
- `distance_to_empty`: Estimated range remaining
- `today_kms`: Distance traveled today
- `today_movement_time`: Movement time today
- `ignition_sense`: Ignition status (0/1)
- `accelerator_pedal_position`: Accelerator position %
- `brake_pedal_position`: Brake position %

**Pagination**: Same as Location/BMS endpoints

---

### 6. Batch Export - Location Data

Export all location data for a vendor (all vehicles) to S3 in Parquet format. Ideal for bulk data exports and offline analysis.

**Endpoint:** `POST /api/v1/batch/location/export`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `vendor` | string | Yes | Data vendor name |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `spv` | string | No | SPV name (optional - exports all SPVs if omitted) |

**Example Request (Specific SPV):**

```bash
curl -X POST -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/location/export?vendor=intangles&spv=ULTRATECH&start_date=2026-01-01&end_date=2026-01-31"
```

**Example Request (All SPVs):**

```bash
curl -X POST -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/location/export?vendor=intangles&start_date=2026-01-01&end_date=2026-01-31"
```

**Success Response (200 OK):**

```json
{
  "job_id": "abc-123-xyz-456",
  "status": "RUNNING",
  "message": "Export started. Use /batch/status/{job_id} to check progress."
}
```

---

### 7. Batch Export - BMS Data

Export all BMS data for a vendor (all vehicles) to S3 in Parquet format.

**Endpoint:** `POST /api/v1/batch/bms/export`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `vendor` | string | Yes | Data vendor name |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `spv` | string | No | SPV name (optional - exports all SPVs if omitted) |

**Example Request (Specific SPV):**

```bash
curl -X POST -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/bms/export?vendor=intangles&spv=ULTRATECH&start_date=2026-01-01&end_date=2026-01-31"
```

**Example Request (All SPVs):**

```bash
curl -X POST -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/bms/export?vendor=intangles&start_date=2026-01-01&end_date=2026-01-31"
```

**Success Response:** Same as location export

---

### 8. Batch Export - MCU Data

Export all MCU data for a vendor (all vehicles) to S3 in Parquet format.

**Endpoint:** `POST /api/v1/batch/mcu/export`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `vendor` | string | Yes | Data vendor name |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `spv` | string | No | SPV name (optional - exports all SPVs if omitted) |

**Example Request (Specific SPV):**

```bash
curl -X POST -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/mcu/export?vendor=intangles&spv=ULTRATECH&start_date=2026-01-01&end_date=2026-01-31"
```

**Example Request (All SPVs):**

```bash
curl -X POST -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/mcu/export?vendor=intangles&start_date=2026-01-01&end_date=2026-01-31"
```

**Success Response:** Same as location export

---

### 9. Batch Export - VCU Data

Export all VCU data for a vendor (all vehicles) to S3 in Parquet format.

**Endpoint:** `POST /api/v1/batch/vcu/export`

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `vendor` | string | Yes | Data vendor name |
| `start_date` | string | Yes | Start date (YYYY-MM-DD) |
| `end_date` | string | Yes | End date (YYYY-MM-DD) |
| `spv` | string | No | SPV name (optional - exports all SPVs if omitted) |

**Example Request (Specific SPV):**

```bash
curl -X POST -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/vcu/export?vendor=intangles&spv=ULTRATECH&start_date=2026-01-01&end_date=2026-01-31"
```

**Example Request (All SPVs):**

```bash
curl -X POST -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/vcu/export?vendor=intangles&start_date=2026-01-01&end_date=2026-01-31"
```

**Success Response:** Same as location export

---

### 10. Check Batch Export Status

Check the status of a batch export job and get download URLs when complete.

**Endpoint:** `GET /api/v1/batch/status/{job_id}`

**Example Request:**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/status/abc-123-xyz-456"
```

**Response (Running):**

```json
{
  "job_id": "abc-123-xyz-456",
  "status": "RUNNING",
  "message": "Export in progress. Please check again in a few moments."
}
```

**Response (Completed - 200 OK):**

```json
{
  "job_id": "abc-123-xyz-456",
  "status": "SUCCEEDED",
  "type": "location",
  "vendor": "intangles",
  "spv": "ULTRATECH",
  "start_date": "2026-01-01",
  "end_date": "2026-01-31",
  "s3_path": "s3://bucket/batch_exports/location/intangles/ULTRATECH/abc-123-xyz-456/",
  "download_urls": [
    {
      "file": "data_part_0_abc123.parquet",
      "size_bytes": 5196548,
      "download_url": "https://presigned-s3-url-here..."
    }
  ],
  "expires_in": "1 hour"
}
```

**Response (Failed):**

```json
{
  "job_id": "abc-123-xyz-456",
  "status": "FAILED",
  "error": "Query execution failed: <error message>"
}
```

---

### 11. Get Fresh Download URLs

Get fresh presigned download URLs for a completed export (if URLs expired).

**Endpoint:** `GET /api/v1/batch/download/{job_id}`

**Example Request:**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/download/abc-123-xyz-456"
```

**Success Response (200 OK):**

```json
{
  "job_id": "abc-123-xyz-456",
  "files_count": 13,
  "total_size_mb": 67.45,
  "files": [
    {
      "file": "data_part_0.parquet",
      "size_bytes": 5196548,
      "size_mb": 4.95,
      "download_url": "https://presigned-s3-url-here..."
    }
  ],
  "expires_in": "1 hour"
}
```

---

### 12. List All Batch Jobs

List all batch export jobs.

**Endpoint:** `GET /api/v1/batch/jobs`

**Example Request:**

```bash
curl -H "x-api-key: YOUR_API_KEY" \
  "http://localhost:9099/api/v1/batch/jobs"
```

**Success Response (200 OK):**

```json
{
  "jobs": [
    {
      "job_id": "abc-123",
      "type": "location",
      "vendor": "intangles",
      "spv": "ULTRATECH",
      "start_date": "2026-01-01",
      "end_date": "2026-01-31",
      "status": "SUCCEEDED",
      "created_at": "2026-02-03T10:30:00Z"
    }
  ],
  "total": 1
}
```

---

## Batch Export Guide

### When to Use Batch Export vs Pagination

| Feature | Pagination (Location/BMS/MCU/VCU) | Batch Export |
|---------|-----------------------------------|--------------|
| **Use Case** | Single vehicle, real-time | All vehicles, bulk data |
| **Max Records** | ~50K (with multiple pages) | Unlimited |
| **Response Time** | Instant per page | 1-5 minutes total |
| **Format** | JSON | Parquet (compressed) |
| **File Size** | Large | 5-10x smaller |
| **Timeout Risk** | None (paginated) | None (async) |
| **Best For** | UI/Dashboard/API clients | Analytics/Backup/Data Science |

### Batch Export Workflow

1. **Start Export**: `POST /batch/{type}/export` (where type = location, bms, mcu, or vcu)
2. **Get Job ID**: Response contains `job_id`
3. **Poll Status**: `GET /batch/status/{job_id}` every 5-10 seconds
4. **Download Files**: When status is `SUCCEEDED`, download from `download_urls`
5. **Read Data**: Use Pandas/PyArrow to read Parquet files

### Working with Parquet Files

**Download with curl:**
```bash
curl -o data.parquet "https://presigned-url..."
```

**Read with Python (Pandas):**
```python
import pandas as pd

# Single file
df = pd.read_parquet('data.parquet')

# Multiple files
import glob
files = glob.glob('*.parquet')
dfs = [pd.read_parquet(f) for f in files]
combined = pd.concat(dfs, ignore_index=True)

# Save as CSV (if needed)
combined.to_csv('data.csv', index=False)
```

**Read with Python (PyArrow):**
```python
import pyarrow.parquet as pq

table = pq.read_table('data.parquet')
df = table.to_pandas()
```

### Benefits of Parquet Format

- ✅ **5-10x compression** vs JSON/CSV
- ✅ **Columnar storage** - faster analytics
- ✅ **Schema included** - self-describing format
- ✅ **Compatible** with Pandas, Spark, Tableau, etc.
- ✅ **Type-safe** - preserves data types

---

##```json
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
| **403** | Forbidden | Token suspended: its `rate_limit` is set to `0` |
| **429** | Too Many Requests | Per-user rate limit exceeded for the current minute |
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
## Changelog

### Version 1.1.0 (2026-02-03)
- **NEW**: Cursor-based pagination for `/location` and `/bms` endpoints
- **NEW**: Batch export endpoints for bulk data extraction to S3
  - `POST /batch/location/export` - Export all location data
  - `POST /batch/bms/export` - Export all BMS data
  - `GET /batch/status/{job_id}` - Check export status
  - `GET /batch/download/{job_id}` - Get fresh download URLs
  - `GET /batch/jobs` - List all export jobs
- **CHANGED**: `/location` and `/bms` endpoints now require `registration_number`, `vendor`, `spv`
- **CHANGED**: Maximum limit reduced to 5000 for paginated endpoints
- **CHANGED**: Batch export `spv` parameter is now optional (exports all SPVs if omitted)
- **IMPROVED**: S3 export in Parquet format (5-10x compression)
- **IMPROVED**: Time conversion utilities for IST to epoch milliseconds
- Added column definitions in separate module for maintainability
- Added comprehensive test suite for batch exports

### Version 1.0.1 (2026-01-30)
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
VOLTRACK_PROD_DB_URL=postgresql://user:password@host:port/database

# Redis (auth cache + rate limiting)
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=1
REDIS_PASSWORD=

# Rate limiting
RATE_LIMIT_ENABLED=true
RATE_LIMIT_DEFAULT_PER_MIN=60
RATE_LIMIT_FAIL_OPEN=true
AUTH_CACHE_TTL_SECONDS=3600
```

Redis is required for rate limiting. `docker-compose.yml` and the Helm chart
already run one; for a local checkout, `docker run -p 6379:6379 redis:7-alpine`
is enough. The API starts and serves normally without it, falling back to
Postgres for authentication and skipping the throttle.

4. **Database Setup:**

Create the authentication tables:

```sql
CREATE TABLE tmpl_api_auth (
    id SERIAL PRIMARY KEY,
    username VARCHAR(255) NOT NULL,
    access_key VARCHAR(255) UNIQUE NOT NULL,
    ttl TIMESTAMP WITH TIME ZONE,
    rate_limit INTEGER,                 -- requests per minute, NULL uses the default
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

### Retention: Partitioning and Rollup

`tmpl_api_usage_log` is RANGE partitioned by UTC day. Two standalone scripts
keep it bounded, run nightly as Kubernetes CronJobs
(`helm/templates/usage-rollup-cronjob.yaml`,
`helm/templates/partition-maintenance-cronjob.yaml`):

**`usage_rollup.py`** summarizes one UTC day into `tmpl_api_usage_summary`
(per user, per endpoint) and records completion in
`tmpl_api_usage_rollup_log` — including days with zero traffic, which
correctly produce zero summary rows and must not look like a rollup that
never ran.

```bash
python usage_rollup.py                     # yesterday (UTC)
python usage_rollup.py --date 2026-08-19
python usage_rollup.py --since 2026-08-10 --until 2026-08-19   # backfill
```

Idempotent (`ON CONFLICT` upsert), and self-checking: every run reconciles
`SUM(request_count)` in the summary against the source log's row count for
that day and exits non-zero on a mismatch, rather than silently trusting a
wrong aggregate.

**`partition_maintenance.py`** creates partitions ahead of need (default 14
days — a missed run for two weeks straight still can't cause a write
failure) and drops partitions past retention (default 15 days) — but **only**
for a day `tmpl_api_usage_rollup_log` confirms was rolled up. A day with no
completion record is refused with a warning naming exactly which command to
run first, never silently dropped.

```bash
python partition_maintenance.py                    # ensure + drop, defaults
python partition_maintenance.py --dry-run           # log what would happen, change nothing
python partition_maintenance.py --retain-days 30
```

Verified live against the actual database: seeded synthetic log rows,
confirmed the rollup's aggregates match exactly (including that 401s with no
resolved user are correctly excluded, since `tmpl_api_usage_summary.user_id`
is `NOT NULL`), then confirmed retention refuses to drop an unrolled-up day
and only drops one it has confirmed.

---

### API Usage Logging

Every request is recorded in `tmpl_api_usage_log`, without a database write on
the request path.

**Timing breakdown (optional columns)**

Besides `duration_ms`, each row can carry `auth_ms` (API-key lookup), `db_ms`
(Postgres query time in the route handler), `athena_ms` (Athena query time) and
`response_bytes` (from `Content-Length`, `NULL` for streamed bodies). What is
left of `duration_ms` is application code. The admin panel's performance page
(`/admin/performance/`) shows this as "Where the time goes".

The columns are added by `sql/001_usage_log_timing_columns.sql` (additive,
nullable). The API checks for them at startup and only writes them when all four
exist, so the script can be applied before or after a deploy; restart the API
afterwards. `/health` reports `usage_log.timing_columns`. Timing is collected by
`request_timing.py`. Query time is summed across threads, so parallel queries can
add up to more than `duration_ms`.

**How it stays off the hot path**

The middleware calls `usage_log_service.record()`, which drops a row onto a
bounded in-memory queue and returns. Measured cost: **~1.2 us median** per
request. A single background task drains the queue and writes batched
multi-row INSERTs from a worker thread, using its own small connection pool so
log writes never compete with authentication for connections.

`record()` never awaits, never blocks and never raises. If the queue fills, rows
are dropped and counted rather than applying backpressure to live traffic. The
queue is flushed on shutdown, so a rolling deploy does not lose the last batch;
a hard kill loses at most one unflushed batch.

**What is recorded**

Every outcome, including refusals: `200`, `401` (with `NULL user_id`), `403`,
`429`, and `5xx`. Who is being refused is the most useful part of the dataset.
Excluded paths (`/`, `/health`, `/docs`, ...) are not logged.

`endpoint` is the matched route **template**, never the substituted URL:

```
GET /api/v1/vehicle/MH12AB1234   ->  endpoint = "/api/v1/vehicle/{vehicle_id}"
```

Raw paths would make endpoint cardinality unbounded, breaking the daily rollup
and dragging identifiers into long-term storage. Requests that match no route
collapse to `<unmatched>` so a scanner cannot invent endpoints without limit.

**Configuration**

| Variable | Default | Purpose |
|----------|---------|---------|
| `USAGE_LOG_ENABLED` | `true` | Kill switch |
| `USAGE_LOG_QUEUE_SIZE` | `10000` | Rows buffered before shedding |
| `USAGE_LOG_BATCH_SIZE` | `500` | Rows per INSERT |
| `USAGE_LOG_FLUSH_INTERVAL` | `2.0` | Seconds a row may wait before being written |

`/health` reports queued / written / dropped / failed counts and current queue
depth.

**Partitioning**

`tmpl_api_usage_log` is RANGE partitioned by day on IST boundaries. An INSERT
whose `requested_at` falls outside every existing partition **fails** - it is not
routed anywhere. Partitions must be created ahead of time; the app checks the
remaining runway at startup and logs an error when fewer than three days remain.

---

### Rate Limiting

Each user gets a configurable quota of requests per minute, counted in Redis and
enforced by `AuthMiddleware` before the request reaches a route handler.

**Configuring a user's limit**

The limit lives in the `rate_limit` column of `tmpl_api_auth`, so it is set per
user with a single statement. A `NULL` value falls back to
`RATE_LIMIT_DEFAULT_PER_MIN`.

```sql
ALTER TABLE tmpl_api_auth ADD COLUMN IF NOT EXISTS rate_limit INTEGER;

UPDATE tmpl_api_auth SET rate_limit = 600 WHERE username = 'internal-dashboard';
UPDATE tmpl_api_auth SET rate_limit = 30  WHERE username = 'partner-readonly';
```

Changes apply within `AUTH_CACHE_TTL_SECONDS`, or immediately after calling
`rate_limit_service.invalidate_auth(api_key)`.

**How the window works**

A fixed one-minute window, keyed on the user id so all of a user's keys share
one quota. The counter key embeds the current epoch minute and carries a 60
second TTL, so the window rolls by key expiry rather than by resetting a counter
in place. One consequence worth knowing: a caller can spend a full quota at the
end of one minute and another at the start of the next, so a short burst of up
to 2x the limit is possible across a boundary.

**Response headers**

Every response carries the caller's current standing:

```http
X-RateLimit-Limit: 60
X-RateLimit-Remaining: 57
X-RateLimit-Reset: 1787125080
```

**429 response**

```json
{
  "detail": "Rate limit exceeded. Try again shortly.",
  "limit_per_minute": 60,
  "retry_after_seconds": 24
}
```

Sent with a `Retry-After` header. Rejected requests still count toward the
quota, so a client spamming malformed requests is throttled too.

**Suspending a user**

Setting `rate_limit = 0` blocks the token entirely, without deleting it. This
returns `403 Forbidden`, not `429`, and carries no `Retry-After`: retrying will
never succeed until an administrator changes the limit.

```json
{
  "detail": "This token is not permitted to make any requests. Please contact your administrator.",
  "limit_per_minute": 0
}
```

`NULL` and `0` mean different things. `NULL` is "not configured" and falls back
to `RATE_LIMIT_DEFAULT_PER_MIN`; `0` is "allow nothing".

**Configuration**

| Variable | Default | Purpose |
|----------|---------|---------|
| `RATE_LIMIT_ENABLED` | `true` | Kill switch. When false, no Redis call is made |
| `RATE_LIMIT_DEFAULT_PER_MIN` | `60` | Applied when `rate_limit` is `NULL` |
| `RATE_LIMIT_FAIL_OPEN` | `true` | Allow (`true`) or reject (`false`) when Redis is down |
| `AUTH_CACHE_TTL_SECONDS` | `3600` | How long a validated key stays cached |
| `REDIS_HOST` / `REDIS_PORT` / `REDIS_DB` | | Connection details |
| `REDIS_PASSWORD` | empty | Optional |

**Cache invalidation beyond the admin panel**

The Django admin's save signal deletes the exact cached entry immediately —
but that only fires for changes made *through the admin*. A raw SQL edit
(pgAdmin, `psql`, a script) never touches Django's ORM, so that signal can't
see it.

`auth_change_poller.py` closes that gap: a background thread in the FastAPI
process polls `tmpl_api_auth` every `AUTH_POLL_INTERVAL_SECONDS` (default
10s), comparing a content hash of every row against what it saw last time.
Any row whose hash changed, was added, or disappeared gets its cache entry
invalidated and `authcfg:version` bumped — regardless of what wrote the
change or which column it touched.

This polls rather than using Postgres `LISTEN`/`NOTIFY`: the database
connection goes through PgBouncer, and `NOTIFY` delivery does not survive
PgBouncer's connection pooling across separate client sessions (confirmed
directly — a self-notify on one connection worked, a notify triggered from a
second connection was never received). Polling has no such requirement, at
the cost of latency bounded by the poll interval rather than being instant.

`/health` reports the poller's state under `auth_change_poller` (alive,
poll count, changes detected, errors).

**Redis keys**

| Key | TTL | Holds |
|-----|-----|-------|
| `auth:key:{sha256}` | 1 hour | Cached auth record, including `rate_limit` |
| `auth:key:{sha256}:invalid` | 60s | Negative cache for unknown keys |
| `ratelimit:{user_id}:{epoch_minute}` | 60s | Requests used in the current minute |

The API key is hashed before it becomes part of a key name, so raw credentials
never appear in `MONITOR`, `SLOWLOG`, or a keyspace dump.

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

### Version 1.2.0 (2026-02-03)
- **NEW**: MCU (Motor Control Unit) endpoints
  - `GET /api/v1/mcu` - Get MCU data with cursor pagination
  - `POST /batch/mcu/export` - Batch export MCU data to S3
- **NEW**: VCU (Vehicle Control Unit) endpoints
  - `GET /api/v1/vcu` - Get VCU data with cursor pagination
  - `POST /batch/vcu/export` - Batch export VCU data to S3
- **IMPROVED**: Complete vehicle telemetry coverage (Location, BMS, MCU, VCU)
- **NOTE**: VCU data queries from `unified.vcu_core` table

### Version 1.1.0 (2026-02-03)
- **NEW**: Cursor-based pagination for `/location` and `/bms` endpoints
- **NEW**: Batch export endpoints for bulk data extraction to S3
  - `POST /batch/location/export` - Export all location data
  - `POST /batch/bms/export` - Export all BMS data
  - `GET /batch/status/{job_id}` - Check export status
  - `GET /batch/download/{job_id}` - Get fresh download URLs
  - `GET /batch/jobs` - List all export jobs
- **CHANGED**: `/location` and `/bms` endpoints now require `registration_number`, `vendor`, `spv`
- **CHANGED**: Maximum limit reduced to 5000 for paginated endpoints
- **CHANGED**: Batch export `spv` parameter is now optional (exports all SPVs if omitted)
- **IMPROVED**: S3 export in Parquet format (5-10x compression)
- **IMPROVED**: Time conversion utilities for IST to epoch milliseconds
- Added column definitions in separate module for maintainability
- Added comprehensive test suite for batch exports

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
