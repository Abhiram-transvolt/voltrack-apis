"""
Test suite for the raw-data CSV export APIs:

    POST /api/v1/raw-data/location/export      + /status/{job_id}
    POST /api/v1/raw-data/bms/export           + /status/{job_id}

Shared logic lives in voltrack_raw_data_apis/utils.py; these tests cover the
behaviour that matters at the edge:

- column allow-listing against the live table schema (stubbed here)
- date-window rules: <= 1 week span, inside the last 3 months, no future end
- vendor / spv / registration_number validation
- source-table routing by (vendor, spv):
    bms      -> bms_raw_parsed for (intangles, ultratech) and (eka, nagpur)
    location -> vcu_raw_parsed for (intangles, ultratech); vcu otherwise,
                joined on nearest gps_time within +/- 60s to add vcu_odometer
- the async job handle + status polling (RUNNING / SUCCEEDED / FAILED / 404)
"""
import io
from datetime import date, timedelta

import pytest
from openpyxl import load_workbook

import voltrack_raw_data_apis.utils as rd_utils


LOC_URL = "/api/v1/raw-data/location/export"
BMS_URL = "/api/v1/raw-data/bms/export"

# Column lists the (stubbed) live-schema lookup returns per table.
_LOCATION_COLS = [
    "registration_number", "gps_time", "event_datetime", "latitude",
    "longitude", "speed", "trip_kms", "key_state", "vendor", "spv",
]
_BMS_COLS = [
    "registration_number", "gps_time", "soc", "voltage", "current",
    "soh", "vendor", "spv",
]
_BMS_RAW_PARSED_COLS = _BMS_COLS + ["a_battery_pack_voltage", "charging_cycles"]

_TABLE_COLS = {
    "location": _LOCATION_COLS,
    "bms": _BMS_COLS,
    "bms_raw_parsed": _BMS_RAW_PARSED_COLS,
}


# ---------------------------------------------------------------------------
# Fakes / fixtures
# ---------------------------------------------------------------------------
class _FakeAthenaClient:
    """Stand-in for AthenaService().client (a boto3 athena client)."""

    def __init__(self):
        self.queries = []          # every QueryString submitted
        self._outputs = {}         # execution_id -> OutputLocation prefix
        self.state = "SUCCEEDED"   # state get_query_execution reports (live)

    def start_query_execution(self, QueryString, QueryExecutionContext, ResultConfiguration):
        eid = f"exec-{len(self.queries) + 1}"
        self.queries.append(QueryString)
        self._outputs[eid] = ResultConfiguration["OutputLocation"]
        return {"QueryExecutionId": eid}

    def get_query_execution(self, QueryExecutionId):
        prefix = self._outputs.get(QueryExecutionId, "s3://bucket/x/")
        qe = {
            "Status": {"State": self.state},
            "ResultConfiguration": {
                "OutputLocation": prefix.rstrip("/") + f"/{QueryExecutionId}.csv"
            },
            "Statistics": {"DataScannedInBytes": 2 * 1024 * 1024},
        }
        if self.state in ("FAILED", "CANCELLED"):
            qe["Status"]["StateChangeReason"] = "boom"
        return {"QueryExecution": qe}

    @property
    def last_query(self):
        return " ".join(self.queries[-1].split())


class _FakeAthenaService:
    def __init__(self, *_a, **_k):
        self.client = _SHARED_CLIENT
        self.database = "unified"
        self.output_location = "s3://bucket/athena/"


class _FakeS3Client:
    def __init__(self):
        self.puts = []  # (Bucket, Key, Body, ContentType) for every put_object call

    def generate_presigned_url(self, op, Params, ExpiresIn):
        return f"https://s3.example/{Params['Key']}?sig=abc&exp={ExpiresIn}"

    def head_object(self, Bucket, Key):
        return {"ContentLength": 2 * 1024 * 1024}

    def get_object(self, Bucket, Key):
        csv_body = b"registration_number,gps_time\nMH12AB1234,1700000000000\n"
        return {"Body": io.BytesIO(csv_body)}

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self.puts.append((Bucket, Key, Body, ContentType))


