import importlib
import json
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

BASE = "/api/v1/battery-passport"
REG = "MH12AB1234"


def _capture(mock_db, rows=None, scalar=0):
    """Make db.execute record (sql, params) and return `rows` as mappings."""
    calls = []

    def fake_execute(query, params=None):
        calls.append((str(query), params))
        res = MagicMock()
        res.mappings.return_value.all.return_value = rows or []
        res.mappings.return_value.first.return_value = rows[0] if rows else None
        res.mappings.return_value.one.return_value = rows[0] if rows else {}
        res.scalar.return_value = scalar
        return res

    mock_db.execute.side_effect = fake_execute
    return calls


# ---------------------------------------------------------
# GET list
# ---------------------------------------------------------
def test_list_empty(client, mock_db_session):
    _capture(mock_db_session)
    r = client.get(BASE)
    assert r.status_code == 200
    body = r.json()
    assert body["data"] == [] and body["count"] == 0 and body["total"] == 0


def test_list_returns_rows_and_total_without_internal_column(client, mock_db_session):
    _capture(mock_db_session, rows=[{"id": 1, "registration_number": REG, "_total": 7}])
    body = client.get(BASE + "?limit=1").json()
    assert body["data"] == [{"id": 1, "registration_number": REG}]
    assert body["total"] == 7 and body["limit"] == 1


def test_list_filters_build_parameterised_sql(client, mock_db_session):
    calls = _capture(mock_db_session)
    r = client.get(
        BASE + f"?registration_number={REG.lower()}&depot=pune&status=IN_SERVICE"
        "&battery_category=EV&battery_serial=SN1&chassis_no=CH123"
    )
    assert r.status_code == 200
    sql, params = calls[0]
    assert "depot ILIKE :depot" in sql
    assert "battery_pack_a = :bs OR battery_pack_b = :bs OR battery_pack_c = :bs" in sql
    assert params["registration_number"] == REG
    assert params["depot"] == "%pune%"
    assert params["status"] == "IN_SERVICE"
    assert params["battery_category"] == "EV"
    assert params["bs"] == "SN1"
    assert "pune" not in sql  # values are never interpolated into SQL


def test_list_summary_view_selects_fewer_columns(client, mock_db_session):
    calls = _capture(mock_db_session)
    client.get(BASE + "?view=summary")
    client.get(BASE + "?view=full")
    assert "carbon_footprint_kg_per_kwh" not in calls[0][0]
    assert "carbon_footprint_kg_per_kwh" in calls[1][0]


def test_list_updated_after_filter(client, mock_db_session):
    calls = _capture(mock_db_session)
    r = client.get(BASE + "?updated_after=2026-01-01T00:00:00")
    assert r.status_code == 200
    assert "updated_at > :updated_after" in calls[0][0]
    assert calls[0][1]["updated_after"].tzinfo is not None


@pytest.mark.parametrize("qs", ["registration_number=BAD%23", "registration_number=MH40D"])
def test_list_invalid_registration_400(client, qs):
    assert client.get(f"{BASE}?{qs}").status_code == 400


@pytest.mark.parametrize("qs", [
    "status=BOGUS", "battery_category=BOGUS", "view=huge",
    "limit=0", "limit=1001", "offset=-1", "depot=a",
])
def test_list_invalid_params_422(client, qs):
    assert client.get(f"{BASE}?{qs}").status_code == 422


def test_list_db_error_500(client, mock_db_session):
    mock_db_session.execute.side_effect = RuntimeError("boom")
    r = client.get(BASE)
    assert r.status_code == 500
    assert "boom" not in r.text


# ---------------------------------------------------------
# GET one
# ---------------------------------------------------------
def test_get_one_found_serialises_decimals(client, mock_db_session):
    _capture(mock_db_session, rows=[{"id": 1, "registration_number": REG, "nominal_energy_kwh": Decimal("12.50")}])
    r = client.get(f"{BASE}/{REG}")
    assert r.status_code == 200
    assert r.json()["data"]["nominal_energy_kwh"] == 12.5


def test_get_one_not_found_404(client, mock_db_session):
    _capture(mock_db_session, rows=[])
    assert client.get(f"{BASE}/{REG}").status_code == 404


def test_get_one_invalid_reg_400(client):
    assert client.get(f"{BASE}/BAD").status_code == 400


# ---------------------------------------------------------
# POST create
# ---------------------------------------------------------
def test_create_applies_defaults_and_commits(client, mock_db_session):
    calls = _capture(mock_db_session, rows=[{"id": 1, "registration_number": REG}])
    r = client.post(BASE, json={"registration_number": REG.lower(), "depot": " Pune ", "model": ""})
    assert r.status_code == 201
    sql, params = calls[0]
    assert "INSERT INTO battery_master" in sql
    assert params["registration_number"] == REG
    assert params["depot"] == "Pune"                    # stripped
    assert params["model"] is None                      # blank -> null
    assert params["status"] == "INSTALLED"              # default
    assert params["component_materials_name"] == "[]"   # NOT NULL json default
    assert params["created_at"] and params["updated_at"]
    assert "CAST(:component_materials_name AS jsonb)" in sql
    mock_db_session.commit.assert_called_once()


