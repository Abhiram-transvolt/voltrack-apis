"""
API Usage Log Service

Records one row per request into tmpl_api_usage_log, without putting a database
write on the request path.

How it stays off the hot path
-----------------------------
The middleware calls record(), which does nothing but drop a tuple onto a
bounded in-memory queue and return. A single background task drains that queue
and writes batched multi-row INSERTs from a worker thread.

Three rules make this safe:

  1. record() never awaits, never blocks and never raises. If the queue is full
     the row is dropped and counted. Losing usage rows is always preferable to
     slowing down or failing a real request.
  2. The writer owns a small dedicated connection pool, so log writes can never
     starve the auth pool of connections.
  3. The queue is flushed on shutdown, so a rolling deploy does not silently
     lose the last batch.

A hard kill (SIGKILL, OOM) loses at most one unflushed batch. That is an
accepted trade for usage analytics.

Note: tmpl_api_usage_log is RANGE partitioned by day. An INSERT whose
requested_at falls outside every existing partition FAILS, it is not routed
anywhere. Partitions must be created ahead of time, see check_partition_runway().
"""

import os
import time
import asyncio
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from sqlalchemy import create_engine, text
from starlette.concurrency import run_in_threadpool
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# ============================================================================
# Configuration
# ============================================================================

USAGE_LOG_ENABLED = os.getenv("USAGE_LOG_ENABLED", "true").lower() == "true"

# Bounded on purpose. At the default flush settings this holds several seconds
# of traffic; if it fills, the database is not keeping up and shedding rows is
# the correct response.
QUEUE_SIZE = int(os.getenv("USAGE_LOG_QUEUE_SIZE", "10000"))

# Rows per INSERT, and the longest a row waits before being written.
BATCH_SIZE = int(os.getenv("USAGE_LOG_BATCH_SIZE", "500"))
FLUSH_INTERVAL = float(os.getenv("USAGE_LOG_FLUSH_INTERVAL", "2.0"))

# Unmatched paths collapse to one value. A scanner probing random URLs would
# otherwise create an unbounded number of distinct endpoint strings, which
# breaks the summary rollup, the exact thing endpoint templates prevent.
UNMATCHED_ENDPOINT = "<unmatched>"

DATABASE_URL = os.getenv("VOLTRACK_PROD_DB_URL")

_INSERT = text("""
    INSERT INTO tmpl_api_usage_log
        (user_id, username, method, endpoint, status_code, duration_ms, requested_at)
    VALUES
        (:user_id, :username, :method, :endpoint, :status_code, :duration_ms, :requested_at)
""")

# Used instead of _INSERT once sql/001_usage_log_timing_columns.sql has been
# applied. Chosen at startup (see _detect_timing_columns), so the API keeps
# logging, just without the breakdown, if the migration has not run yet.
_INSERT_TIMED = text("""
    INSERT INTO tmpl_api_usage_log
        (user_id, username, method, endpoint, status_code, duration_ms, requested_at,
         auth_ms, db_ms, athena_ms, response_bytes)
    VALUES
        (:user_id, :username, :method, :endpoint, :status_code, :duration_ms, :requested_at,
         :auth_ms, :db_ms, :athena_ms, :response_bytes)
""")

_TIMING_COLUMNS = ("auth_ms", "db_ms", "athena_ms", "response_bytes")
_has_timing_columns = False

_engine = None
_queue: Optional[asyncio.Queue] = None
_writer_task: Optional[asyncio.Task] = None
_stopping: Optional[asyncio.Event] = None

_stats = {"queued": 0, "written": 0, "dropped": 0, "failed": 0}


# ============================================================================
# Lifecycle
# ============================================================================

