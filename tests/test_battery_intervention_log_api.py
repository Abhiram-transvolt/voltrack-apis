"""
Tests for the updated_at time filters on
GET /api/v1/battery-intervention-log/full-details
"""
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from voltrack_job_apis.battery_intervention_log_apis import (
    IST,
    VENDOR_SPV_LIST,
    parse_timestamp,
    parse_updated_since,
    validate_depot,
)

ENDPOINT = "/api/v1/battery-intervention-log/full-details"
CREATE_ENDPOINT = "/api/v1/battery-intervention-log"


@pytest.fixture
def query(mock_db_session):
    """
    Capture the main SELECT and let the child-table fetchers return nothing.
    Set captured["rows"] to control what the main query returns.
    """
    captured = {"rows": []}

    def fake_execute(sql, params=None):
        result = MagicMock()
        text = str(sql)
        if "FROM vehicle_batteryinterventionlog bil" in text:
            captured["sql"] = text
            captured["params"] = dict(params or {})
            result.mappings.return_value.all.return_value = captured["rows"]
        else:
            result.mappings.return_value.all.return_value = []
        return result

    mock_db_session.execute.side_effect = fake_execute
    return captured


def row(row_id, updated_at):
    return {"id": row_id, "updated_at": updated_at, "created_at": updated_at}


# --------------------------------------------------
# parse_updated_since
# --------------------------------------------------
@pytest.mark.parametrize(
    "value,delta",
    [
        ("1m", timedelta(minutes=1)),
        ("1h", timedelta(hours=1)),
        ("6h", timedelta(hours=6)),
        ("24h", timedelta(hours=24)),
        ("7d", timedelta(days=7)),
        ("1H", timedelta(hours=1)),
    ],
)
def test_updated_since_valid(value, delta):
    cutoff = parse_updated_since(value)
    assert cutoff.tzinfo is not None
    assert abs((datetime.now(IST) - delta - cutoff).total_seconds()) < 5


@pytest.mark.parametrize("value", ["1", "h", "1x", "0h", "-1h", "1.5h", "", "one hour"])
def test_updated_since_invalid(value):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        parse_updated_since(value)
    assert exc.value.status_code == 400


# --------------------------------------------------
# parse_timestamp
# --------------------------------------------------
def test_timestamp_z_suffix():
    assert parse_timestamp("2026-08-13T09:17:22Z", "updated_after") == datetime(
        2026, 8, 13, 9, 17, 22, tzinfo=timezone.utc
    )


def test_timestamp_explicit_offset():
    assert parse_timestamp("2026-08-13T14:47:22+05:30", "updated_after") == datetime(
        2026, 8, 13, 9, 17, 22, tzinfo=timezone.utc
    )


def test_timestamp_without_offset_is_ist():
    parsed = parse_timestamp("2026-08-13T14:47:22", "updated_after")
    assert parsed.utcoffset() == timedelta(hours=5, minutes=30)


def test_timestamp_recovers_plus_decoded_as_space():
    """An unencoded "+" in a URL arrives as a space; it must still parse."""
    assert parse_timestamp("2026-08-13T14:47:22 05:30", "updated_after") == datetime(
        2026, 8, 13, 9, 17, 22, tzinfo=timezone.utc
    )


# --------------------------------------------------
# Filtering
# --------------------------------------------------
def test_updated_since_adds_lower_bound(client, query):
    assert client.get(f"{ENDPOINT}?updated_since=1h").status_code == 200
    assert "bil.updated_at >= :updated_since" in query["sql"]

    expected = datetime.now(IST) - timedelta(hours=1)
    assert abs((query["params"]["updated_since"] - expected).total_seconds()) < 60


def test_updated_after_is_strictly_greater(client, query):
    assert client.get(f"{ENDPOINT}?updated_after=2026-08-13T09:17:22Z").status_code == 200
    assert "bil.updated_at > :updated_after" in query["sql"]
    assert query["params"]["updated_after"] == datetime(
        2026, 8, 13, 9, 17, 22, tzinfo=timezone.utc
    )