_SHARED_CLIENT = _FakeAthenaClient()
_SHARED_S3_CLIENT = _FakeS3Client()


@pytest.fixture
def athena(monkeypatch):
    """Wire the raw-data utils to in-memory fakes and hand the test the client."""
    global _SHARED_CLIENT, _SHARED_S3_CLIENT
    _SHARED_CLIENT = _FakeAthenaClient()
    _SHARED_S3_CLIENT = _FakeS3Client()

    monkeypatch.setattr(rd_utils, "AthenaService", _FakeAthenaService)
    monkeypatch.setattr(rd_utils, "get_s3_client", lambda: _SHARED_S3_CLIENT)
    monkeypatch.setattr(
        rd_utils, "get_table_columns",
        lambda table, **_kw: list(_TABLE_COLS[table]),
    )
    rd_utils.raw_data_jobs.clear()
    return _SHARED_CLIENT


@pytest.fixture
def s3(athena):
    """The fake S3 client wired up by the `athena` fixture, for tests that
    need to inspect the .xlsx conversion (put_object calls)."""
    return _SHARED_S3_CLIENT


def _win(*, end_days_ago=10, span_days=3):
    """A valid (start_date, end_date) pair `span_days` apart, `end_days_ago` back."""
    end = date.today() - timedelta(days=end_days_ago)
    start = end - timedelta(days=span_days)
    return start.isoformat(), end.isoformat()