async def init_usage_log() -> None:
    """Create the queue, the writer's connection pool, and start the drain task."""
    global _engine, _queue, _writer_task, _stopping

    if not USAGE_LOG_ENABLED:
        logger.info("Usage logging is disabled")
        return

    if not DATABASE_URL:
        logger.warning("VOLTRACK_PROD_DB_URL is not set, usage logging disabled")
        return

    # A small pool of its own. Logging is bursty and must never compete with
    # authentication for connections.
    _engine = create_engine(
        DATABASE_URL,
        pool_pre_ping=True,
        pool_size=2,
        max_overflow=2,
        pool_recycle=1800,
        # Startup runs two synchronous checks on this engine. Without a
        # connect timeout an unreachable database (VPN down, host asleep)
        # leaves the OS default of a minute or more per call, which freezes the
        # event loop and the whole API's startup.
        connect_args={"connect_timeout": 5},
    )

    _detect_timing_columns()

    _queue = asyncio.Queue(maxsize=QUEUE_SIZE)
    _stopping = asyncio.Event()
    _writer_task = asyncio.create_task(_writer_loop(), name="usage-log-writer")

    logger.info(
        "Usage logging started (queue=%d batch=%d flush=%.1fs)",
        QUEUE_SIZE, BATCH_SIZE, FLUSH_INTERVAL
    )


def _detect_timing_columns() -> None:
    """Record whether the optional timing columns exist on the log table."""
    global _has_timing_columns
    try:
        with _engine.connect() as conn:
            found = {
                r[0] for r in conn.execute(text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'tmpl_api_usage_log' AND column_name = ANY(:cols)"
                ), {"cols": list(_TIMING_COLUMNS)})
            }
        _has_timing_columns = found == set(_TIMING_COLUMNS)
    except Exception as e:
        _has_timing_columns = False
        logger.warning("Could not check for usage log timing columns: %s", e)

    if _has_timing_columns:
        logger.info("Usage log timing breakdown enabled")
    else:
        logger.info("Usage log timing columns not found, logging without the breakdown "
                    "(apply sql/001_usage_log_timing_columns.sql to enable)")


async def close_usage_log() -> None:
    """Stop accepting rows, flush whatever is queued, and dispose the pool."""
    global _engine, _queue, _writer_task, _stopping

    if _writer_task is None:
        return

    _stopping.set()
    try:
        await asyncio.wait_for(_writer_task, timeout=10)
    except asyncio.TimeoutError:
        logger.warning("Usage log writer did not drain in time, cancelling")
        _writer_task.cancel()
    except Exception as e:
        logger.warning("Usage log writer stopped with an error: %s", e)

    if _engine is not None:
        _engine.dispose()

    logger.info("Usage logging stopped (%s)", stats())

    _engine = _queue = _writer_task = _stopping = None


def stats() -> Dict[str, Any]:
    """Counters for observability. Exposed on /health."""
    return {
        **_stats,
        "pending": _queue.qsize() if _queue is not None else 0,
        "enabled": USAGE_LOG_ENABLED and _queue is not None,
        "timing_columns": _has_timing_columns,
    }


# ============================================================================
# Recording
# ============================================================================

def record(
    *,
    user_id: Optional[int],
    username: Optional[str],
    method: str,
    endpoint: str,
    status_code: int,
    duration_ms: int,
    requested_at: datetime,
    auth_ms: Optional[int] = None,
    db_ms: Optional[int] = None,
    athena_ms: Optional[int] = None,
    response_bytes: Optional[int] = None,
) -> None:
    """
    Queue one request for logging.

    Deliberately synchronous, non-blocking and exception-free: this is called
    on every request and must add no measurable latency. A full queue drops the
    row rather than applying backpressure to live traffic.
    """
    if _queue is None:
        return

    try:
        _queue.put_nowait({
            "user_id": user_id,
            "username": username,
            "method": method,
            "endpoint": endpoint,
            "status_code": status_code,
            "duration_ms": duration_ms,
            "requested_at": requested_at,
            "auth_ms": auth_ms,
            "db_ms": db_ms,
            "athena_ms": athena_ms,
            "response_bytes": response_bytes,
        })
        _stats["queued"] += 1
    except asyncio.QueueFull:
        _stats["dropped"] += 1
        # One line per 1000 drops, so a sustained overflow cannot itself
        # become the performance problem.
        if _stats["dropped"] % 1000 == 1:
            logger.warning(
                "Usage log queue full, dropped %d row(s) so far", _stats["dropped"]
            )
    except Exception:
        # Never let logging break a request.
        _stats["dropped"] += 1


# ============================================================================
# Background writer
# ============================================================================