def test_create_serialises_json_columns(client, mock_db_session):
    calls = _capture(mock_db_session, rows=[{"id": 1}])
    client.post(BASE, json={"registration_number": REG, "hazardous_substances_name": ["Pb", "Cd"]})
    assert json.loads(calls[0][1]["hazardous_substances_name"]) == ["Pb", "Cd"]


def test_create_null_for_not_null_column_uses_default(client, mock_db_session):
    calls = _capture(mock_db_session, rows=[{"id": 1}])
    client.post(BASE, json={"registration_number": REG, "status": None})
    assert calls[0][1]["status"] == "INSTALLED"


def test_create_duplicate_409(client, mock_db_session):
    mock_db_session.execute.side_effect = IntegrityError("stmt", {}, Exception("dup"))
    r = client.post(BASE, json={"registration_number": REG})
    assert r.status_code == 409
    mock_db_session.rollback.assert_called_once()


def test_create_db_error_500_rolls_back(client, mock_db_session):
    mock_db_session.execute.side_effect = RuntimeError("boom")
    assert client.post(BASE, json={"registration_number": REG}).status_code == 500
    mock_db_session.rollback.assert_called_once()


@pytest.mark.parametrize("body", [
    {},                                                                  # reg required
    {"registration_number": "BAD"},
    {"registration_number": REG, "unknown_field": 1},                    # extra forbidden
    {"registration_number": REG, "status": "BOGUS"},
    {"registration_number": REG, "battery_category": "X"},
    {"registration_number": REG, "depot": "x" * 101},                    # too long
    {"registration_number": REG, "nominal_energy_kwh": 123456789012},    # too many digits
    {"registration_number": REG, "nominal_energy_kwh": "1.234"},         # too many decimals
    {"registration_number": REG, "expected_cycle_life": -1},
    {"registration_number": REG, "manufacturing_date": "not-a-date"},
    {"registration_number": REG, "hazardous_substances_name": "Pb"},     # must be a list
])
def test_create_validation_rejected(client, mock_db_session, body):
    r = client.post(BASE, json=body)
    assert r.status_code in (400, 422)
    mock_db_session.execute.assert_not_called()


# ---------------------------------------------------------
# PATCH
# ---------------------------------------------------------
def test_patch_updates_only_sent_fields(client, mock_db_session):
    calls = _capture(mock_db_session, rows=[{"id": 1, "registration_number": REG}])
    r = client.patch(f"{BASE}/{REG}", json={"depot": "Pune", "chemistry": None})
    assert r.status_code == 200
    sql, params = calls[0]
    assert "depot = :depot" in sql and "chemistry = :chemistry" in sql  # explicit null clears
    assert "model =" not in sql
    assert "updated_at = :updated_at" in sql
    assert params["_reg"] == REG
    mock_db_session.commit.assert_called_once()


def test_patch_null_on_not_null_column_ignored(client, mock_db_session):
    calls = _capture(mock_db_session, rows=[{"id": 1}])
    client.patch(f"{BASE}/{REG}", json={"depot": "Pune", "status": None})
    assert "status =" not in calls[0][0]


def test_patch_empty_body_400(client, mock_db_session):
    assert client.patch(f"{BASE}/{REG}", json={}).status_code == 400
    mock_db_session.execute.assert_not_called()


def test_patch_only_null_not_null_column_400(client):
    assert client.patch(f"{BASE}/{REG}", json={"status": None}).status_code == 400


def test_patch_not_found_404(client, mock_db_session):
    _capture(mock_db_session, rows=[])
    assert client.patch(f"{BASE}/{REG}", json={"depot": "x1"}).status_code == 404


def test_patch_cannot_change_registration_number(client):
    assert client.patch(f"{BASE}/{REG}", json={"registration_number": "MH12AB9999"}).status_code == 422


def test_patch_invalid_reg_400(client):
    assert client.patch(f"{BASE}/BAD", json={"depot": "Pune"}).status_code == 400


# ---------------------------------------------------------
# POST bulk
# ---------------------------------------------------------
def test_bulk_upsert_groups_by_column_set(client, mock_db_session):
    calls = _capture(mock_db_session)
    items = [
        {"registration_number": "MH12AB0001", "depot": "A"},
        {"registration_number": "MH12AB0002", "depot": "B"},
        {"registration_number": "MH12AB0003", "model": "M"},
    ]
    r = client.post(f"{BASE}/bulk", json={"items": items})
    assert r.status_code == 200 and r.json()["processed"] == 3
    assert len(calls) == 2  # two distinct column sets -> two statements
    sql, rows = next(c for c in calls if len(c[1]) == 2)
    assert "ON CONFLICT (registration_number) DO UPDATE SET" in sql
    assert "depot = EXCLUDED.depot" in sql
    assert "updated_at = EXCLUDED.updated_at" in sql
    # insert-only defaults must NOT overwrite existing rows on conflict
    assert "status = EXCLUDED.status" not in sql
    assert "hazardous_substances_name = EXCLUDED" not in sql
    assert rows[0]["status"] == "INSTALLED"
    mock_db_session.commit.assert_called_once()


