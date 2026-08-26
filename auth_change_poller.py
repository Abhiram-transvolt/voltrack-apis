"""
Auth Change Poller

Closes the gap the Django admin's post_save signal can't reach: a raw SQL
edit to tmpl_api_auth (pgAdmin, psql, a script) never goes through Django's
ORM, so that signal never fires. Without this, such an edit would sit stale
in the Redis cache until the 24h backstop TTL happened to expire.

Why polling, not LISTEN/NOTIFY
-------------------------------
LISTEN/NOTIFY was the first approach here and it does not work in this
environment: VOLTRACK_PROD_DB_URL connects through PgBouncer on port 6432,
and cross-session NOTIFY delivery does not survive PgBouncer's connection
pooling — a LISTEN registered on one pooled backend connection is invisible
to a NOTIFY that lands on a different one, which is exactly what happens
between two independent client sessions (verified live: a self-notify on one
connection succeeded, a notify from a second connection was never received).
Deploying that would have looked correct in a quick manual test and failed
silently under real, concurrent traffic.

Polling has no such requirement — every check is a normal query through
whatever pooled connection is available, so it works regardless of pooling
mode. The trade-off is latency bounded by the poll interval (default 10s)
rather than near-instant delivery. For a background safety net behind the
Django signal (which is instant, and remains the primary path for anything
done through the admin panel), that trade-off is the right one.

What it does
------------
Every interval, fetches {access_key: md5(whole_row_as_text)} for every token
and diffs it against the previous poll's snapshot:
    - a key with a different hash than last time  -> content changed, invalidate
    - a key present before, missing now           -> row deleted, invalidate
    - a key new this poll                          -> no cache entry can exist
                                                       for it yet, nothing to do
Also bumps authcfg:version whenever any of the above happens, as the same
coarse backstop the Django signal relies on.

A full-row hash, not a `count + MAX(updated_at)` comparison: this table has
no trigger maintaining `updated_at`, so a raw UPDATE that doesn't explicitly
set it (an easy thing to forget in a one-off pgAdmin fix) would otherwise be
invisible to a timestamp-based check. Hashing the whole row catches any
column changing, from any source, regardless of what it remembered to touch.
Cheap at this table's size — the whole table is fetched every poll, not just
a delta.
"""

import os
import time
import hashlib
import logging
import threading
from typing import Optional

import psycopg2
import redis as sync_redis
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# psycopg2.connect() takes a plain postgresql:// DSN; VOLTRACK_PROD_DB_URL is
# SQLAlchemy-style (postgresql+psycopg2://), so the driver suffix is stripped.
_raw_url = os.getenv("VOLTRACK_PROD_DB_URL")
DATABASE_URL = _raw_url.replace("postgresql+psycopg2://", "postgresql://") if _raw_url else None

POLL_INTERVAL_SECONDS = float(os.getenv("AUTH_POLL_INTERVAL_SECONDS", "10"))

_thread: Optional[threading.Thread] = None
_stop_event: Optional[threading.Event] = None
_redis: Optional["sync_redis.Redis"] = None

_stats = {"polls": 0, "changes_detected": 0, "keys_invalidated": 0, "errors": 0, "started_at": None}


def _get_sync_redis() -> "sync_redis.Redis":
    global _redis
    if _redis is None:
        _redis = sync_redis.Redis(
            host=os.environ.get("REDIS_HOST", "localhost"),
            port=int(os.environ.get("REDIS_PORT", "6379")),
            db=int(os.environ.get("REDIS_DB", "0")),
            password=os.environ.get("REDIS_PASSWORD") or None,
            decode_responses=True,
            socket_timeout=2,
            socket_connect_timeout=2,
        )
    return _redis


def _invalidate(access_key: str) -> None:
    if not access_key:
        return
    r = _get_sync_redis()
    key_hash = hashlib.sha256(access_key.encode("utf-8")).hexdigest()
    r.delete(f"auth:key:{key_hash}")
    _stats["keys_invalidated"] += 1


def _bump_version() -> None:
    _get_sync_redis().incr("authcfg:version")


def _snapshot(conn) -> dict:
    """{access_key: md5(whole row)} for every token, in one query."""
    with conn.cursor() as cur:
        cur.execute("SELECT access_key, md5(t::text) FROM tmpl_api_auth t")
        return dict(cur.fetchall())


def _check_once(conn, last_snapshot: Optional[dict]) -> dict:
    """One poll cycle. Returns the new snapshot to diff against next time."""
    current = _snapshot(conn)

    if last_snapshot is None:
        return current  # first run: establish the baseline, nothing to diff yet

    changed_keys = []

    for access_key, row_hash in current.items():
        if last_snapshot.get(access_key) != row_hash:
            changed_keys.append(access_key)  # new row or content changed

    deleted_keys = [k for k in last_snapshot if k not in current]

    if not changed_keys and not deleted_keys:
        return current  # no change

    _stats["changes_detected"] += 1

    for access_key in changed_keys:
        # A brand-new row has no cache entry to invalidate, but deleting a
        # key that was never cached is harmless, so no need to distinguish.
        _invalidate(access_key)
    for access_key in deleted_keys:
        _invalidate(access_key)

    _bump_version()

    logger.info(
        "tmpl_api_auth changed (%d row(s) changed/added, %d deleted), cache invalidated",
        len(changed_keys), len(deleted_keys)
    )

    return current


def _poll_loop(stop_event: threading.Event) -> None:
    last_snapshot: Optional[dict] = None
    conn = None

    _stats["started_at"] = time.time()

    while not stop_event.is_set():
        try:
            if conn is None or conn.closed:
                conn = psycopg2.connect(DATABASE_URL)
                conn.autocommit = True
                logger.info("Auth change poller connected")

            last_snapshot = _check_once(conn, last_snapshot)
            _stats["polls"] += 1

        except Exception as e:
            _stats["errors"] += 1
            logger.warning("Auth change poll failed, will retry: %s", e)
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None

        stop_event.wait(POLL_INTERVAL_SECONDS)

    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    logger.info("Auth change poller stopped")


def start() -> None:
    """Start the background poller thread. Safe to call once at startup."""
    global _thread, _stop_event

    if not DATABASE_URL:
        logger.warning("VOLTRACK_PROD_DB_URL not set, auth change poller disabled")
        return
    if _thread is not None:
        return

    _stop_event = threading.Event()
    _thread = threading.Thread(
        target=_poll_loop, args=(_stop_event,),
        name="auth-change-poller", daemon=True,
    )
    _thread.start()


def stop(timeout: float = 5.0) -> None:
    global _thread, _stop_event
    if _stop_event is not None:
        _stop_event.set()
    if _thread is not None:
        _thread.join(timeout=timeout)
    _thread = _stop_event = None


def is_alive() -> bool:
    return _thread is not None and _thread.is_alive()


def stats() -> dict:
    return {**_stats, "alive": is_alive(), "poll_interval_seconds": POLL_INTERVAL_SECONDS}