def test_updated_before_adds_upper_bound(client, query):
    assert client.get(f"{ENDPOINT}?updated_before=2026-08-13T10:00:00Z").status_code == 200
    assert "bil.updated_at <= :updated_before" in query["sql"]


def test_range_uses_both_bounds(client, query):
    response = client.get(
        f"{ENDPOINT}?updated_after=2026-08-13T09:00:00Z&updated_before=2026-08-13T10:00:00Z"
    )
    assert response.status_code == 200
    assert query["params"]["updated_after"] < query["params"]["updated_before"]


def test_no_time_filter_leaves_query_untouched(client, query):
    assert client.get(ENDPOINT).status_code == 200
    assert "bil.updated_at >=" not in query["sql"]
    assert "updated_since" not in query["params"]


# --------------------------------------------------
# Validation
# --------------------------------------------------
@pytest.mark.parametrize("value", ["1", "1x", "0h", "abc"])
def test_invalid_updated_since_returns_400(client, value):
    response = client.get(f"{ENDPOINT}?updated_since={value}")
    assert response.status_code == 400
    assert "updated_since" in response.json()["detail"]


@pytest.mark.parametrize("field", ["updated_after", "updated_before"])
def test_invalid_timestamp_returns_400(client, field):
    response = client.get(f"{ENDPOINT}?{field}=13-08-2026")
    assert response.status_code == 400
    assert field in response.json()["detail"]


def test_since_and_after_together_returns_400(client):
    response = client.get(f"{ENDPOINT}?updated_since=1h&updated_after=2026-08-13T09:00:00Z")
    assert response.status_code == 400
    assert "cannot be used together" in response.json()["detail"]


def test_before_earlier_than_after_returns_400(client):
    response = client.get(
        f"{ENDPOINT}?updated_after=2026-08-13T10:00:00Z&updated_before=2026-08-13T09:00:00Z"
    )
    assert response.status_code == 400
    assert "updated_before" in response.json()["detail"]


# --------------------------------------------------
# Combining with the existing filters
# --------------------------------------------------
def test_time_filter_with_vehicle_number(client, query):
    response = client.get(f"{ENDPOINT}?updated_since=1h&vehicle_number=abc123")
    assert response.status_code == 200
    assert "bil.updated_at >= :updated_since" in query["sql"]
    assert query["params"]["vehicle_number"] == "ABC123"


def test_time_filter_with_severity(client, query):
    response = client.get(f"{ENDPOINT}?updated_after=2026-08-13T09:00:00Z&severity=critical")
    assert response.status_code == 200
    assert "bil.updated_at > :updated_after" in query["sql"]
    assert query["params"]["severity"] == "critical"


def test_existing_date_filters_still_work(client, query):
    response = client.get(f"{ENDPOINT}?from_date=2026-08-01&to_date=2026-08-13")
    assert response.status_code == 200
    assert query["params"]["from_date"] and query["params"]["to_date"]


# --------------------------------------------------
# Ordering and results
# --------------------------------------------------
def test_time_filtered_orders_by_updated_at(client, query):
    client.get(f"{ENDPOINT}?updated_since=24h")
    assert "ORDER BY bil.updated_at DESC, bil.id DESC" in query["sql"]


def test_unfiltered_keeps_existing_order(client, query):
    client.get(ENDPOINT)
    assert "ORDER BY bil.issue_reported_date DESC, bil.id DESC" in query["sql"]


def test_results_returned_newest_first(client, query):
    query["rows"] = [
        row(1, datetime(2026, 8, 13, 12, 0, tzinfo=IST)),
        row(2, datetime(2026, 8, 13, 11, 0, tzinfo=IST)),
        row(3, datetime(2026, 8, 13, 10, 0, tzinfo=IST)),
    ]
    data = client.get(f"{ENDPOINT}?updated_since=24h").json()["data"]
    stamps = [d["updated_at"] for d in data]
    assert stamps == sorted(stamps, reverse=True)


