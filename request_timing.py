"""
Per-request timing breakdown.

The usage log's duration_ms is one end-to-end number. This module splits it,
so the dashboard can say where the time went:

    auth_ms     the API-key lookup (Redis, or Postgres on a cache miss)
    db_ms       time inside Postgres queries made by the route handler
    athena_ms   time inside Athena queries (start, polling, fetching results)

What is left over (duration - auth - db - athena) is the application itself:
Python, serialisation, building the response.

How it works
------------
The auth middleware calls begin() once per request, which stores a small
mutable Timing object in a ContextVar. Starlette and anyio copy the context
into the tasks and worker threads they spawn, and the copy still points at the
same object, so a query run in a threadpool thread adds to the right request.

Postgres time is captured with SQLAlchemy engine events registered once on the
Engine class, so every engine in the app is covered without touching any route.
Athena time is added by AthenaService.execute_query. Outside a request (the
usage log writer, startup jobs) no Timing is set and every call here is a
no-op, so background work is never attributed to a request.

Query time is summed, not wall-clock: two queries running in parallel threads
both count in full, so db_ms + athena_ms can exceed duration_ms.
"""

import threading
import time
import contextvars
from contextlib import contextmanager
from typing import Dict, Optional

_KINDS = ("auth", "db", "athena")


class Timing:
    """Accumulated seconds per kind for one request. Thread safe."""

    __slots__ = ("_seconds", "_lock")

    def __init__(self) -> None:
        self._seconds = {k: 0.0 for k in _KINDS}
        self._lock = threading.Lock()

    def add(self, kind: str, seconds: float) -> None:
        with self._lock:
            self._seconds[kind] += seconds

    def reset_queries(self) -> None:
        """Forget db/athena time, e.g. the lookups made while authenticating."""
        with self._lock:
            self._seconds["db"] = 0.0
            self._seconds["athena"] = 0.0

    def snapshot_ms(self) -> Dict[str, int]:
        with self._lock:
            return {f"{k}_ms": int(round(v * 1000)) for k, v in self._seconds.items()}


_current: contextvars.ContextVar = contextvars.ContextVar("request_timing", default=None)


def begin() -> Timing:
    """Start timing the current request. Call once, in the middleware."""
    timing = Timing()
    _current.set(timing)
    return timing


def current() -> Optional[Timing]:
    return _current.get()


def add(kind: str, seconds: float) -> None:
    timing = _current.get()
    if timing is not None:
        timing.add(kind, seconds)


@contextmanager
def timed(kind: str):
    """Time a block and credit it to the current request, if there is one."""
    start = time.perf_counter()
    try:
        yield
    finally:
        add(kind, time.perf_counter() - start)


# ----------------------------------------------------------------------------
# SQLAlchemy hooks
# ----------------------------------------------------------------------------

_hooks_installed = False
_START_KEY = "request_timing_starts"


def install_sqlalchemy_hooks() -> None:
    """Register query timing on every SQLAlchemy engine. Safe to call twice."""
    global _hooks_installed
    if _hooks_installed:
        return

    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    @event.listens_for(Engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):
        if _current.get() is not None:
            conn.info.setdefault(_START_KEY, []).append(time.perf_counter())

    @event.listens_for(Engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):
        starts = conn.info.get(_START_KEY)
        if starts:
            add("db", time.perf_counter() - starts.pop())

    @event.listens_for(Engine, "handle_error")
    def _error(exception_context):
        # after_cursor_execute does not fire for a failed statement; still
        # credit the time it took, and keep the start stack balanced.
        conn = exception_context.connection
        starts = conn.info.get(_START_KEY) if conn is not None else None
        if starts:
            add("db", time.perf_counter() - starts.pop())

    _hooks_installed = True
