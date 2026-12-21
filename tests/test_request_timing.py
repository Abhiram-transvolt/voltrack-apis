"""
Tests for the per-request timing breakdown and the usage log's handling of the
optional timing columns.
"""

import sys
import os
import asyncio

import pytest
from sqlalchemy import create_engine, text

sys.path.append(os.path.join(os.path.dirname(__file__), '..'))

import request_timing
import usage_log_service as ul


@pytest.fixture(autouse=True)
def clean_context():
    """Every test starts outside a request."""
    request_timing._current.set(None)
    yield
    request_timing._current.set(None)


def test_add_outside_a_request_is_a_noop():
    request_timing.add("db", 5)          # must not raise
    with request_timing.timed("athena"):
        pass
    assert request_timing.current() is None


def test_snapshot_reports_whole_milliseconds():
    timing = request_timing.begin()
    timing.add("db", 0.1234)
    timing.add("db", 0.0006)
    timing.add("athena", 2.0)
    assert timing.snapshot_ms() == {"auth_ms": 0, "db_ms": 124, "athena_ms": 2000}


def test_reset_queries_keeps_auth_time():
    timing = request_timing.begin()
    timing.add("auth", 0.05)
    timing.add("db", 0.04)
    timing.add("athena", 0.03)
    timing.reset_queries()
    assert timing.snapshot_ms() == {"auth_ms": 50, "db_ms": 0, "athena_ms": 0}


@pytest.mark.asyncio
async def test_time_added_from_a_worker_thread_reaches_the_request():
    """Sync route handlers run in a threadpool; their queries must still count."""
    timing = request_timing.begin()
    await asyncio.to_thread(request_timing.add, "db", 0.25)
    assert timing.snapshot_ms()["db_ms"] == 250


@pytest.mark.asyncio
async def test_concurrent_requests_do_not_mix():
    async def request(seconds):
        timing = request_timing.begin()
        await asyncio.sleep(0)
        await asyncio.to_thread(request_timing.add, "db", seconds)
        await asyncio.sleep(0)
        return timing.snapshot_ms()["db_ms"]

    results = await asyncio.gather(*(asyncio.create_task(request(s)) for s in (0.1, 0.2, 0.3)))
    assert sorted(results) == [100, 200, 300]


def test_sqlalchemy_queries_are_timed_only_inside_a_request():
    request_timing.install_sqlalchemy_hooks()
    request_timing.install_sqlalchemy_hooks()   # idempotent
    engine = create_engine("sqlite://")

    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))          # no request: ignored
    timing = request_timing.begin()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
        conn.execute(text("SELECT 2"))
    assert timing.snapshot_ms()["db_ms"] >= 0
    assert timing._seconds["db"] > 0


def test_a_failing_query_does_not_unbalance_the_timer():
    request_timing.install_sqlalchemy_hooks()
    engine = create_engine("sqlite://")
    timing = request_timing.begin()
    with engine.connect() as conn:
        with pytest.raises(Exception):
            conn.execute(text("SELECT * FROM table_that_does_not_exist"))
        conn.execute(text("SELECT 1"))
        assert conn.info.get(request_timing._START_KEY) == []
    assert timing._seconds["db"] > 0


# ---------------------------------------------------------------- usage log

class _FakeConn:
    def __init__(self, sink):
        self.sink = sink

    def execute(self, statement, rows):
        self.sink.append((str(statement), rows))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeEngine:
    def __init__(self):
        self.calls = []

    def begin(self):
        return _FakeConn(self.calls)


ROW = {
    "user_id": 1, "username": "u", "method": "GET", "endpoint": "/x", "status_code": 200,
    "duration_ms": 10, "requested_at": None,
    "auth_ms": 1, "db_ms": 2, "athena_ms": 3, "response_bytes": 4,
}


def test_rows_are_written_without_timing_columns_when_the_migration_has_not_run(monkeypatch):
    engine = _FakeEngine()
    monkeypatch.setattr(ul, "_engine", engine)
    monkeypatch.setattr(ul, "_has_timing_columns", False)
    ul._insert_batch([dict(ROW)])
    statement, rows = engine.calls[0]
    assert "auth_ms" not in statement
    assert not (set(rows[0]) & set(ul._TIMING_COLUMNS))


def test_rows_include_timing_columns_once_they_exist(monkeypatch):
    engine = _FakeEngine()
    monkeypatch.setattr(ul, "_engine", engine)
    monkeypatch.setattr(ul, "_has_timing_columns", True)
    ul._insert_batch([dict(ROW)])
    statement, rows = engine.calls[0]
    assert "athena_ms" in statement and "response_bytes" in statement
    assert rows[0]["db_ms"] == 2


def test_record_accepts_old_and_new_call_shapes(monkeypatch):
    import asyncio as _a
    queue = _a.Queue(maxsize=10)
    monkeypatch.setattr(ul, "_queue", queue)
    from datetime import datetime, timezone
    base = dict(user_id=1, username="u", method="GET", endpoint="/x", status_code=200,
                duration_ms=5, requested_at=datetime.now(timezone.utc))
    ul.record(**base)                                        # callers that predate the columns
    ul.record(**base, auth_ms=1, db_ms=2, athena_ms=3, response_bytes=4)
    assert queue.qsize() == 2
    assert queue.get_nowait()["db_ms"] is None
    assert queue.get_nowait()["response_bytes"] == 4