def test_no_matching_records(client, query):
    query["rows"] = []
    body = client.get(f"{ENDPOINT}?updated_since=1m").json()
    assert body["data"] == []
    assert body["count"] == 0


def test_response_structure_preserved(client, query):
    query["rows"] = [row(1, datetime(2026, 8, 13, 12, 0, tzinfo=IST))]
    body = client.get(ENDPOINT).json()
    assert {"data", "count", "duration_sec"} <= set(body)
    assert {"id", "updated_at", "attachments", "capa_actions"} <= set(body["data"][0])


# --------------------------------------------------
# depot: exact match against VENDOR_SPV_LIST, not a substring search
# --------------------------------------------------
@pytest.mark.parametrize("value", ["ultratech", "UltraTech", "ULTRATECH", "UlTrAtEcH"])
def test_validate_depot_accepts_any_case(value):
    assert validate_depot(value) == "ULTRATECH"


@pytest.mark.parametrize("value", sorted(VENDOR_SPV_LIST))
def test_validate_depot_accepts_every_known_depot(value):
    assert validate_depot(value.lower()) == value


def test_validate_depot_rejects_a_short_value():
    """The original bug: a single letter used to match nearly every row via
    substring search. It must now be rejected outright, not broadly matched."""
    with pytest.raises(HTTPException) as exc:
        validate_depot("a")
    assert exc.value.status_code == 400


def test_validate_depot_rejects_a_partial_name():
    """No substring matching at all — "ultra" must not silently match ULTRATECH."""
    with pytest.raises(HTTPException) as exc:
        validate_depot("ultra")
    assert exc.value.status_code == 400


def test_validate_depot_error_does_not_leak_the_valid_list():
    """The list of valid depots is deliberately not included in the error, so
    it isn't exposed to a caller probing values."""
    with pytest.raises(HTTPException) as exc:
        validate_depot("not-a-real-depot")
    for name in VENDOR_SPV_LIST:
        assert name not in exc.value.detail


def test_depot_query_param_rejects_invalid_value(client, query):
    resp = client.get(f"{ENDPOINT}?depot=a")
    assert resp.status_code == 400
    assert "GTI" not in resp.json()["detail"]  # valid options never reach the caller


def test_depot_query_param_accepts_any_case(client, query):
    query["rows"] = [row(1, datetime(2026, 8, 13, 12, 0, tzinfo=IST))]
    resp = client.get(f"{ENDPOINT}?depot=ultratech")
    assert resp.status_code == 200
    assert query["params"]["depot"] == "ULTRATECH"


def test_depot_query_param_is_an_exact_match_not_a_substring(client, query):
    """Regression test for the original report: depot=a must no longer match
    via a %a% wildcard — it is rejected before the query ever runs."""
    query["rows"] = [row(1, datetime(2026, 8, 13, 12, 0, tzinfo=IST))]
    client.get(f"{ENDPOINT}?depot=ultratech")
    assert query["params"]["depot"] == "ULTRATECH"  # no surrounding %...%


# --------------------------------------------------
# from_date / to_date ordering
# --------------------------------------------------
def test_to_date_before_from_date_returns_400(client, query):
    """Regression test: this used to return 200 with an empty result set
    (the AND'd date range was simply impossible to satisfy) instead of being
    rejected as invalid input."""
    resp = client.get(f"{ENDPOINT}?from_date=2026-08-15&to_date=2026-08-01")
    assert resp.status_code == 400
    assert "to_date" in resp.json()["detail"]


def test_to_date_equal_to_from_date_is_allowed(client, query):
    """A single-day range is valid, not an inverted one."""
    query["rows"] = []
    resp = client.get(f"{ENDPOINT}?from_date=2026-08-15&to_date=2026-08-15")
    assert resp.status_code == 200


