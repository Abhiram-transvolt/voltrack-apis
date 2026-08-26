"""
Tests for the diff logic in auth_change_poller.py — the pure "given two
snapshots, what changed" function, exercised without a real Postgres
connection or a background thread.

The live end-to-end behaviour (a raw SQL UPDATE/DELETE on a separate
connection getting picked up and invalidated) was verified manually against
the real database and Redis; these tests pin the snapshot-diff logic itself
so a future change can't silently break it.
"""

import sys
import os

import pytest

sys.path.append(os.path.join(os.path.dirname(__file__), '..'))

import auth_change_poller as poller


class FakeCursor:
    def __init__(self, rows):
        self._rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *_args, **_kwargs):
        pass

    def fetchall(self):
        return self._rows


class FakeConn:
    """Returns a fixed set of (access_key, row_hash) rows on every query."""

    def __init__(self, rows):
        self._rows = rows

    def cursor(self):
        return FakeCursor(self._rows)


@pytest.fixture(autouse=True)
def no_real_redis(monkeypatch):
    """These tests only check the diff/detection logic, not Redis itself —
    stub the invalidation calls so no real connection is required."""
    invalidated = []
    monkeypatch.setattr(poller, "_invalidate", lambda key: invalidated.append(key))
    monkeypatch.setattr(poller, "_bump_version", lambda: None)
    monkeypatch.setattr(poller, "_stats", {"changes_detected": 0, "keys_invalidated": 0})
    return invalidated


def test_first_poll_establishes_baseline_without_invalidating(no_real_redis):
    conn = FakeConn([("key-a", "hash1"), ("key-b", "hash2")])
    snapshot = poller._check_once(conn, None)

    assert snapshot == {"key-a": "hash1", "key-b": "hash2"}
    assert no_real_redis == []
    assert poller._stats["changes_detected"] == 0


def test_identical_snapshot_detects_no_change(no_real_redis):
    conn = FakeConn([("key-a", "hash1")])
    snapshot = poller._check_once(conn, {"key-a": "hash1"})

    assert no_real_redis == []


def test_a_changed_row_hash_is_invalidated(no_real_redis):
    """Catches ANY column changing, not just ones a timestamp column would
    reflect — this is the whole reason for hashing the row instead of
    comparing MAX(updated_at)."""
    conn = FakeConn([("key-a", "hash2")])  # was hash1
    poller._check_once(conn, {"key-a": "hash1"})

    assert no_real_redis == ["key-a"]


def test_a_new_row_is_invalidated_too(no_real_redis):
    """Harmless even though nothing was ever cached for it — a delete of a
    key that was never cached is a no-op in Redis either way."""
    conn = FakeConn([("key-a", "hash1"), ("key-b", "hash-new")])
    poller._check_once(conn, {"key-a": "hash1"})

    assert no_real_redis == ["key-b"]


def test_a_deleted_row_is_invalidated_by_its_old_key(no_real_redis):
    """The row is gone, so its access_key can only come from the PREVIOUS
    snapshot — this is why the full snapshot is kept, not just a checksum."""
    conn = FakeConn([])  # key-a no longer exists
    poller._check_once(conn, {"key-a": "hash1"})

    assert no_real_redis == ["key-a"]


def test_multiple_simultaneous_changes_all_invalidate(no_real_redis):
    conn = FakeConn([("key-a", "hash1"), ("key-c", "hash3-new")])  # b deleted, c changed, a unchanged
    poller._check_once(conn, {"key-a": "hash1", "key-b": "hash2", "key-c": "hash3"})

    assert sorted(no_real_redis) == ["key-b", "key-c"]


def test_returned_snapshot_becomes_the_new_baseline(no_real_redis):
    conn = FakeConn([("key-a", "hash2")])
    result = poller._check_once(conn, {"key-a": "hash1"})

    assert result == {"key-a": "hash2"}


def test_stats_report_alive_state():
    assert poller.is_alive() is False   # not started in this test process
    s = poller.stats()
    assert s["alive"] is False
    assert "poll_interval_seconds" in s
