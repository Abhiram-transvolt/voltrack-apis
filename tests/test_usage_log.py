"""
Tests for the buffered API usage logger.

The database write is stubbed throughout: what matters here is the queueing
behaviour, the batching, and above all that nothing on the request path can
block or raise.
"""

import sys
import os
import asyncio
from datetime import datetime, timezone

import pytest
import pytest_asyncio

sys.path.append(os.path.join(os.path.dirname(__file__), '..'))

import usage_log_service as ul


@pytest_asyncio.fixture
async def writer(monkeypatch):
    """A running usage logger whose inserts are captured instead of executed."""
    written = []

    def fake_insert(rows):
        written.append(list(rows))

    monkeypatch.setattr(ul, "_insert_batch", fake_insert)
    monkeypatch.setattr(ul, "USAGE_LOG_ENABLED", True)
    monkeypatch.setattr(ul, "FLUSH_INTERVAL", 0.05)
    monkeypatch.setattr(ul, "_engine", object())     # never used, insert is stubbed
    monkeypatch.setattr(ul, "_stats", {"queued": 0, "written": 0, "dropped": 0, "failed": 0})

    ul._queue = asyncio.Queue(maxsize=ul.QUEUE_SIZE)
    ul._stopping = asyncio.Event()
    ul._writer_task = asyncio.create_task(ul._writer_loop())

    yield written

    if ul._writer_task and not ul._writer_task.done():
        ul._stopping.set()
        try:
            await asyncio.wait_for(ul._writer_task, timeout=2)
        except Exception:
            ul._writer_task.cancel()
    ul._queue = ul._writer_task = ul._stopping = None


def a_row(**overrides):
    row = dict(
        user_id=1,
        username="tester",
        method="GET",
        endpoint="/api/v1/analytics/high-temperature",
        status_code=200,
        duration_ms=12,
        requested_at=datetime.now(timezone.utc),
    )
    row.update(overrides)
    return row


# ============================================================================
# The request path
# ============================================================================

@pytest.mark.asyncio
async def test_record_enqueues_without_writing(writer):
    ul.record(**a_row())

    assert ul.stats()["queued"] == 1
    assert writer == []          # nothing written yet, the writer batches


@pytest.mark.asyncio
async def test_rows_are_flushed_in_batches(writer):
    for i in range(5):
        ul.record(**a_row(duration_ms=i))

    await asyncio.sleep(0.2)

    assert sum(len(b) for b in writer) == 5
    assert len(writer) == 1, "five rows should be one INSERT, not five"


@pytest.mark.asyncio
async def test_full_queue_drops_instead_of_blocking(writer, monkeypatch):
    """Shedding a usage row is always better than delaying a real request."""
    ul._queue = asyncio.Queue(maxsize=3)

    for _ in range(10):
        ul.record(**a_row())

    assert ul.stats()["dropped"] == 7
    assert ul.stats()["queued"] == 3


@pytest.mark.asyncio
async def test_record_never_raises_on_a_bad_row(writer):
    """A logging bug must not become a 500 on a request that otherwise worked."""
    ul.record(**a_row(requested_at=object()))    # not a datetime

    # Accepted into the queue; the write may fail later, but the caller is safe.
    assert ul.stats()["dropped"] == 0


def test_record_is_a_noop_before_startup():
    """Called with no queue (logging disabled, or app not started) it does nothing."""
    ul._queue = None
    ul.record(**a_row())            # must not raise


# ============================================================================
# The writer
# ============================================================================

@pytest.mark.asyncio
async def test_a_failing_write_is_counted_not_retried(writer, monkeypatch):
    """A retry queue that grows during an outage turns a logging problem into
    a memory problem, so failed batches are dropped."""
    def boom(rows):
        raise RuntimeError("database is down")

    monkeypatch.setattr(ul, "_insert_batch", boom)

    for _ in range(3):
        ul.record(**a_row())
    await asyncio.sleep(0.2)

    assert ul.stats()["failed"] == 3
    assert ul.stats()["written"] == 0
    assert ul._queue.empty(), "failed rows must not pile back up"


@pytest.mark.asyncio
async def test_shutdown_flushes_pending_rows(writer):
    """A rolling deploy must not silently lose the last batch."""
    for _ in range(4):
        ul.record(**a_row())

    ul._stopping.set()
    await asyncio.wait_for(ul._writer_task, timeout=2)

    assert sum(len(b) for b in writer) == 4
    ul._writer_task = None


@pytest.mark.asyncio
async def test_stats_report_pending_depth(writer):
    for _ in range(2):
        ul.record(**a_row())

    assert ul.stats()["pending"] == 2
    assert ul.stats()["enabled"] is True
