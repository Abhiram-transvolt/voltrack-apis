# Battery Passport APIs

Read and write battery passport records (the `battery_master` table): one record per vehicle registration number, holding battery pack serials, specifications and EU Battery Regulation passport data.

**Base URL:** `http://<server>:<port>/api/v1`
**Interactive docs:** `http://<server>:<port>/docs` (section "Battery Passport")

| # | Method | Path | Purpose |
|---|---|---|---|
| 1 | GET | `/battery-passport` | List / search records (paged) |
| 2 | GET | `/battery-passport/{registration_number}` | Get one record |
| 3 | POST | `/battery-passport` | Create one record |
| 4 | PATCH | `/battery-passport/{registration_number}` | Update some fields of one record |
| 5 | POST | `/battery-passport/bulk` | Create-or-update up to 500 records at once |

There is no DELETE endpoint.

---

## Authentication

Every request needs your API key in a header:

```http
x-api-key: YOUR_API_KEY
```

| Status | Meaning |
|---|---|
| 401 | Key missing, invalid or expired |
| 403 | Your key is not allowed to call this endpoint |
| 429 | Rate limit exceeded. Wait for the `Retry-After` header (seconds) |

Successful responses carry `X-RateLimit-*` headers.

---

## Conventions

- **Format:** JSON in and out. Send `Content-Type: application/json` on POST and PATCH.
- **Registration number:** exactly the full vehicle plate, e.g. `MH12AB1234`. It is trimmed and upper-cased for you (`mh12ab1234` works). Partial plates return 400.
- **Blank strings** (`""` or spaces only) are stored as `null`. Text values are trimmed.
- **Decimals** are accepted as numbers or strings (`250.5` or `"250.5"`) and returned as JSON numbers. They must fit the digit limits in the field reference, otherwise 422.
- **Dates** are `YYYY-MM-DD`. **Timestamps** (`created_at`, `updated_at`) are ISO 8601 with the +05:30 (IST) offset.
- **Unknown fields are rejected** with 422, so typos in field names never get silently ignored.
- **`registration_number` cannot be changed** after creation, and `id`, `created_at`, `updated_at` are set by the server and cannot be sent.

### Fields you can send (all optional unless noted)