def test_to_date_after_from_date_is_allowed(client, query):
    query["rows"] = []
    resp = client.get(f"{ENDPOINT}?from_date=2026-08-01&to_date=2026-08-15")
    assert resp.status_code == 200


def test_from_date_alone_is_allowed(client, query):
    query["rows"] = []
    resp = client.get(f"{ENDPOINT}?from_date=2026-08-15")
    assert resp.status_code == 200


def test_to_date_alone_is_allowed(client, query):
    query["rows"] = []
    resp = client.get(f"{ENDPOINT}?to_date=2026-08-15")
    assert resp.status_code == 200


# --------------------------------------------------
# POST /battery-intervention-log — create
# --------------------------------------------------

VALID_PAYLOAD = {
    "issue_reported_date": "2026-09-02",
    "vehicle_number": "MH12AB1234",
    "depot": "nagpur",
    "severity": "high",
}


def _stub_insert(mock_db_session, *, id=1, issue_id="AAAAAA", status_="open",
                  vehicle_number="MH12AB1234", severity="high",
                  issue_reported_date=date(2026, 9, 2)):
    """Make db.execute(insert, params).one() return a row with the columns
    the RETURNING clause selects, and db.commit()/rollback() no-ops."""
    row = MagicMock()
    row.id, row.issue_id, row.status = id, issue_id, status_
    row.vehicle_number, row.severity = vehicle_number, severity
    row.issue_reported_date = issue_reported_date

    result = MagicMock()
    result.one.return_value = row
    mock_db_session.execute.return_value = result
    return result


def test_create_empty_body_reports_every_missing_field_together(client):
    resp = client.post(CREATE_ENDPOINT, json={})
    assert resp.status_code == 400
    body = resp.json()
    for field in ("issue_reported_date", "vehicle_number", "depot", "severity"):
        assert field in body
        assert body[field] == ["This field is required."]


def test_create_collects_every_bad_field_in_one_response(client):
    """Not just the first invalid field — every problem, together, in one 400."""
    resp = client.post(CREATE_ENDPOINT, json={
        "issue_reported_date": "not-a-date",
        "vehicle_number": "TOO_SHORT",
        "depot": "not-a-real-depot",
        "severity": "catastrophic",
        "affected_quantity": -1,
        "downtime_hours": "abc",
        "rca_category": "not-a-real-category",
    })
    assert resp.status_code == 400
    body = resp.json()
    assert set(body.keys()) == {
        "issue_reported_date", "vehicle_number", "depot", "severity",
        "affected_quantity", "downtime_hours", "rca_category",
    }


def test_create_invalid_depot_error_does_not_leak_the_valid_list(client):
    """Same contract as the GET endpoint's depot validation."""
    resp = client.post(CREATE_ENDPOINT, json={**VALID_PAYLOAD, "depot": "not-a-depot"})
    assert resp.status_code == 400
    assert "GTI" not in str(resp.json())


def test_create_negative_affected_quantity_rejected(client):
    resp = client.post(CREATE_ENDPOINT, json={**VALID_PAYLOAD, "affected_quantity": -5})
    assert resp.status_code == 400
    assert resp.json()["affected_quantity"] == ["Must be at least 0."]


def test_create_field_too_long_rejected(client):
    resp = client.post(CREATE_ENDPOINT, json={**VALID_PAYLOAD, "owner": "x" * 101})
    assert resp.status_code == 400
    assert "101" in resp.json()["owner"][0]