async def _writer_loop() -> None:
    """Drain the queue into batched INSERTs until asked to stop."""
    batch: List[Dict[str, Any]] = []
    deadline = time.monotonic() + FLUSH_INTERVAL

    while True:
        draining = _stopping.is_set()

        try:
            timeout = 0.05 if draining else max(deadline - time.monotonic(), 0.01)
            batch.append(await asyncio.wait_for(_queue.get(), timeout=timeout))
        except asyncio.TimeoutError:
            pass
        except asyncio.CancelledError:
            break

        # Take everything already waiting, up to a full batch.
        while len(batch) < BATCH_SIZE:
            try:
                batch.append(_queue.get_nowait())
            except asyncio.QueueEmpty:
                break

        if batch and (len(batch) >= BATCH_SIZE or time.monotonic() >= deadline or draining):
            await _flush(batch)
            batch = []
            deadline = time.monotonic() + FLUSH_INTERVAL

        if draining and _queue.empty():
            break

    if batch:
        await _flush(batch)


async def _flush(rows: List[Dict[str, Any]]) -> None:
    """Write one batch. SQLAlchemy is blocking, so it runs in a worker thread."""
    try:
        await run_in_threadpool(_insert_batch, rows)
        _stats["written"] += len(rows)
    except Exception as e:
        _stats["failed"] += len(rows)
        # Dropped, never retried. A retry queue that grows during an outage
        # would turn a logging problem into a memory problem.
        _log_write_failure(len(rows), e)


_WRITE_ERROR_LOG_INTERVAL = 60.0  # seconds between repeated failure lines
_last_write_error_log = 0.0
_write_errors_suppressed = 0


def _log_write_failure(row_count: int, exc: Exception) -> None:
    """
    One short line per failure, at most once a minute. str(exc) on a SQLAlchemy
    error embeds the full INSERT and every row's parameters, and a persistent
    cause (e.g. no partition for today) fails on every flush.
    """
    global _last_write_error_log, _write_errors_suppressed

    now = time.monotonic()
    if now - _last_write_error_log < _WRITE_ERROR_LOG_INTERVAL:
        _write_errors_suppressed += row_count
        return

    cause = getattr(exc, "orig", None) or exc
    reason = (str(cause).strip().splitlines() or [type(cause).__name__])[0]
    extra = f" (+{_write_errors_suppressed} more since last report)" if _write_errors_suppressed else ""
    logger.error("Failed to write %d usage log row(s)%s: %s", row_count, extra, reason)

    _last_write_error_log = now
    _write_errors_suppressed = 0


def _insert_batch(rows: List[Dict[str, Any]]) -> None:
    if _has_timing_columns:
        statement = _INSERT_TIMED
    else:
        statement = _INSERT
        rows = [{k: v for k, v in row.items() if k not in _TIMING_COLUMNS} for row in rows]
    with _engine.begin() as conn:
        conn.execute(statement, rows)


# ============================================================================
# Partition safety
# ============================================================================

def check_partition_runway(min_days: int = 3) -> Optional[int]:
    """
    Return how many days of partitions remain, or None if it cannot be checked.

    tmpl_api_usage_log is partitioned by day. If partitions run out, every
    INSERT fails, so this is checked at startup and warns loudly while there is
    still time to act.
    """
    if _engine is None:
        return None

    query = text("""
        SELECT MAX(SUBSTRING(c.relname FROM '\\d{4}_\\d{2}_\\d{2}$'))
        FROM pg_class p
        JOIN pg_inherits i ON i.inhparent = p.oid
        JOIN pg_class c ON c.oid = i.inhrelid
        WHERE p.relname = 'tmpl_api_usage_log'
    """)

    try:
        with _engine.connect() as conn:
            latest = conn.execute(query).scalar()
    except Exception as e:
        logger.warning("Could not check usage log partition runway: %s", e)
        return None

    if not latest:
        logger.error(
            "tmpl_api_usage_log has NO partitions. Every usage log INSERT will fail."
        )
        return 0

    last_day = datetime.strptime(latest, "%Y_%m_%d").date()
    days_left = (last_day - datetime.now(timezone.utc).date()).days

    if days_left < min_days:
        logger.error(
            "tmpl_api_usage_log partitions run out in %d day(s) (last: %s). "
            "Create more or usage logging will start failing.",
            days_left, last_day
        )
    else:
        logger.info(
            "tmpl_api_usage_log partitions available for %d more day(s) (last: %s)",
            days_left, last_day
        )

    return days_left