Full list with limits is in the [Field reference](#field-reference).

### Defaults applied on create

| Field | Default if omitted |
|---|---|
| `status` | `INSTALLED` |
| `battery_passport_id` | A generated UUID (this column is required and unique in the database) |
| The 8 JSON list fields | `[]` |
| Everything else | `null` |

Sending `null` for `status`, `battery_passport_id` or a JSON list field is treated as "not provided" (the database does not allow null there).

---

## 1. List / search records

`GET /battery-passport`

Returns records newest-updated first.

### Query parameters

| Parameter | Type | Match | Description |
|---|---|---|---|
| `registration_number` | string | exact | Full plate |
| `chassis_no` | string (2-100) | exact | |
| `battery_serial` | string (2-100) | exact | Matches battery pack A, B **or** C serial |
| `battery_passport_id` | string | exact | |
| `depot` | string (2-100) | contains, case-insensitive | |
| `model` | string (2-100) | contains, case-insensitive | |
| `manufacturer` | string (2-150) | contains, case-insensitive | |
| `chemistry` | string (2-50) | contains, case-insensitive | e.g. `LFP` |
| `status` | enum | exact | `AVAILABLE`, `INSTALLED`, `IN_SERVICE`, `RETIRED`, `RECYCLED` |
| `battery_category` | enum | exact | `LMT`, `EV`, `INDUSTRIAL`, `STATIONARY_BESS` |
| `updated_after` | ISO timestamp | | Only records changed after this time. Without a timezone, IST is assumed. Use it for incremental sync |
| `view` | `summary` \| `full` | | Default `full`. `summary` returns fewer columns and is faster |
| `limit` | int 1-1000 | | Default 100 |
| `offset` | int >= 0 | | Default 0 |

Filters combine with AND.

`summary` view returns: `id`, `registration_number`, `chassis_no`, `model`, `depot`, `manufacturer`, `chemistry`, `status`, `battery_category`, `battery_passport_id`, `battery_pack_a`, `battery_pack_b`, `battery_pack_c`, `nominal_energy_kwh`, `updated_at`.

### Example

```bash
curl -H "x-api-key: $KEY" \
  "http://localhost:9099/api/v1/battery-passport?depot=VECV&status=INSTALLED&view=summary&limit=2"
```

### Response `200`

```json
{
  "data": [
    {
      "id": 744,
      "registration_number": "MP04YQ0197",
      "chassis_no": "MC2V2HRT0RHC00002",
      "model": "VECV-9M-AC",
      "depot": "VECV",
      "manufacturer": null,
      "chemistry": null,
      "status": "INSTALLED",
      "battery_category": null,
      "battery_passport_id": "dda09f39-f914-45c3-948e-1cff599980d9",
      "battery_pack_a": "V50601",
      "battery_pack_b": "V50603",
      "battery_pack_c": "N/A",
      "nominal_energy_kwh": null,
      "updated_at": "2026-03-10T16:54:25.968765+05:30"
    }
  ],
  "count": 1,
  "total": 120,
  "limit": 2,
  "offset": 0,
  "duration_sec": 0.097
}
```

`count` is the number of rows in this page, `total` is the number matching your filters across all pages.

### Paging through everything

```python
import requests
offset = 0
while True:
    r = requests.get(URL, headers=H, params={"view": "summary", "limit": 1000, "offset": offset}).json()
    handle(r["data"])
    offset += r["count"]
    if offset >= r["total"] or r["count"] == 0:
        break
```

### Errors

| Status | When |
|---|---|
| 400 | `registration_number` is not a full valid plate |
| 422 | Bad enum value, `limit` outside 1-1000, negative `offset`, string shorter than its minimum, bad timestamp |
| 500 | Server error |

---

## 2. Get one record

`GET /battery-passport/{registration_number}`

```bash
curl -H "x-api-key: $KEY" http://localhost:9099/api/v1/battery-passport/MH12AB1234
```

### Response `200`

All fields of the record (see [Field reference](#field-reference)), wrapped in `data`:

```json
{
  "data": {
    "id": 766,
    "registration_number": "MH12AB1234",
    "chassis_no": "CH123",
    "battery_pack_a": null,
    "model": "TEST-MODEL",
    "depot": "TEST",
    "manufacturer": "TestCo",
    "chemistry": "LFP",
    "manufacturing_date": "2026-01-15",
    "nominal_voltage_v": 537.6,
    "nominal_energy_kwh": 250.5,
    "status": "AVAILABLE",
    "battery_passport_id": "b3788d63-ee4c-4a6c-997f-1a57e2e53431",
    "battery_category": "EV",
    "component_materials_name": ["Lithium", "Iron"],
    "hazardous_substances_name": ["Lead"],
    "expected_cycle_life": 3000,
    "created_at": "2026-10-16T11:24:43.904126+05:30",
    "updated_at": "2026-10-16T11:24:43.904126+05:30"
  }
}
```

(Abbreviated; the real response includes every column, `null` where empty.)

### Errors

| Status | When |
|---|---|
| 400 | Registration number is not a full valid plate |
| 404 | No record for that registration number |

---

## 3. Create a record

`POST /battery-passport`

`registration_number` is **required**; everything else is optional.

```bash
curl -X POST -H "x-api-key: $KEY" -H "content-type: application/json" \
  http://localhost:9099/api/v1/battery-passport -d '{
    "registration_number": "MH12AB1234",
    "chassis_no": "CH123",
    "model": "VECV-9M-AC",
    "depot": "VECV",
    "manufacturer": "TestCo",
    "chemistry": "LFP",
    "manufacturing_date": "2026-01-15",
    "nominal_voltage_v": 537.6,
    "nominal_energy_kwh": 250.5,
    "battery_category": "EV",
    "component_materials_name": ["Lithium", "Iron"],
    "hazardous_substances_name": ["Lead"],
    "expected_cycle_life": 3000
  }'
```

### Response `201`

The created record, in the same shape as endpoint 2 (`{"data": {...}}`), including the generated `id` and `battery_passport_id`.

### Errors

| Status | When |
|---|---|
| 400 | Registration number is not a full valid plate |
| 409 | A record with this registration number already exists, or the `battery_passport_id` you sent is used by another record. The `detail` text says which |
| 422 | `registration_number` missing, unknown field, wrong type, value too long, too many digits/decimals, bad enum or date, a JSON list field that isn't a list |

---

## 4. Update a record

`PATCH /battery-passport/{registration_number}`

Send only the fields you want to change. Everything you leave out stays as it is.

- To **clear** a field, send it as `null` (not allowed for `status`, `battery_passport_id` and the JSON list fields; to empty a list send `[]`).
- `registration_number` cannot be sent in the body.
- `updated_at` is refreshed automatically.

```bash
curl -X PATCH -H "x-api-key: $KEY" -H "content-type: application/json" \
  http://localhost:9099/api/v1/battery-passport/MH12AB1234 \
  -d '{"status": "IN_SERVICE", "depot": "PUNE", "chemistry": null}'
```

### Response `200`

The full updated record (`{"data": {...}}`).

### Errors

| Status | When |
|---|---|
| 400 | Invalid registration number in the URL, or the body has nothing to update (empty, or only nulls for non-nullable fields) |
| 404 | No record for that registration number |
| 409 | `battery_passport_id` is already used by another record |
| 422 | Same field validation errors as create, or `registration_number` in the body |

---

## 5. Bulk create-or-update

`POST /battery-passport/bulk`

Upserts up to **500** records in one request and one database transaction, which is much faster than calling endpoint 3 or 4 in a loop. Records are matched on `registration_number`:

- **Not in the database:** created, with the same defaults as endpoint 3.
- **Already in the database:** updated, but **only the fields present in that item**. Fields you omit are left untouched (including `status`, `battery_passport_id` and the JSON lists).

It is **all or nothing**: if anything fails, nothing is saved.

```bash
curl -X POST -H "x-api-key: $KEY" -H "content-type: application/json" \
  http://localhost:9099/api/v1/battery-passport/bulk -d '{
    "items": [
      {"registration_number": "MH12AB1234", "depot": "PUNE", "status": "IN_SERVICE"},
      {"registration_number": "MH12AB1235", "model": "VECV-9M-AC", "chemistry": "LFP",
       "hazardous_substances_name": ["Cd"]}
    ]
  }'
```

Each item takes the same fields as endpoint 3.

### Response `200`

```json
{ "processed": 2, "duration_sec": 0.175 }
```

The response does not say which items were created and which were updated. Use endpoint 1 with `updated_after` if you need to read them back.

### Errors

| Status | When |
|---|---|
| 400 | The same registration number appears more than once in `items` (ambiguous which should win) |
| 409 | A supplied `battery_passport_id` is already used by another record |
| 422 | `items` empty or over 500, or any one item fails validation. The error points at the item (`items.3.status`). Nothing is saved |

---

## Error format

- **400, 404, 409, 500:** `{"detail": "message"}`
- **422** (validation): `detail` is a list, one entry per problem, with the field path in `loc`:

```json
{
  "detail": [
    {
      "type": "literal_error",
      "loc": ["body", "status"],
      "msg": "Input should be 'AVAILABLE', 'INSTALLED', 'IN_SERVICE', 'RETIRED' or 'RECYCLED'",
      "input": "BOGUS"
    }
  ]
}
```

500 responses never include internal details; report the time and request to the API owner.

---

## Field reference

`D(x,y)` = decimal with at most `x` digits in total and `y` after the decimal point. `list` = JSON array. Max lengths apply to strings.

### Identity and vehicle

| Field | Type | Notes |
|---|---|---|
| `id` | integer | Read-only |
| `registration_number` | string | Required on create, unique, cannot change |
| `chassis_no` | string, max 100 | |
| `model` | string, max 100 | Vehicle model |
| `depot` | string, max 100 | |
| `battery_pack_a` / `_b` / `_c` | string, max 100 each | Pack serial numbers |
| `physical_check_pack_a` / `_b` / `_c` | string, max 100 each | |
| `status` | enum | `AVAILABLE`, `INSTALLED` (default), `IN_SERVICE`, `RETIRED`, `RECYCLED` |
| `created_at`, `updated_at` | timestamp | Read-only |

### Battery specification

| Field | Type |
|---|---|
| `manufacturer` | string, max 150 |
| `chemistry` | string, max 50 |
| `manufacturing_date` | date |
| `manufacturing_batch` | string, max 100 |
| `nominal_voltage_v`, `nominal_capacity_ah`, `nominal_energy_kwh`, `usable_energy_kwh` | D(10,2) |

`nominal_energy_kwh` is the manufacturer-rated value; do not compute it from voltage x Ah.

### General passport information

| Field | Type |
|---|---|
| `battery_passport_id` | string, max 255, unique (auto-generated UUID if omitted) |
| `battery_identification_code` | string, max 255 |
| `responsible_economic_operator_id` | string, max 255 |
| `manufacturing_place` | string, max 255 |
| `battery_category` | enum: `LMT`, `EV`, `INDUSTRIAL`, `STATIONARY_BESS` |
| `battery_weight_kg` | D(10,3) |

### Compliance, labels and certifications

| Field | Type |
|---|---|
| `eu_declaration_of_conformity`, `test_reports_results`, `separate_collection_symbol`, `labels_symbols_meaning`, `cadmium_lead_symbol` | text |
| `eu_declaration_of_conformity_id` | string, max 255 |

### Materials and composition

| Field | Type |
|---|---|
| `critical_raw_materials`, `substances_impact_statement` | text |
| `component_materials_name`, `component_materials_cas_number`, `component_materials_composition_percent` | list (max 200 items) |
| `hazardous_substances_name`, `hazardous_substances_hazard_class`, `hazardous_substances_identifiers`, `hazardous_substances_location`, `hazardous_substances_concentration_range` | list (max 200 items) |

The list fields are parallel arrays: item *i* of each describes the same material or substance. Default `[]`.

### Carbon footprint

| Field | Type |
|---|---|
| `carbon_footprint_kg_per_kwh` | D(12,4) |
| `carbon_footprint_share_raw_material`, `_manufacturing`, `_distribution`, `_end_of_life` | D(6,2) (percent) |
| `carbon_footprint_performance_class` | string, max 10 |
| `carbon_footprint_study_link` | text |

### Supply chain due diligence

`due_diligence_report_info`, `third_party_supply_chain_assurances`, `eu_taxonomy_disclosure_statement`, `sustainability_report`: text.

### Circularity and resource efficiency

| Field | Type |
|---|---|
| `removal_manual`, `disassembly_dismantling_manual`, `spare_parts_supplier_web`, `component_part_numbers`, `safety_measures_instructions`, `eol_role_waste_prevention`, `eol_role_separate_collection`, `eol_collection_takeback_info` | text |
| `spare_parts_supplier_address`, `spare_parts_supplier_email` | string, max 255 |
| `extinguishing_agent` | string, max 50 |
| `recycled_{nickel,cobalt,lithium,lead}_preconsumer_percent` | D(6,2) |
| `recycled_{nickel,cobalt,lithium,lead}_postconsumer_percent` | D(6,2) |
| `renewable_content_percent` | D(6,2) |

### Performance and durability

| Field | Type |
|---|---|
| `certified_usable_battery_energy_kwh` | D(10,3) |
| `initial_self_discharge_rate_percent_per_month` | D(6,3) |
| `rated_capacity_ah`, `minimum_voltage_v`, `maximum_voltage_v` | D(10,2) |
| `original_power_capability_w`, `max_permitted_battery_power_w` | D(12,2) |
| `power_to_energy_ratio_percent` | D(8,2) |
| `initial_round_trip_efficiency_percent`, `round_trip_efficiency_at_50pct_cycle_life_percent` | D(6,2) |
| `initial_internal_resistance_cell_ohm`, `_pack_ohm`, `_module_ohm` | D(12,6) |
| `expected_cycle_life`, `warranty_period_years` | integer >= 0 |
| `cycle_life_reference_test` | string, max 255 |
| `cycle_life_test_c_rate` | D(8,3) |
| `capacity_threshold_for_exhaustion_percent`, `soce_threshold_for_exhaustion_percent` | D(6,2) |
| `date_put_into_service` | date |
| `temp_range_idle_lower_c`, `temp_range_idle_upper_c` | D(6,2) |

---

## Tips for integrating

- **Syncing into your app:** do a first full load with `view=full&limit=1000` and paging, then poll `updated_after=<last sync time>` to pick up changes.
- **Writing many records:** use the bulk endpoint in batches of up to 500 rather than looping over single calls.
- **Idempotent writes:** the bulk endpoint is safe to retry; sending the same items again just rewrites the same values.
- **Create vs update:** use POST `/battery-passport` when a duplicate should be an error (409), and bulk when you want create-or-update.
- **Don't build SQL or URLs from user input** without URL-encoding the registration number.
