"""
Tests for the updated_at time filters on
GET /api/v1/battery-intervention-log/full-details
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from voltrack_job_apis.battery_intervention_log_apis import (
    IST,
    parse_timestamp,
    parse_updated_since,
)

ENDPOINT = "/api/v1/battery-intervention-log/full-details"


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