def test_bulk_explicit_status_is_updated_on_conflict(client, mock_db_session):
    calls = _capture(mock_db_session)
    client.post(f"{BASE}/bulk", json={"items": [{"registration_number": REG, "status": "RETIRED"}]})
    assert "status = EXCLUDED.status" in calls[0][0]


def test_bulk_duplicate_registration_400(client, mock_db_session):
    items = [{"registration_number": REG}, {"registration_number": REG.lower()}]
    assert client.post(f"{BASE}/bulk", json={"items": items}).status_code == 400
    mock_db_session.execute.assert_not_called()


def test_bulk_empty_and_oversize_422(client):
    assert client.post(f"{BASE}/bulk", json={"items": []}).status_code == 422
    items = [{"registration_number": f"MH12AB{i:04d}"} for i in range(501)]
    assert client.post(f"{BASE}/bulk", json={"items": items}).status_code == 422


def test_bulk_one_invalid_item_rejects_whole_batch(client, mock_db_session):
    items = [{"registration_number": REG}, {"registration_number": "BAD"}]
    assert client.post(f"{BASE}/bulk", json={"items": items}).status_code == 422
    mock_db_session.execute.assert_not_called()


def test_bulk_db_error_rolls_back_500(client, mock_db_session):
    mock_db_session.execute.side_effect = RuntimeError("boom")
    r = client.post(f"{BASE}/bulk", json={"items": [{"registration_number": REG}]})
    assert r.status_code == 500
    mock_db_session.rollback.assert_called_once()
    mock_db_session.commit.assert_not_called()


# ---------------------------------------------------------
# Column metadata
# ---------------------------------------------------------
def test_column_metadata():
    m = importlib.import_module("battery-passport-apis.battery_passport_api")
    assert "registration_number" not in m.WRITABLE_COLUMNS
    assert len(m.WRITABLE_COLUMNS) == 93
    assert len(m.JSON_COLUMNS) == 8
    assert set(m.SUMMARY_COLUMNS) <= set(m.ALL_COLUMNS)
    assert m.ALL_COLUMNS[:2] == ["id", "registration_number"]
    assert m.ALL_COLUMNS[-2:] == ["created_at", "updated_at"]


# ---------------------------------------------------------
# battery_passport_id: NOT NULL + UNIQUE in the real table
# ---------------------------------------------------------
def test_create_generates_battery_passport_id(client, mock_db_session):
    import uuid
    calls = _capture(mock_db_session, rows=[{"id": 1}])
    client.post(BASE, json={"registration_number": REG})
    uuid.UUID(calls[0][1]["battery_passport_id"])  # valid uuid


def test_create_keeps_supplied_battery_passport_id(client, mock_db_session):
    calls = _capture(mock_db_session, rows=[{"id": 1}])
    client.post(BASE, json={"registration_number": REG, "battery_passport_id": "ABC-1"})
    assert calls[0][1]["battery_passport_id"] == "ABC-1"


def test_bulk_generates_unique_passport_ids_not_overwritten_on_conflict(client, mock_db_session):
    calls = _capture(mock_db_session)
    items = [{"registration_number": "MH12AB0001", "depot": "A"}, {"registration_number": "MH12AB0002", "depot": "A"}]
    client.post(f"{BASE}/bulk", json={"items": items})
    sql, rows = calls[0]
    assert rows[0]["battery_passport_id"] != rows[1]["battery_passport_id"]
    assert "battery_passport_id = EXCLUDED" not in sql


def test_patch_conflict_409_rolls_back(client, mock_db_session):
    orig = MagicMock()
    orig.diag.constraint_name = "battery_master_battery_passport_id_ef41313d_uniq"
    mock_db_session.execute.side_effect = IntegrityError("stmt", {}, orig)
    r = client.patch(f"{BASE}/{REG}", json={"battery_passport_id": "X"})
    assert r.status_code == 409 and "battery_passport_id" in r.json()["detail"]
    mock_db_session.rollback.assert_called_once()
    mock_db_session.commit.assert_not_called()


def test_bulk_conflict_409_rolls_back_whole_batch(client, mock_db_session):
    orig = MagicMock()
    orig.diag.constraint_name = "battery_master_battery_passport_id_ef41313d_uniq"
    mock_db_session.execute.side_effect = IntegrityError("stmt", {}, orig)
    items = [{"registration_number": "MH12AB0001"}, {"registration_number": "MH12AB0002"}]
    r = client.post(f"{BASE}/bulk", json={"items": items})
    assert r.status_code == 409 and "battery_passport_id" in r.json()["detail"]
    mock_db_session.rollback.assert_called_once()
    mock_db_session.commit.assert_not_called()


def test_integrity_error_names_the_real_constraint(client, mock_db_session):
    orig = MagicMock()
    orig.diag.constraint_name = "battery_master_battery_passport_id_ef41313d_uniq"
    mock_db_session.execute.side_effect = IntegrityError("stmt", {}, orig)
    r = client.post(BASE, json={"registration_number": REG, "battery_passport_id": "X"})
    assert r.status_code == 409 and "battery_passport_id" in r.json()["detail"]
