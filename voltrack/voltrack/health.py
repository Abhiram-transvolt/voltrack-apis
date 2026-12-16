"""
Health endpoints for probes and uptime monitors. No login, no session, no project routing.

  GET /health/live/   The process is up and can answer. Checks nothing else, so a database or Redis
                      outage never makes a liveness probe restart healthy pods.
  GET /health/ready/  Can this pod serve users? Checks the database and Redis.
                        database down -> 503 (take the pod out of rotation)
                        Redis down    -> 200 with "degraded" (the app still works without it, and
                                         failing every pod at once would turn a cache outage into
                                         a full outage). Add ?strict=1 to get 503 for Redis too,
                                         for an alert or a manual check.

It is a middleware placed first in MIDDLEWARE rather than a normal view, so a request is answered
before the session, project routing, RBAC and action-log middleware run, and before the Host header
is validated (a probe that calls a pod by its IP would otherwise get a 400 from ALLOWED_HOSTS).
The response lists each check as "ok" or "fail" only. Errors go to the log, never to the caller.
"""
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

from django.core.cache import cache
from django.db import connection
from django.http import HttpResponse

logger = logging.getLogger(__name__)

LIVE_PATH = "/health/live/"
READY_PATH = "/health/ready/"
CHECK_TIMEOUT_SECONDS = 3  # shorter than the 5 s probe timeout, so the answer is 503, not a probe timeout

# At most this many checks run (or hang) at once. A probe that finds every slot busy gets "fail"
# straight away instead of queueing behind hung checks, so a stuck database cannot pile up threads.
MAX_INFLIGHT_CHECKS = 4
RESULT_CACHE_SECONDS = 2  # public endpoint: however many callers, dependencies are checked at most this often

_pool = ThreadPoolExecutor(max_workers=MAX_INFLIGHT_CHECKS, thread_name_prefix="health")
_slots = threading.BoundedSemaphore(MAX_INFLIGHT_CHECKS)
_result_lock = threading.Lock()
_last_result = {"at": 0.0, "checks": None}


def _check_database():
    # The pool thread keeps its own connection between probes (at most MAX_INFLIGHT_CHECKS in total),
    # so a probe does not open a new connection each time. A failed one is closed and reopened next time.
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        connection.close()
        raise


def _check_redis():
    cache.set("health:ping", "1", 10)
    if cache.get("health:ping") != "1":
        raise RuntimeError("cache did not return the value just written")


def _run(name, check):
    """'ok' or 'fail'. A hung dependency counts as a failure after CHECK_TIMEOUT_SECONDS."""
    if not _slots.acquire(blocking=False):
        logger.error("Health check %s skipped: %s earlier checks are still running", name, MAX_INFLIGHT_CHECKS)
        return "fail"

    def guarded():
        try:
            check()
        finally:
            _slots.release()  # freed when the check really ends, even if the probe gave up waiting

    try:
        future = _pool.submit(guarded)
    except Exception:
        _slots.release()
        raise
    try:
        future.result(timeout=CHECK_TIMEOUT_SECONDS)
        return "ok"
    except FutureTimeout:
        logger.error("Health check %s timed out after %ss", name, CHECK_TIMEOUT_SECONDS)
    except Exception as exc:
        logger.error("Health check %s failed: %s", name, exc)
    return "fail"


def _recent_checks():
    """Run the checks, or reuse the answer from the last RESULT_CACHE_SECONDS. One caller runs them
    while the others wait for that result, so repeated hits to this public URL cost almost nothing."""
    with _result_lock:
        if _last_result["checks"] is not None and time.monotonic() - _last_result["at"] < RESULT_CACHE_SECONDS:
            return dict(_last_result["checks"])
        checks = {"database": _run("database", _check_database), "redis": _run("redis", _check_redis)}
        _last_result.update(at=time.monotonic(), checks=checks)
        return dict(checks)


def _json(payload, status=200):
    response = HttpResponse(json.dumps(payload), status=status, content_type="application/json")
    response["Cache-Control"] = "no-store"
    return response


class HealthCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        if path not in (LIVE_PATH, READY_PATH) or request.method not in ("GET", "HEAD"):
            return self.get_response(request)

        if path == LIVE_PATH:
            return _json({"status": "ok"})

        started = time.monotonic()
        checks = _recent_checks()
        strict = request.GET.get("strict") == "1"

        if checks["database"] == "fail" or (strict and checks["redis"] == "fail"):
            status, code = "fail", 503
        elif checks["redis"] == "fail":
            status, code = "degraded", 200
        else:
            status, code = "ok", 200

        return _json(
            {"status": status, "checks": checks, "elapsed_ms": round((time.monotonic() - started) * 1000)},
            status=code,
        )