def test_create_minimal_payload_succeeds_with_defaults(client, mock_db_session):
    _stub_insert(mock_db_session)
    resp = client.post(CREATE_ENDPOINT, json=VALID_PAYLOAD)

    assert resp.status_code == 201
    body = resp.json()
    assert set(body.keys()) == {
        "id", "issue_id", "status", "vehicle_number", "severity", "issue_reported_date",
    }

    params = mock_db_session.execute.call_args[0][1]
    assert params["status"] == "open"           # default
    assert params["team"] == "BFI"               # default
    assert params["effectiveness_check"] == "pending"  # default
    # NOT NULL in the DB with no default; omitted here -> stored as "", not None
    assert params["alarm_type"] == ""
    assert params["issue"] == ""
    assert params["cause"] == ""
    assert params["solution"] == ""
    assert params["depot"] == "NAGPUR"           # canonicalized


def test_create_full_payload_normalizes_choice_case(client, mock_db_session):
    _stub_insert(mock_db_session)
    resp = client.post(CREATE_ENDPOINT, json={
        **VALID_PAYLOAD,
        "vehicle_number": "mh12ab1234",
        "severity": "CRITICAL",
        "status": "IN_PROGRESS",
        "rca_category": "Equipment_Failure",
        "effectiveness_check": "EFFECTIVE",
    })
    assert resp.status_code == 201

    params = mock_db_session.execute.call_args[0][1]
    assert params["vehicle_number"] == "MH12AB1234"
    assert params["severity"] == "critical"
    assert params["status"] == "in_progress"
    assert params["rca_category"] == "equipment_failure"
    assert params["effectiveness_check"] == "effective"


def test_create_issue_id_is_six_uppercase_hex_chars(client, mock_db_session):
    _stub_insert(mock_db_session)
    client.post(CREATE_ENDPOINT, json=VALID_PAYLOAD)

    issue_id = mock_db_session.execute.call_args[0][1]["issue_id"]
    assert len(issue_id) == 6
    assert issue_id == issue_id.upper()
    int(issue_id, 16)  # raises ValueError if it isn't valid hex


def test_create_retries_on_issue_id_collision(client, mock_db_session):
    """The first attempt hits the UNIQUE constraint on issue_id; the second
    succeeds. Must not surface as an error to the caller."""
    collision = IntegrityError(
        "INSERT ...", {}, Exception(
            'duplicate key value violates unique constraint '
            '"vehicle_batteryinterventionlog_issue_id_key"'
        )
    )
    success_result = MagicMock()
    row = MagicMock()
    row.id, row.issue_id, row.status = 42, "BBBBBB", "open"
    row.vehicle_number, row.severity = "MH12AB1234", "high"
    row.issue_reported_date = date(2026, 9, 2)
    success_result.one.return_value = row

    mock_db_session.execute.side_effect = [collision, success_result]

    resp = client.post(CREATE_ENDPOINT, json=VALID_PAYLOAD)
    assert resp.status_code == 201
    assert mock_db_session.execute.call_count == 2
    mock_db_session.rollback.assert_called_once()


def test_create_unrelated_integrity_error_is_not_retried(client, mock_db_session):
    """Only an issue_id collision is worth retrying — any other constraint
    violation is a real problem and must surface as a 500, not be masked."""
    other_violation = IntegrityError(
        "INSERT ...", {}, Exception(
            'violates check constraint "vehicle_batteryinterventionlog_affected_quantity_check"'
        )
    )
    mock_db_session.execute.side_effect = other_violation

    resp = client.post(CREATE_ENDPOINT, json=VALID_PAYLOAD)
    assert resp.status_code == 500
    assert mock_db_session.execute.call_count == 1  # no retry


def test_create_exhausting_retries_returns_500(client, mock_db_session):
    collision = IntegrityError(
        "INSERT ...", {}, Exception(
            'duplicate key value violates unique constraint '
            '"vehicle_batteryinterventionlog_issue_id_key"'
        )
    )
    mock_db_session.execute.side_effect = collision  # every attempt collides

    resp = client.post(CREATE_ENDPOINT, json=VALID_PAYLOAD)
    assert resp.status_code == 500
    assert mock_db_session.execute.call_count == 5  # ISSUE_ID_MAX_ATTEMPTS