def _params(url_ok_vendor="intangles", spv="ultratech", **overrides):
    start, end = _win()
    base = {
        "vendor": url_ok_vendor,
        "spv": spv,
        "start_date": start,
        "end_date": end,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------
def test_location_export_starts_job(client, athena):
    r = client.post(LOC_URL, params=_params(columns="latitude,longitude"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "RUNNING"
    assert body["format"] == "csv"
    assert body["job_id"]
    assert len(athena.queries) == 1


def test_bms_export_starts_job(client, athena):
    r = client.post(BMS_URL, params=_params(spv="mbmt", columns="soc,voltage"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "RUNNING"


# ---------------------------------------------------------------------------
# Date-window rules
# ---------------------------------------------------------------------------
def test_rejects_span_over_one_week(client, athena):
    start, end = _win(span_days=8)
    r = client.post(LOC_URL, params=_params(start_date=start, end_date=end))
    assert r.status_code == 400
    assert "exceed" in r.json()["detail"].lower()


def test_accepts_exactly_seven_day_span(client, athena):
    start, end = _win(span_days=7)
    r = client.post(LOC_URL, params=_params(start_date=start, end_date=end))
    assert r.status_code == 200, r.text


def test_rejects_start_older_than_three_months(client, athena):
    start, end = _win(end_days_ago=95, span_days=2)  # start ~97 days back
    r = client.post(LOC_URL, params=_params(start_date=start, end_date=end))
    assert r.status_code == 400
    assert "earlier than" in r.json()["detail"]


def test_rejects_future_end_date(client, athena):
    start = (date.today() - timedelta(days=1)).isoformat()
    end = (date.today() + timedelta(days=2)).isoformat()
    r = client.post(LOC_URL, params=_params(start_date=start, end_date=end))
    assert r.status_code == 400
    assert "future" in r.json()["detail"].lower()


def test_rejects_end_before_start(client, athena):
    start, end = _win()
    r = client.post(LOC_URL, params=_params(start_date=end, end_date=start))
    assert r.status_code == 400


def test_rejects_bad_date_format(client, athena):
    r = client.post(LOC_URL, params=_params(start_date="2026/09/01", end_date="2026-09-03"))
    assert r.status_code == 400
    assert "YYYY-MM-DD" in r.json()["detail"]


# ---------------------------------------------------------------------------
# Column allow-listing
# ---------------------------------------------------------------------------
def test_unknown_column_rejected_with_name(client, athena):
    r = client.post(LOC_URL, params=_params(columns="latitude,made_up_col"))
    assert r.status_code == 400
    assert "made_up_col" in r.json()["detail"]


def test_columns_default_to_all_when_omitted(client, athena):
    r = client.post(LOC_URL, params=_params())
    assert r.status_code == 200
    q = athena.last_query
    for col in _LOCATION_COLS:
        assert f'"{col}"' in q


def test_location_column_rejected_on_bms_endpoint(client, athena):
    # latitude exists on location, not on bms
    r = client.post(BMS_URL, params=_params(spv="mbmt", columns="latitude"))
    assert r.status_code == 400
    assert "latitude" in r.json()["detail"]


def test_comma_repeated_and_space_column_forms_all_work(client, athena):
    r1 = client.post(LOC_URL, params=_params(columns="latitude,longitude"))
    r2 = client.post(LOC_URL, params={**_params(), "columns": ["latitude", "longitude"]})
    r3 = client.post(LOC_URL, params=_params(columns="latitude longitude speed"))
    r4 = client.post(LOC_URL, params=_params(columns="latitude, longitude ,  speed"))
    assert [r.status_code for r in (r1, r2, r3, r4)] == [200, 200, 200, 200]
    for col in ("latitude", "longitude", "speed"):
        assert f'"{col}"' in athena.last_query


# ---------------------------------------------------------------------------
# vendor / spv / registration_number validation
# ---------------------------------------------------------------------------
def test_invalid_vendor_rejected(client, athena):
    r = client.post(LOC_URL, params=_params(url_ok_vendor="not_a_vendor"))
    assert r.status_code == 400


def test_invalid_spv_rejected(client, athena):
    r = client.post(LOC_URL, params=_params(spv="not_an_spv"))
    assert r.status_code == 400


def test_bad_registration_number_rejected(client, athena):
    r = client.post(LOC_URL, params=_params(registration_number="short"))
    assert r.status_code == 400
    assert "registration_number" in r.json()["detail"]


def test_unknown_query_param_is_ignored(client, athena):
    # Consistent with the other batch/export endpoints: provided_params is
    # built from the named params only, so a stray query param is dropped
    # rather than rejected.
    r = client.post(LOC_URL, params=_params(foo="bar"))
    assert r.status_code == 200


def test_registration_number_filters_the_query(client, athena):
    r = client.post(LOC_URL, params=_params(registration_number="MH12AB1234"))
    assert r.status_code == 200
    assert "registration_number = 'MH12AB1234'" in athena.last_query


# ---------------------------------------------------------------------------
# BMS source-table routing
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("vendor,spv", [("intangles", "ultratech"), ("eka", "nagpur")])
def test_bms_routes_to_raw_parsed(client, athena, vendor, spv):
    r = client.post(BMS_URL, params=_params(url_ok_vendor=vendor, spv=spv, columns="soc"))
    assert r.status_code == 200, r.text
    q = athena.last_query
    assert '"unified"."bms_raw_parsed"' in q
    assert '"unified"."bms" ' not in q + " "


@pytest.mark.parametrize("vendor,spv", [("eka", "mbmt"), ("intangles", "vecv"), ("propel", "star_cement")])
def test_bms_routes_to_plain_bms(client, athena, vendor, spv):
    r = client.post(BMS_URL, params=_params(url_ok_vendor=vendor, spv=spv, columns="soc"))
    assert r.status_code == 200, r.text
    assert '"unified"."bms"' in athena.last_query
    assert "bms_raw_parsed" not in athena.last_query


def test_bms_status_reports_table_used(client, athena):
    job_id = client.post(BMS_URL, params=_params(spv="ultratech", columns="soc")).json()["job_id"]
    r = client.get(f"{BMS_URL}/status/{job_id}")
    assert r.json()["table"] == "bms_raw_parsed"


# ---------------------------------------------------------------------------
# Location VCU join + routing  (join only runs when vcu_odometer is requested)
# ---------------------------------------------------------------------------
def test_location_skips_vcu_join_when_odometer_not_requested(client, athena):
    r = client.post(LOC_URL, params=_params(columns="latitude,longitude"))
    assert r.status_code == 200, r.text
    q = athena.last_query
    assert "JOIN" not in q.upper()
    assert "vcu" not in q.lower()
    assert 'FROM "unified"."location"' in q


def test_location_skips_vcu_join_by_default(client, athena):
    job_id = client.post(LOC_URL, params=_params()).json()["job_id"]  # no columns
    q = athena.last_query
    assert "JOIN" not in q.upper()
    body = client.get(f"{LOC_URL}/status/{job_id}").json()
    assert body["table"] == "location"
    assert "vcu_odometer" not in body["columns"]


def test_location_joins_vcu_raw_parsed_for_intangles_ultratech(client, athena):
    r = client.post(
        LOC_URL,
        params=_params(url_ok_vendor="intangles", spv="ultratech", columns="latitude,vcu_odometer"),
    )
    assert r.status_code == 200, r.text
    q = athena.last_query
    assert '"unified"."vcu_raw_parsed" v' in q
    assert "vcu_odometer" in q
    assert "l.gps_time - 60000" in q and "l.gps_time + 60000" in q
    assert "ROW_NUMBER() OVER" in q and "WHERE rn = 1" in q


def test_location_joins_plain_vcu_for_other_combos(client, athena):
    r = client.post(
        LOC_URL,
        params=_params(url_ok_vendor="eka", spv="nagpur", columns="latitude,vcu_odometer"),
    )
    assert r.status_code == 200, r.text
    q = athena.last_query
    assert '"unified"."vcu" v' in q
    assert "vcu_raw_parsed" not in q


def test_location_output_includes_vcu_odometer_when_requested(client, athena):
    job_id = client.post(
        LOC_URL, params=_params(columns="latitude,vcu_odometer")
    ).json()["job_id"]
    r = client.get(f"{LOC_URL}/status/{job_id}")
    assert r.json()["columns"][-1] == "vcu_odometer"
    assert r.json()["table"] == "location+vcu_raw_parsed"


def test_location_join_keeps_registration_and_gps_time_internally(client, athena):
    # caller asked only for latitude (+ the odometer), but the window-dedup and
    # ORDER BY still need registration_number / gps_time in the CTE
    client.post(LOC_URL, params=_params(columns="latitude,vcu_odometer"))
    q = athena.last_query
    assert 'l."registration_number"' in q and 'l."gps_time"' in q
    assert "PARTITION BY l.registration_number, l.gps_time" in q


# ---------------------------------------------------------------------------
# Status polling
# ---------------------------------------------------------------------------
def test_status_unknown_job_returns_404(client, athena):
    r = client.get(f"{LOC_URL}/status/does-not-exist")
    assert r.status_code == 404


def test_status_running(client, athena):
    athena.state = "RUNNING"
    job_id = client.post(LOC_URL, params=_params(columns="latitude")).json()["job_id"]
    r = client.get(f"{LOC_URL}/status/{job_id}")
    assert r.status_code == 200
    assert r.json()["status"] == "RUNNING"
    assert "download_urls" not in r.json()


def test_status_succeeded_returns_download_url(client, athena):
    athena.state = "SUCCEEDED"
    job_id = client.post(LOC_URL, params=_params(columns="latitude")).json()["job_id"]
    body = client.get(f"{LOC_URL}/status/{job_id}").json()
    assert body["status"] == "SUCCEEDED"
    # Result is converted from the raw Athena CSV to a styled .xlsx before
    # being handed to the user -- see the xlsx-conversion tests below.
    assert body["format"] == "xlsx"
    assert body["expires_in"] == "1 hour"
    urls = body["download_urls"]
    assert len(urls) == 1
    assert urls[0]["file"].endswith(".xlsx")
    assert urls[0]["download_url"].startswith("https://s3.example/")
    # size_mb now reflects the generated .xlsx (not the head_object stub),
    # since the workbook's real byte size is known right after building it.
    assert urls[0]["size_bytes"] > 0
    assert body["data_scanned_mb"] == 2.0


def test_status_running_then_succeeded_transition(client, athena):
    athena.state = "RUNNING"
    job_id = client.post(LOC_URL, params=_params(columns="latitude")).json()["job_id"]
    assert client.get(f"{LOC_URL}/status/{job_id}").json()["status"] == "RUNNING"
    athena.state = "SUCCEEDED"
    assert client.get(f"{LOC_URL}/status/{job_id}").json()["status"] == "SUCCEEDED"


def test_status_failed_returns_error(client, athena):
    athena.state = "FAILED"
    job_id = client.post(LOC_URL, params=_params(columns="latitude")).json()["job_id"]
    body = client.get(f"{LOC_URL}/status/{job_id}").json()
    assert body["status"] == "FAILED"
    assert body["error"] == "boom"


def test_status_echoes_request_context(client, athena):
    job_id = client.post(
        LOC_URL, params=_params(registration_number="MH12AB1234", columns="latitude")
    ).json()["job_id"]
    body = client.get(f"{LOC_URL}/status/{job_id}").json()
    assert body["vendor"] == "intangles"
    assert body["spv"] == "ULTRATECH"
    assert body["registration_number"] == "MH12AB1234"
    assert body["type"] == "location"


# ---------------------------------------------------------------------------
# CSV -> styled .xlsx conversion
# ---------------------------------------------------------------------------
def test_succeeded_result_is_uploaded_as_styled_xlsx(client, athena, s3):
    athena.state = "SUCCEEDED"
    job_id = client.post(LOC_URL, params=_params(columns="latitude")).json()["job_id"]
    client.get(f"{LOC_URL}/status/{job_id}")

    assert len(s3.puts) == 1
    bucket, key, body, content_type = s3.puts[0]
    assert key.endswith(".xlsx")
    assert content_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    wb = load_workbook(io.BytesIO(body))
    ws = wb.active
    header_cell = ws["A1"]
    assert header_cell.font.bold is True
    assert header_cell.font.color.rgb[-6:] == "FFFFFF"
    assert header_cell.fill.fgColor.rgb == "001F2D3D"

    data_cell = ws["A2"]
    assert data_cell.font.bold is not True

    # Header dropdown filters are on by default, over the full used range,
    # so users can filter/sort without turning it on themselves.
    assert ws.auto_filter.ref == ws.dimensions


def test_xlsx_conversion_is_cached_across_polls(client, athena, s3):
    athena.state = "SUCCEEDED"
    job_id = client.post(LOC_URL, params=_params(columns="latitude")).json()["job_id"]
    client.get(f"{LOC_URL}/status/{job_id}")
    client.get(f"{LOC_URL}/status/{job_id}")
    client.get(f"{LOC_URL}/status/{job_id}")

    assert len(s3.puts) == 1


def test_large_result_is_served_as_csv_without_conversion(client, athena, s3, monkeypatch):
    big = rd_utils.XLSX_MAX_CSV_BYTES + 1
    monkeypatch.setattr(s3, "head_object", lambda Bucket, Key: {"ContentLength": big})
    monkeypatch.setattr(
        s3, "get_object",
        lambda Bucket, Key: pytest.fail("large CSV must not be downloaded for conversion"),
    )

    athena.state = "SUCCEEDED"
    job_id = client.post(LOC_URL, params=_params(columns="latitude")).json()["job_id"]
    body = client.get(f"{LOC_URL}/status/{job_id}").json()

    assert body["status"] == "SUCCEEDED"
    assert body["format"] == "csv"
    assert body["download_urls"][0]["file"].endswith(".csv")
    assert body["download_urls"][0]["size_bytes"] == big
    assert s3.puts == []


def test_falls_back_to_csv_if_xlsx_conversion_fails(client, athena, s3, monkeypatch):
    def _broken_get_object(Bucket, Key):
        raise RuntimeError("s3 is down")

    monkeypatch.setattr(s3, "get_object", _broken_get_object)

    athena.state = "SUCCEEDED"
    job_id = client.post(LOC_URL, params=_params(columns="latitude")).json()["job_id"]
    body = client.get(f"{LOC_URL}/status/{job_id}").json()

    assert body["status"] == "SUCCEEDED"
    assert body["format"] == "csv"
    assert body["download_urls"][0]["file"].endswith(".csv")
    assert s3.puts == []
