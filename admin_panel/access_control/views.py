"""
API performance pages, served inside the admin at /admin/performance/.

Read-only. Reads the usage tables the API already fills (tmpl_api_usage_log
and the daily tmpl_api_usage_summary) straight from the 'voltrack' database
with plain SQL, so no models, no migrations and nothing written.

Tabs (?view=)
  endpoints  per-endpoint latency, status-code breakdown, latest failures
  users      per-client (API key) latency, errors and throttling
  slowest    the individual slowest requests in the window
  traffic    requests and latency over time

Windows
  1h, 24h   raw log, so p95 is exact across all users. Always filtered on
            requested_at so Postgres prunes to the matching day partitions.
  7d        raw log too (exact p95). Custom ranges up to 7 days likewise.
  30d, all  daily summary (completed days; the rollup buckets days in UTC), falling back to the raw log when
            nothing has been rolled up. Averages are request-weighted.
            p95 cannot be merged across days or users, so tables show the
            worst per-day p95 and say so. The summary has no 401s (it only
            keeps rows with a resolved user) and no per-request detail, so the
            "slowest" tab and the failure list always read the raw log.
"""

import copy
import hashlib
import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from django.contrib import admin
from django.core.cache import cache
from django.db import connections
from django.shortcuts import render

WINDOWS = {
    "1h": ("Last hour", timedelta(hours=1), "log"),
    "24h": ("Last 24 hours", timedelta(hours=24), "log"),
    "7d": ("Last 7 days", timedelta(days=7), "log"),
    "30d": ("Last 30 days", timedelta(days=30), "summary"),
    "all": ("All time", timedelta(days=3650), "summary"),
}
# A range this short is answered from the raw log, so p95 is exact. Longer
# ranges use the daily summary. The raw log only ever holds about two weeks
# (older days are dropped once rolled up), so it stays cheap to scan.
RAW_LOG_MAX_SPAN = timedelta(days=7)
SORT_KEYS = {"slowest": "avg_ms", "p95": "p95_ms", "busiest": "requests", "errors": "error_pct",
             "heaviest": "total_ms"}  # heaviest = requests x latency, i.e. total time spent

# Health thresholds, overridable per environment. Latency is judged on p95
# where it is exact (raw log) and on the average where only the daily summary
# is available, since the summary p95 is a worst-case figure. Endpoints with
# very few requests are not coloured on latency, one slow call is not a trend.
P95_WARN_MS = int(os.environ.get("PERF_P95_WARN_MS", "2000"))
P95_BAD_MS = int(os.environ.get("PERF_P95_BAD_MS", "5000"))
AVG_WARN_MS = int(os.environ.get("PERF_AVG_WARN_MS", "1000"))
AVG_BAD_MS = int(os.environ.get("PERF_AVG_BAD_MS", "2500"))
ERR_WARN_PCT = float(os.environ.get("PERF_ERR_WARN_PCT", "1"))
ERR_BAD_PCT = float(os.environ.get("PERF_ERR_BAD_PCT", "5"))
MIN_REQUESTS = int(os.environ.get("PERF_MIN_REQUESTS", "5"))
REGRESSION_PCT = 50   # "slower than the previous period" threshold
REGRESSION_MIN_REQUESTS = 20
SLO_MS = int(os.environ.get("PERF_SLO_MS", "2000"))          # a request is "good" if faster than this...
SLO_TARGET_PCT = float(os.environ.get("PERF_SLO_TARGET_PCT", "99"))   # ...and not a 5xx, for this share of requests
WOW_PCT = int(os.environ.get("PERF_WOW_PCT", "30"))          # p95 worse than last week by this much = regression
VIEWS = [
    ("endpoints", "Endpoints"),
    ("insights", "Insights"),
    ("users", "Users"),
    ("requests", "Requests"),
    ("slowest", "Slowest requests"),
    ("traffic", "Traffic over time"),
]
ROW_LIMIT = 50

# Everything the dashboard shows is in IST. India has no daylight saving, so a
# fixed offset is exact and needs no tz database (absent on some Windows setups).
IST = timezone(timedelta(hours=5, minutes=30), "IST")


_timing_cache = {"at": 0.0, "ok": False}


def _timing_columns_exist():
    """Do the optional timing columns exist? Cached for a minute."""
    if time.monotonic() - _timing_cache["at"] > 60:
        try:
            n = _rows(
                "SELECT COUNT(*) AS n FROM information_schema.columns "
                "WHERE table_name = 'tmpl_api_usage_log' "
                "AND column_name IN ('auth_ms', 'db_ms', 'athena_ms', 'response_bytes')", [])[0]["n"]
            _timing_cache["ok"] = n == 4
        except Exception:
            _timing_cache["ok"] = False
        _timing_cache["at"] = time.monotonic()
    return _timing_cache["ok"]


def _timing_agg():
    """Aggregate expressions for the breakdown, or NULLs if the columns are absent."""
    if _timing_columns_exist():
        return """,
               ROUND(AVG(auth_ms))::int                             AS avg_auth,
               ROUND(AVG(db_ms))::int                               AS avg_db,
               ROUND(AVG(athena_ms))::int                           AS avg_athena,
               ROUND(AVG(duration_ms) FILTER (WHERE auth_ms IS NOT NULL))::int AS avg_timed,
               ROUND(AVG(response_bytes))::bigint                   AS avg_bytes"""
    return """,
               NULL::int AS avg_auth, NULL::int AS avg_db, NULL::int AS avg_athena,
               NULL::int AS avg_timed, NULL::bigint AS avg_bytes"""


def _rows(sql, params):
    with connections["voltrack"].cursor() as cur:
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def _user_clause(user_id, column="user_id"):
    return (f" AND {column} = %s", [user_id]) if user_id else ("", [])


# Extra filters that only the raw log can answer (the daily summary has no
# method or status code). A plain tuple so it can be part of a cache key.
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
STATUS_FILTERS = {"ok": "Success (below 400)", "2xx": "2xx", "4xx": "4xx", "5xx": "5xx",
                  "error": "Any error (400+)"}
NO_FLT = ("", "", 0, 0)   # (method, status class, min_ms, exact status code)


def _flt_clause(flt):
    method, status, min_ms, code = flt
    sql, params = "", []
    if method:
        sql += " AND method = %s"
        params.append(method)
    ranges = {"ok": "status_code < 400", "2xx": "status_code >= 200 AND status_code < 300",
              "4xx": "status_code >= 400 AND status_code < 500", "5xx": "status_code >= 500",
              "error": "status_code >= 400"}
    if status in ranges:
        sql += f" AND {ranges[status]}"
    if min_ms:
        sql += " AND duration_ms >= %s"
        params.append(min_ms)
    if code:
        sql += " AND status_code = %s"
        params.append(code)
    return sql, params


# ---------------------------------------------------------------- endpoints

def _endpoints_log(since, until, search, user_id, flt=NO_FLT):
    uc, up = _user_clause(user_id)
    fc, fp = _flt_clause(flt)
    return _rows(
        f"""
        SELECT endpoint,
               COUNT(*)                                             AS requests,
               ROUND(AVG(duration_ms))::int                         AS avg_ms,
               PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY duration_ms)::int AS p50_ms,
               PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)::int AS p95_ms,
               PERCENTILE_CONT(0.99) WITHIN GROUP (ORDER BY duration_ms)::int AS p99_ms,
               MAX(duration_ms)                                     AS max_ms,
               SUM(duration_ms)::bigint                             AS total_ms,
               ROUND(100.0 * COUNT(*) FILTER (WHERE status_code >= 500) / COUNT(*), 1) AS error_pct,
               COUNT(*) FILTER (WHERE status_code >= 400 AND status_code < 500
                                  AND status_code NOT IN (401, 403, 429)) AS c4xx,
               COUNT(*) FILTER (WHERE status_code IN (401, 403))    AS c401_403,
               COUNT(*) FILTER (WHERE status_code = 429)            AS throttled,
               COUNT(*) FILTER (WHERE status_code >= 500)           AS c5xx{_timing_agg()}
        FROM tmpl_api_usage_log
        WHERE requested_at >= %s AND requested_at < %s AND endpoint ILIKE %s{uc}{fc}
        GROUP BY endpoint
        """,
        [since, until, f"%{search}%", *up, *fp],
    )


def _endpoints_summary(since, until, search, user_id):
    uc, up = _user_clause(user_id)
    return _rows(
        f"""
        SELECT endpoint,
               SUM(request_count)::bigint                                   AS requests,
               ROUND(SUM(total_duration_ms)::numeric / NULLIF(SUM(request_count), 0))::int AS avg_ms,
               NULL::int                                                    AS p50_ms,
               MAX(p95_duration_ms)                                         AS p95_ms,
               NULL::int                                                    AS p99_ms,
               MAX(max_duration_ms)                                         AS max_ms,
               SUM(total_duration_ms)::bigint                               AS total_ms,
               ROUND(100.0 * SUM(error_count) / NULLIF(SUM(request_count), 0), 1) AS error_pct,
               NULL::bigint                                                 AS c4xx,
               SUM(blocked_count)::bigint                                   AS c401_403,
               SUM(throttled_count)::bigint                                 AS throttled,
               SUM(error_count)::bigint                                     AS c5xx,
               NULL::int AS avg_auth, NULL::int AS avg_db, NULL::int AS avg_athena,
               NULL::int AS avg_timed, NULL::bigint AS avg_bytes
        FROM tmpl_api_usage_summary
        WHERE usage_date >= %s AND usage_date <= %s AND endpoint ILIKE %s{uc}
        GROUP BY endpoint
        """,
        [since.date(), until.date(), f"%{search}%", *up],
    )


def _trend(endpoint, user_id):
    """Daily avg and worst-user p95 for one endpoint over 30 days, from the summary."""
    since = (datetime.now(timezone.utc) - timedelta(days=30)).date()
    uc, up = _user_clause(user_id)
    return _rows(
        f"""
        SELECT usage_date,
               SUM(request_count)::bigint AS requests,
               ROUND(SUM(total_duration_ms)::numeric / NULLIF(SUM(request_count), 0))::int AS avg_ms,
               MAX(p95_duration_ms) AS p95_ms
        FROM tmpl_api_usage_summary
        WHERE endpoint = %s AND usage_date >= %s{uc}
        GROUP BY usage_date ORDER BY usage_date
        """,
        [endpoint, since, *up],
    )


def _failures(since, until, search, user_id, endpoint, flt=NO_FLT):
    """Latest requests that did not succeed, always from the raw log."""
    uc, up = _user_clause(user_id)
    ec, ep = (" AND endpoint = %s", [endpoint]) if endpoint else ("", [])
    fc, fp = _flt_clause(flt)
    return _rows(
        f"""
        SELECT requested_at, username, method, endpoint, status_code, duration_ms
        FROM tmpl_api_usage_log
        WHERE requested_at >= %s AND requested_at < %s AND status_code >= 400 AND endpoint ILIKE %s{uc}{ec}{fc}
        ORDER BY requested_at DESC
        LIMIT 25
        """,
        [since, until, f"%{search}%", *up, *ep, *fp],
    )


# -------------------------------------------------------------------- users

def _users_log(since, until, search, flt=NO_FLT):
    fc, fp = _flt_clause(flt)
    return _rows(
        f"""
        SELECT user_id, COALESCE(MAX(username), '(unauthenticated)') AS username,
               COUNT(*)                                             AS requests,
               SUM(duration_ms)::bigint                             AS total_ms,
               ROUND(AVG(duration_ms))::int                         AS avg_ms,
               PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)::int AS p95_ms,
               MAX(duration_ms)                                     AS max_ms,
               ROUND(100.0 * COUNT(*) FILTER (WHERE status_code >= 500) / COUNT(*), 1) AS error_pct,
               COUNT(*) FILTER (WHERE status_code >= 400 AND status_code < 500
                                  AND status_code NOT IN (401, 403, 429)) AS c4xx,
               COUNT(*) FILTER (WHERE status_code IN (401, 403))    AS c401_403,
               COUNT(*) FILTER (WHERE status_code = 429)            AS throttled,
               COUNT(*) FILTER (WHERE status_code >= 500)           AS c5xx,
               COUNT(DISTINCT endpoint)                             AS endpoints
        FROM tmpl_api_usage_log
        WHERE requested_at >= %s AND requested_at < %s AND COALESCE(username, '') ILIKE %s{fc}
        GROUP BY user_id
        """,
        [since, until, f"%{search}%", *fp],
    )


def _users_summary(since, until, search):
    return _rows(
        """
        SELECT user_id, MAX(username)                               AS username,
               SUM(request_count)::bigint                           AS requests,
               SUM(total_duration_ms)::bigint                       AS total_ms,
               ROUND(SUM(total_duration_ms)::numeric / NULLIF(SUM(request_count), 0))::int AS avg_ms,
               MAX(p95_duration_ms)                                 AS p95_ms,
               MAX(max_duration_ms)                                 AS max_ms,
               ROUND(100.0 * SUM(error_count) / NULLIF(SUM(request_count), 0), 1) AS error_pct,
               NULL::bigint                                         AS c4xx,
               SUM(blocked_count)::bigint                           AS c401_403,
               SUM(throttled_count)::bigint                         AS throttled,
               SUM(error_count)::bigint                             AS c5xx,
               COUNT(DISTINCT endpoint)                             AS endpoints
        FROM tmpl_api_usage_summary
        WHERE usage_date >= %s AND usage_date <= %s AND COALESCE(username, '') ILIKE %s
        GROUP BY user_id
        """,
        [since.date(), until.date(), f"%{search}%"],
    )


# ------------------------------------------------------------------ slowest

def _slowest_cols():
    if _timing_columns_exist():
        return ", auth_ms, db_ms, athena_ms, response_bytes"
    return (", NULL::int AS auth_ms, NULL::int AS db_ms, NULL::int AS athena_ms, "
            "NULL::bigint AS response_bytes")


def _slowest(since, until, search, user_id, flt=NO_FLT):
    uc, up = _user_clause(user_id)
    fc, fp = _flt_clause(flt)
    return _rows(
        f"""
        SELECT requested_at, username, method, endpoint, status_code, duration_ms{_slowest_cols()}
        FROM tmpl_api_usage_log
        WHERE requested_at >= %s AND requested_at < %s AND endpoint ILIKE %s{uc}{fc}
        ORDER BY duration_ms DESC
        LIMIT {ROW_LIMIT}
        """,
        [since, until, f"%{search}%", *up, *fp],
    )


# ----------------------------------------------------------------- insights

def _heatmap(since, until, user_id, flt=NO_FLT):
    """Requests and p95 by weekday and hour of day (IST), from the raw log."""
    uc, up = _user_clause(user_id)
    fc, fp = _flt_clause(flt)
    return _rows(
        f"""
        SELECT EXTRACT(ISODOW FROM requested_at AT TIME ZONE 'Asia/Kolkata')::int AS dow,
               EXTRACT(HOUR   FROM requested_at AT TIME ZONE 'Asia/Kolkata')::int AS hour,
               COUNT(*)                                                            AS requests,
               ROUND(AVG(duration_ms))::int                                        AS avg_ms,
               PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)::int      AS p95_ms
        FROM tmpl_api_usage_log
        WHERE requested_at >= %s AND requested_at < %s{uc}{fc}
        GROUP BY 1, 2
        """,
        [since, until, *up, *fp],
    )


def _slo_wow(now, user_id):
    """Per endpoint: this 7 days against the 7 before, with SLO attainment.

    A request is good when it is quicker than SLO_MS and not a 5xx.
    """
    uc, up = _user_clause(user_id)
    mid, start = now - timedelta(days=7), now - timedelta(days=14)
    return _rows(
        f"""
        SELECT endpoint,
               COUNT(*) FILTER (WHERE requested_at >= %s)                              AS requests,
               COUNT(*) FILTER (WHERE requested_at >= %s AND duration_ms <= %s
                                  AND status_code < 500)                               AS good,
               ROUND(AVG(duration_ms) FILTER (WHERE requested_at >= %s))::int          AS avg_ms,
               PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)
                    FILTER (WHERE requested_at >= %s)::int                             AS p95_ms,
               COUNT(*) FILTER (WHERE requested_at < %s)                               AS prev_requests,
               ROUND(AVG(duration_ms) FILTER (WHERE requested_at < %s))::int           AS prev_avg_ms,
               PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)
                    FILTER (WHERE requested_at < %s)::int                              AS prev_p95_ms
        FROM tmpl_api_usage_log
        WHERE requested_at >= %s AND requested_at < %s{uc}
        GROUP BY endpoint
        """,
        [mid, mid, SLO_MS, mid, mid, mid, mid, mid, start, now, *up],
    )


# ----------------------------------------------------------------- requests

def _requests(since, until, search, user_id, endpoint, flt, offset):
    """Every request, newest first, one page (one extra row says whether there is a next)."""
    uc, up = _user_clause(user_id)
    fc, fp = _flt_clause(flt)
    ec, ep = (" AND endpoint = %s", [endpoint]) if endpoint else ("", [])
    return _rows(
        f"""
        SELECT requested_at, username, method, endpoint, status_code, duration_ms{_slowest_cols()}
        FROM tmpl_api_usage_log
        WHERE requested_at >= %s AND requested_at < %s AND endpoint ILIKE %s{uc}{ec}{fc}
        ORDER BY requested_at DESC
        LIMIT {ROW_LIMIT + 1} OFFSET %s
        """,
        [since, until, f"%{search}%", *up, *ep, *fp, offset],
    )


def _status_codes(since, until, search, user_id, endpoint, flt):
    """How many requests returned each status code, for the clickable chips."""
    uc, up = _user_clause(user_id)
    fc, fp = _flt_clause(flt)
    ec, ep = (" AND endpoint = %s", [endpoint]) if endpoint else ("", [])
    return _rows(
        f"""
        SELECT status_code, COUNT(*) AS n
        FROM tmpl_api_usage_log
        WHERE requested_at >= %s AND requested_at < %s AND endpoint ILIKE %s{uc}{ec}{fc}
        GROUP BY status_code ORDER BY status_code
        """,
        [since, until, f"%{search}%", *up, *ep, *fp],
    )


def _add_err4(r):
    """Client errors for a row: other 4xx plus 401/403 plus 429, everything below 500 and over 399."""
    r["err4"] = (r.get("c4xx") or 0) + (r.get("c401_403") or 0) + (r.get("throttled") or 0)


# ------------------------------------------------------------------ traffic

def _traffic(bucket, since, until, search, user_id, flt=NO_FLT):
    """Series for the chart. Returns (rows, bucket_label)."""
    uc, up = _user_clause(user_id)
    fc, fp = _flt_clause(flt)
    if bucket in ("minute", "hour", "day"):
        unit = bucket
        rows = _rows(
            f"""
            SELECT date_trunc('{unit}', requested_at AT TIME ZONE 'Asia/Kolkata') AS bucket,
                   COUNT(*)                                         AS requests,
                   ROUND(AVG(duration_ms))::int                     AS avg_ms,
                   PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY duration_ms)::int AS p95_ms,
                   COUNT(*) FILTER (WHERE status_code >= 500)       AS errors,
                   COUNT(*) FILTER (WHERE status_code >= 400 AND status_code < 500) AS errors4
            FROM tmpl_api_usage_log
            WHERE requested_at >= %s AND requested_at < %s AND endpoint ILIKE %s{uc}{fc}
            GROUP BY 1 ORDER BY 1
            """,
            [since, until, f"%{search}%", *up, *fp],
        )
        fmt = {"minute": "%H:%M", "hour": "%d %b %H:00", "day": "%d %b"}[unit]
        for r in rows:
            r["label"] = r["bucket"].strftime(fmt)
        return rows, f"per {unit}"

    rows = _rows(
        f"""
        SELECT usage_date                                           AS bucket,
               SUM(request_count)::bigint                           AS requests,
               ROUND(SUM(total_duration_ms)::numeric / NULLIF(SUM(request_count), 0))::int AS avg_ms,
               MAX(p95_duration_ms)                                 AS p95_ms,
               SUM(error_count)::bigint                             AS errors,
               SUM(blocked_count + throttled_count)::bigint         AS errors4
        FROM tmpl_api_usage_summary
        WHERE usage_date >= %s AND usage_date <= %s AND endpoint ILIKE %s{uc}
        GROUP BY 1 ORDER BY 1
        """,
        [since.date(), until.date(), f"%{search}%", *up],
    )
    for r in rows:
        r["label"] = r["bucket"].strftime("%d %b")
    return rows, "per day"


# -------------------------------------------------------------------- cache
#
# Finished periods never change, so they are not queried twice:
#   * results for a range that ended more than SETTLE ago are cached for hours;
#   * the live edge (a range ending "now") is cached only for LIVE_TTL, which is
#     shorter than the 30 s auto-refresh, so every refresh still sees new data;
#   * the traffic chart is incremental: each finished minute/hour/day bucket is
#     cached on its own, and only the unfinished tail goes back to the database.
# Django's default local-memory cache is used (per process, nothing to set up).
# Cached values are deep-copied on the way out because the view mutates rows.

LIVE_TTL = 15          # seconds, a range that ends now
SUMMARY_TTL = 600      # the daily summary only changes once a day, after the rollup
PAST_TTL = 6 * 3600    # a range that has fully ended
SETTLE = timedelta(minutes=2)   # the log writer flushes every ~2 s; leave a wide margin
_CACHE_VERSION = "v2"


def _cached(ttl, fn, *args):
    key = "perf:%s:%s:%s" % (_CACHE_VERSION, fn.__name__,
                             hashlib.md5(repr(args).encode()).hexdigest())
    hit = cache.get(key)
    if hit is None:
        hit = fn(*args)          # an exception propagates and is never cached
        cache.set(key, hit, ttl)
    return copy.deepcopy(hit)


def _ttl(end, source, real_now):
    if end <= real_now - SETTLE:
        return PAST_TTL
    return SUMMARY_TTL if source == "summary" else LIVE_TTL


def _floor_seconds(dt, seconds):
    return datetime.fromtimestamp(int(dt.timestamp()) // seconds * seconds, tz=timezone.utc)


_UNIT_STEP = {"minute": timedelta(minutes=1), "hour": timedelta(hours=1), "day": timedelta(days=1)}


def _floor_ist(dt, unit):
    d = dt.astimezone(IST)
    if unit == "minute":
        return d.replace(second=0, microsecond=0)
    if unit == "hour":
        return d.replace(minute=0, second=0, microsecond=0)
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def _traffic_incremental(unit, since, until, search, user_id, real_now, flt=NO_FLT):
    """Same result as _traffic(), but finished buckets come from the cache."""
    step = _UNIT_STEP[unit]
    starts, t = [], _floor_ist(since, unit)
    while t < until:
        starts.append(t)
        t += step

    base = "perf:%s:traffic:%s:%s" % (_CACHE_VERSION, unit,
                                       hashlib.md5(repr((search, user_id, flt)).encode()).hexdigest())
    key = lambda t: "%s:%d" % (base, int(t.timestamp()))
    cutoff = real_now - SETTLE
    final = [t for t in starts if t + step <= cutoff]
    final_set = set(final)

    cached = cache.get_many([key(t) for t in final])
    missing = [t for t in final if key(t) not in cached]
    live = [t for t in starts if t not in final_set]

    # One query covers everything not cached: from the oldest missing bucket
    # (normally just the last few) through the unfinished tail.
    needed = missing + live
    fresh, stored = {}, {}
    if needed:
        rows, _ = _traffic(unit, min(needed), until, search, user_id, flt)
        fresh = {r["bucket"]: r for r in rows}
        stored = {key(t): fresh.get(t.replace(tzinfo=None)) or {"empty": True} for t in missing}
        if stored:
            cache.set_many(stored, PAST_TTL)

    out = []
    for t in starts:
        if t in final_set:
            v = cached.get(key(t)) or stored.get(key(t))
        else:
            v = fresh.get(t.replace(tzinfo=None))
        if v and not v.get("empty"):
            out.append(copy.deepcopy(v))
    return out, "per " + unit


def _username(user_id, since_day):
    row = _rows(
        "SELECT MAX(username) AS u FROM tmpl_api_usage_log WHERE requested_at >= %s AND user_id = %s",
        [since_day, user_id])
    return (row[0]["u"] if row else None) or f"user {user_id}"


# ---------------------------------------------------------------- freshness

def _writer_stats():
    """Usage-log writer counters. Embedded admin shares the API process."""
    import sys
    mod = sys.modules.get("usage_log_service")
    if mod is not None:
        try:
            return mod.stats()
        except Exception:
            return None
    url = os.environ.get("VOLTRACK_API_HEALTH_URL")
    if url:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                return json.load(resp).get("usage_log")
        except Exception:
            return None
    return None


def _freshness():
    """Is the data behind this page complete and current? Returns (alerts, facts)."""
    alerts, facts = [], {"last_request": None, "last_rollup": None, "runway_days": None}
    try:
        facts["last_request"] = _rows("SELECT MAX(requested_at) AS v FROM tmpl_api_usage_log", [])[0]["v"]
        facts["last_rollup"] = _rows("SELECT MAX(usage_date) AS v FROM tmpl_api_usage_rollup_log", [])[0]["v"]
        last = _rows(
            """
            SELECT MAX(substring(c.relname from '[0-9]{4}_[0-9]{2}_[0-9]{2}$')) AS v
            FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
            WHERE i.inhparent = 'tmpl_api_usage_log'::regclass
            """, [])[0]["v"]
        if last:
            today = datetime.now(timezone.utc).date()
            facts["runway_days"] = (datetime.strptime(last, "%Y_%m_%d").date() - today).days
    except Exception as exc:
        return [("bad", "Could not check data freshness: " + str(exc).splitlines()[0])], facts

    runway = facts["runway_days"]
    if runway is None:
        alerts.append(("bad", "The usage log has no partitions. Run partition_maintenance.py."))
    elif runway < 0:
        alerts.append(("bad", "No partition covers today, so every request is failing to be logged. "
                              "Run partition_maintenance.py."))
    elif runway < 3:
        alerts.append(("warn", f"Only {runway} day(s) of log partitions remain. "
                               "Run partition_maintenance.py or check its schedule."))

    stats = _writer_stats()
    if stats and (stats.get("failed") or stats.get("dropped")):
        alerts.append(("warn", f"The log writer has failed {stats.get('failed', 0)} and dropped "
                               f"{stats.get('dropped', 0)} row(s) since this process started."))

    if facts["last_request"] is None:
        alerts.append(("warn", "No requests have ever been logged."))

    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    if facts["last_rollup"] is None:
        alerts.append(("warn", "The daily rollup has never run, so 30-day and all-time views are built "
                               "from the raw log. Run: python usage_rollup.py --since YYYY-MM-DD"))
    elif facts["last_rollup"] < yesterday:
        alerts.append(("warn", f"The last daily rollup covers {facts['last_rollup']}. "
                               "Check the scheduled rollup task."))
    return alerts, facts


def _fmt_ms(v):
    """820 -> '820 ms', 19817 -> '19.8 s', None -> a dash."""
    if v is None:
        return "–"
    return f"{v} ms" if v < 1000 else f"{v / 1000:.1f} s"


def _fmt_total(ms):
    """Accumulated time: 4.2 s, 18.5 min, 3.1 h."""
    if not ms:
        return "–"
    sec = ms / 1000
    if sec < 60:
        return f"{sec:.1f} s"
    if sec < 3600:
        return f"{sec / 60:.1f} min"
    return f"{sec / 3600:.1f} h"


_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _consumers(items, label_key, limit=10):
    """Rank by total time spent serving requests, with each one's share."""
    total = sum(i.get("total_ms") or 0 for i in items) or 1
    out = []
    for i in sorted(items, key=lambda i: -(i.get("total_ms") or 0))[:limit]:
        if not i.get("total_ms"):
            continue
        out.append({"name": i.get(label_key) or "(unauthenticated)",
                    "user_id": i.get("user_id"),
                    "total_fmt": _fmt_total(i["total_ms"]),
                    "share": round(100 * i["total_ms"] / total, 1),
                    "req_share": None,
                    "requests": i["requests"], "avg_fmt": _fmt_ms(i.get("avg_ms"))})
    req_total = sum(i.get("requests") or 0 for i in items) or 1
    for o in out:
        o["req_share"] = round(100 * (o["requests"] or 0) / req_total, 1)
    return out


def _heat_grids(rows):
    """Two 7x24 grids (load, slowness) plus the busiest and the slowest hour."""
    cells = {(r["dow"], r["hour"]): r for r in rows}
    top_req = max((r["requests"] for r in rows), default=0) or 1
    top_p95 = max((r["p95_ms"] or 0 for r in rows if r["requests"] >= MIN_REQUESTS), default=0) or 1
    load, slow = [], []
    for d, name in enumerate(_DAYS, 1):
        lr, sr = [], []
        for h in range(24):
            r = cells.get((d, h))
            n = r["requests"] if r else 0
            tip = f"{name} {h:02d}:00 · {n} requests" + (f" · avg {_fmt_ms(r['avg_ms'])} · p95 {_fmt_ms(r['p95_ms'])}" if r else "")
            lr.append({"color": f"rgba(37,99,235,{0.08 + 0.87 * n / top_req:.2f})" if n else "", "tip": tip, "n": n})
            solid = bool(r and n >= MIN_REQUESTS)
            sr.append({"color": f"rgba(220,38,38,{0.08 + 0.87 * (r['p95_ms'] or 0) / top_p95:.2f})" if solid else "",
                       "tip": tip + ("" if solid or not r else " (too few requests to colour)"), "n": n})
        load.append({"name": name, "cells": lr})
        slow.append({"name": name, "cells": sr})
    busiest = max(rows, key=lambda r: r["requests"], default=None)
    eligible = [r for r in rows if r["requests"] >= MIN_REQUESTS and r["p95_ms"] is not None]
    slowest = max(eligible, key=lambda r: r["p95_ms"], default=None)
    pick = lambda r, k: (f"{_DAYS[r['dow'] - 1]} {r['hour']:02d}:00 IST ({k})" if r else None)
    return load, slow, pick(busiest, f"{busiest['requests']} requests" if busiest else ""), \
        pick(slowest, f"p95 {_fmt_ms(slowest['p95_ms'])}" if slowest else "")


def _slo_rows(rows):
    """Add attainment and week-over-week change; worst first."""
    out = []
    for r in rows:
        if not r["requests"]:
            continue
        r["slo_pct"] = round(100 * r["good"] / r["requests"], 2)
        enough = r["requests"] >= MIN_REQUESTS
        r["meets"] = r["slo_pct"] >= SLO_TARGET_PCT
        r["breach"] = enough and not r["meets"]
        r["p95_delta"] = _delta(r["p95_ms"], r["prev_p95_ms"])
        r["avg_delta"] = _delta(r["avg_ms"], r["prev_avg_ms"])
        r["regressed"] = bool(r["p95_delta"] is not None and r["p95_delta"] >= WOW_PCT
                              and r["requests"] >= REGRESSION_MIN_REQUESTS
                              and (r["prev_requests"] or 0) >= REGRESSION_MIN_REQUESTS)
        _add_labels(r, keys=("avg_ms", "p95_ms", "prev_avg_ms", "prev_p95_ms"))
        out.append(r)
    out.sort(key=lambda r: (not r["regressed"], not r["breach"], r["slo_pct"]))
    return out


def _add_labels(r, keys=("avg_ms", "p50_ms", "p95_ms", "p99_ms", "max_ms", "duration_ms",
                          "auth_ms", "db_ms", "athena_ms")):
    for k in keys:
        if k in r:
            r[k.replace("_ms", "_fmt")] = _fmt_ms(r[k])


# --------------------------------------------------------------- time split

SPLIT = (("auth", "Auth", "#9aa5b5"), ("db", "Postgres", "#1f5fd1"),
         ("athena", "Athena", "#8e44ad"), ("app", "App", "#2e9e5b"))


def _human_bytes(n):
    if n is None:
        return None
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _time_split(r):
    """Where an endpoint's average time goes. Adds r['split'] and r['size']."""
    r["size"] = _human_bytes(r.get("avg_bytes"))
    r["split"] = None
    total = r.get("avg_timed")
    if total is None or r.get("avg_auth") is None:
        return
    parts = {"auth": r["avg_auth"] or 0, "db": r["avg_db"] or 0, "athena": r["avg_athena"] or 0}
    # Query time is summed across threads, so it can exceed wall-clock time.
    parts["app"] = max(total - sum(parts.values()), 0)
    whole = sum(parts.values()) or 1
    r["split"] = [
        {"name": label, "ms": parts[key], "pct": round(100 * parts[key] / whole), "color": color}
        for key, label, color in SPLIT
    ]
    top = max(r["split"], key=lambda x: x["ms"])
    r["split_top"] = f"{top['name']} {top['pct']}%" if top["ms"] else ""


# ------------------------------------------------------------------- health

def _health(r, source):
    """(level, reason) for one endpoint row: ok / warn / bad / low (too little data)."""
    err = float(r["error_pct"] or 0)
    n = r["requests"] or 0
    if err >= ERR_BAD_PCT:
        return "bad", f"{err}% server errors"
    if n < MIN_REQUESTS:
        return ("warn", f"{err}% server errors") if err >= ERR_WARN_PCT else ("low", "too few requests to judge")
    if source == "log":
        value, warn, bad, name = r["p95_ms"] or 0, P95_WARN_MS, P95_BAD_MS, "p95"
    else:
        value, warn, bad, name = r["avg_ms"] or 0, AVG_WARN_MS, AVG_BAD_MS, "avg"
    if value >= bad:
        return "bad", f"{name} {value} ms"
    if err >= ERR_WARN_PCT:
        return "warn", f"{err}% server errors"
    if value >= warn:
        return "warn", f"{name} {value} ms"
    return "ok", "healthy"


def _delta(now, before):
    """Percent change, or None when there is nothing sensible to compare."""
    if now is None or not before:
        return None
    return round(100 * (now - before) / before)


def _totals(rows):
    reqs = sum(r["requests"] or 0 for r in rows)
    weighted = sum((r["avg_ms"] or 0) * (r["requests"] or 0) for r in rows)
    errs = sum((r["c5xx"] or 0) for r in rows)
    return {
        "requests": reqs,
        "avg_ms": round(weighted / reqs) if reqs else None,
        "error_pct": round(100 * errs / reqs, 1) if reqs else None,
    }


# --------------------------------------------------------------------- view

def _sort(rows, sort):
    key = SORT_KEYS[sort]
    rows.sort(key=lambda r: (r[key] is not None, r[key] or 0), reverse=True)


def _parse_dt(text):
    """An IST minute from a chart click: 2026-12-18T14:00."""
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M").replace(tzinfo=IST)
    except ValueError:
        return None


def _parse_day(text):
    try:
        return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=IST)
    except ValueError:
        return None


def performance(request):
    real_now = datetime.now(timezone.utc)
    # Quantised so that repeated loads inside one LIVE_TTL build identical
    # cache keys, instead of every request asking a slightly different question.
    now = _floor_seconds(real_now, LIVE_TTL)
    window = request.GET.get("window", "1h")
    view = request.GET.get("view", "endpoints")
    if view not in dict(VIEWS):
        view = "endpoints"
    sort = request.GET.get("sort", "slowest")
    if sort not in SORT_KEYS:
        sort = "slowest"
    search = request.GET.get("q", "").strip()[:100]
    endpoint = request.GET.get("endpoint", "").strip()[:300]
    try:
        user_id = int(request.GET.get("user", "")) or None
    except ValueError:
        user_id = None

    method = request.GET.get("method", "").upper()
    if method not in METHODS:
        method = ""
    status = request.GET.get("status", "")
    if status not in STATUS_FILTERS:
        status = ""
    try:
        min_ms = min(max(int(request.GET.get("min_ms", "") or 0), 0), 10_000_000)
    except ValueError:
        min_ms = 0
    try:
        code = int(request.GET.get("code", "") or 0)
    except ValueError:
        code = 0
    if not 100 <= code <= 599:
        code = 0
    flt = (method, status, min_ms, code)

    date_from = _parse_day(request.GET.get("from", ""))
    date_to = _parse_day(request.GET.get("to", ""))
    # A zoomed range from clicking a chart bar: minute precision, raw log only.
    t_from = _parse_dt(request.GET.get("t_from", ""))
    t_to = _parse_dt(request.GET.get("t_to", ""))
    zoom = bool(t_from and t_to and t_from < t_to)
    day_from = day_to = ""
    if zoom:
        window = "custom"
        since, until = t_from, t_to
        same_day = t_from.date() == (t_to - timedelta(minutes=1)).date()
        if t_from.hour == t_from.minute == 0 and t_to - t_from == timedelta(days=1):
            label = f"{t_from:%d %b %Y} (full day, IST)"
        elif same_day:
            label = f"{t_from:%d %b %H:%M} to {t_to:%H:%M} IST"
        else:
            label = f"{t_from:%d %b %H:%M} to {t_to:%d %b %H:%M} IST"
        source = "log" if (until - since) <= RAW_LOG_MAX_SPAN else "summary"
        day_from, day_to = f"{t_from:%Y-%m-%d}", f"{(t_to - timedelta(minutes=1)):%Y-%m-%d}"
    elif date_from and date_to and date_from <= date_to:
        window = "custom"
        since, until = date_from, date_to + timedelta(days=1)
        label = f"{date_from:%d %b %Y} to {date_to:%d %b %Y} (IST days)"
        source = "log" if (until - since) <= RAW_LOG_MAX_SPAN else "summary"
        day_from, day_to = request.GET.get("from", ""), request.GET.get("to", "")
    else:
        if window not in WINDOWS:
            window = "1h"
        label, delta, source = WINDOWS[window]
        since, until = now - delta, now + timedelta(minutes=1)

    alerts, facts = _cached(10, _freshness)
    fallback = False
    # Method, status and duration filters exist only in the raw log. A range
    # too long for the raw log cannot honour them, so say so rather than lie.
    flt_raw = flt                                   # the Requests tab always reads the raw log
    flt_ignored = bool(any(flt) and source == "summary" and view != "requests")
    if source == "summary":
        flt = NO_FLT

    error = None
    rows, users, slowest, failures, series, trend, prev_rows = [], [], [], [], [], [], []
    bucket_label = ""
    user_name = ""
    requests_list, codes, page, has_next, req_clamped = [], [], 1, False, False
    picker, profile = [], None
    slo, consumers_ep, consumers_us, heat_load, heat_slow = [], [], [], [], []
    busiest_hour = slowest_hour = None
    try:
        # Endpoint rows feed the summary cards on every tab.
        def load_rows():
            q = _endpoints_log if source == "log" else _endpoints_summary
            args = (since, until, search if view != "users" else "", user_id)
            return _cached(_ttl(until, source, real_now), q, *args,
                           *([flt] if source == "log" else []))

        rows = load_rows()
        if not rows and source == "summary":
            # Nothing rolled up for this range: fall back to the raw log
            # rather than showing an empty page for data that does exist.
            source, fallback = "log", True
            rows = load_rows()
        if window != "all":
            # Same-length period immediately before this one. The upper bound
            # sits just under `since` so the summary (date based) cannot
            # count the boundary day twice.
            span = until - since
            q = _endpoints_log if source == "log" else _endpoints_summary
            # Entirely in the past, so cache it long; its edges are rounded to
            # 5 minutes so the key does not change on every page load.
            p_since = _floor_seconds(since - span, 300)
            p_until = _floor_seconds(since, 300) - timedelta(microseconds=1)
            try:
                prev_rows = _cached(PAST_TTL, q, p_since, p_until,
                                    search if view != "users" else "", user_id,
                                    *([flt] if source == "log" else []))
            except Exception:
                prev_rows = []
        for r in rows:
            r["health"], r["health_reason"] = _health(r, source)
            r["total_s"] = round((r["total_ms"] or 0) / 1000)
            _add_err4(r)
            _time_split(r)
            _add_labels(r)
            before = next((p for p in prev_rows if p["endpoint"] == r["endpoint"]), None)
            r["avg_delta"] = _delta(r["avg_ms"], before and before["avg_ms"])
            r["p95_delta"] = _delta(r["p95_ms"], before and before["p95_ms"]) if source == "log" else None
            r["regressed"] = bool(
                r["avg_delta"] is not None and r["avg_delta"] >= REGRESSION_PCT
                and (r["requests"] or 0) >= REGRESSION_MIN_REQUESTS
                and (before["requests"] or 0) >= REGRESSION_MIN_REQUESTS
            )
        _sort(rows, sort)

        if view == "endpoints":
            failures = _cached(_ttl(until, "log", real_now), _failures,
                               since, until, search, user_id, endpoint, flt)
            if endpoint:
                trend = _cached(SUMMARY_TTL, _trend, endpoint, user_id)
        elif view == "users":
            users = _cached(_ttl(until, source, real_now),
                            _users_log if source == "log" else _users_summary, since, until, search,
                            *([flt] if source == "log" else []))
            _sort(users, sort)
            for r in users:
                _add_labels(r)
                _add_err4(r)
        elif view == "requests":
            try:
                page = max(int(request.GET.get("page", "1")), 1)
            except ValueError:
                page = 1
            # Individual requests only exist in the raw log (about two weeks).
            r_since = since if source == "log" else max(since, until - RAW_LOG_MAX_SPAN)
            req_clamped = r_since != since
            ttl = _ttl(until, "log", real_now)
            got = _cached(ttl, _requests, r_since, until, search, user_id, endpoint, flt_raw,
                          (page - 1) * ROW_LIMIT)
            has_next, requests_list = len(got) > ROW_LIMIT, got[:ROW_LIMIT]
            for r in requests_list:
                r["size"] = _human_bytes(r.get("response_bytes"))
                _add_labels(r)
            # Chips ignore the exact-code filter itself so you can switch codes.
            codes = _cached(ttl, _status_codes, r_since, until, search, user_id, endpoint,
                            (flt_raw[0], flt_raw[1], flt_raw[2], 0))
        elif view == "insights":
            users = _cached(_ttl(until, source, real_now),
                            _users_log if source == "log" else _users_summary, since, until, "",
                            *([flt] if source == "log" else []))
            consumers_ep = _consumers(rows, "endpoint")
            consumers_us = _consumers([u for u in users], "username")
            h_now = _floor_seconds(real_now, 300)
            heat = _cached(300, _heatmap, h_now - timedelta(days=14), h_now + timedelta(minutes=5), user_id, flt)
            heat_load, heat_slow, busiest_hour, slowest_hour = _heat_grids(heat)
        elif view == "slowest":
            slowest = _cached(_ttl(until, "log", real_now), _slowest, since, until, search, user_id, flt)
            for r in slowest:
                r["size"] = _human_bytes(r.get("response_bytes"))
                _add_labels(r)
        if view in ("endpoints", "insights"):
            try:
                slo = _slo_rows(_cached(300, _slo_wow, _floor_seconds(real_now, 300), user_id))
            except Exception:
                slo = []
        if view in ("endpoints", "traffic"):
            span = until - since
            bucket = ("minute" if span <= timedelta(hours=2) else "hour" if span <= timedelta(days=3) else "day") \
                if source == "log" else "summary"
            if bucket == "summary":
                series, bucket_label = _cached(SUMMARY_TTL, _traffic, bucket, since, until, search, user_id)
            else:
                series, bucket_label = _traffic_incremental(bucket, since, until, search, user_id, real_now, flt)

        # Everyone seen in this range: feeds the user picker, and the selected
        # user's profile is compared with the rest. Filter-free, so the picker
        # stays stable while other filters change (and is shared with the Users tab).
        everyone = _cached(_ttl(until, source, real_now),
                           _users_log if source == "log" else _users_summary, since, until, "",
                           *([NO_FLT] if source == "log" else []))
        picker = sorted(({"user_id": u["user_id"], "username": u["username"] or f"user {u['user_id']}",
                          "requests": u["requests"]} for u in everyone if u["user_id"]),
                        key=lambda u: u["username"].lower())[:500]
        if user_id:
            user_name = next((u["username"] for u in picker if u["user_id"] == user_id), "") \
                or _cached(SUMMARY_TTL, _username, user_id,
                           since.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0))
            mine = next((u for u in everyone if u["user_id"] == user_id), None)
            if mine:
                total = sum(u["requests"] or 0 for u in everyone)
                w_avg = sum((u["avg_ms"] or 0) * (u["requests"] or 0) for u in everyone)
                all_avg = round(w_avg / total) if total else None
                _add_labels(mine)
                _add_err4(mine)
                profile = {
                    **mine,
                    "share": round(100 * (mine["requests"] or 0) / total, 1) if total else None,
                    "all_avg_fmt": _fmt_ms(all_avg),
                    "vs_all": _delta(mine["avg_ms"], all_avg),
                    "users_total": len([u for u in everyone if u["user_id"]]),
                }
    except Exception as exc:  # DB down or table missing: show it, don't 500
        error = str(getattr(exc, "__cause__", None) or exc).splitlines()[0]

    reqs = sum(r["requests"] or 0 for r in rows)
    weighted = sum((r["avg_ms"] or 0) * (r["requests"] or 0) for r in rows)
    errs = sum((r["c5xx"] or 0) for r in rows)
    err4 = sum(r.get("err4") or 0 for r in rows)
    with_avg = [r for r in rows if r["avg_ms"] is not None]
    for group in (rows, users):
        top = max((r["avg_ms"] or 0 for r in group), default=0) or 1
        for r in group:
            r["bar"] = round(100 * (r["avg_ms"] or 0) / top)
    prev = _totals(prev_rows) if prev_rows else None
    order = {"bad": 0, "warn": 1}
    attention = sorted(
        [r for r in rows if r.get("health") in order or r.get("regressed")],
        key=lambda r: (order.get(r.get("health"), 2), -(r["requests"] or 0)),
    )[:6]
    kpis = {
        "requests_delta": _delta(reqs, prev and prev["requests"]),
        "avg_delta": _delta(round(weighted / reqs) if reqs else None, prev and prev["avg_ms"]),
        "err_delta": (round((100 * errs / reqs) - prev["error_pct"], 1)
                      if prev and reqs and prev["error_pct"] is not None else None),
        "requests": reqs,
        "avg_fmt": _fmt_ms(round(weighted / reqs) if reqs else None),
        "avg_ms": round(weighted / reqs) if reqs else None,
        "error_pct": round(100 * errs / reqs, 1) if reqs else None,
        "err4": err4, "err5": errs,
        "err4_pct": round(100 * err4 / reqs, 1) if reqs else None,
        "failed": err4 + errs,
        "failed_pct": round(100 * (err4 + errs) / reqs, 1) if reqs else None,
        "slowest": max(with_avg, key=lambda r: r["avg_ms"]) if with_avg else None,
        "slow_count": sum(1 for r in rows if (r["avg_ms"] or 0) > 1000),
    }

    def qs(**over):
        params = {"window": window, "view": view, "sort": sort, "q": search,
                  "user": user_id or "", "endpoint": endpoint,
                  "method": method, "status": status, "min_ms": min_ms or "", "code": code or "", "page": "",
                  "from": request.GET.get("from", "") if window == "custom" and not zoom else "",
                  "to": request.GET.get("to", "") if window == "custom" and not zoom else "",
                  "t_from": request.GET.get("t_from", "") if zoom else "",
                  "t_to": request.GET.get("t_to", "") if zoom else ""}
        params.update(over)
        return urlencode({k: v for k, v in params.items() if v != ""})

    context = {
        **admin.site.each_context(request),
        "title": "API performance",
        "kpis": kpis,
        "rows": rows,
        "users": users,
        "slowest": slowest,
        "failures": failures,
        "series": series,
        "bucket_label": bucket_label,
        "trend": trend,
        "endpoint": endpoint,
        "user_id": user_id,
        "user_name": user_name,
        "error": error,
        "alerts": alerts,
        "generated_at": real_now,
        "attention": attention,
        "has_prev": bool(prev_rows),
        "has_split": any(r.get("split") for r in rows),
        "timing_enabled": _timing_columns_exist(),
        "thresholds": {"p95_warn": P95_WARN_MS, "p95_bad": P95_BAD_MS, "avg_warn": AVG_WARN_MS,
                       "avg_bad": AVG_BAD_MS, "err_warn": ERR_WARN_PCT, "err_bad": ERR_BAD_PCT},
        "facts": facts,
        "fallback": fallback,
        "window": window,
        "window_label": label,
        "windows": [(k, v[0]) for k, v in WINDOWS.items()],
        "date_from": day_from if window == "custom" else "",
        "date_to": day_to if window == "custom" else "",
        "zoom": zoom,
        "t_from": request.GET.get("t_from", "") if zoom else "",
        "t_to": request.GET.get("t_to", "") if zoom else "",
        "view": view,
        "views": VIEWS,
        "sort": sort,
        "sorts": list(SORT_KEYS),
        "q": search,
        "source": source,
        "slow_ms": 1000,
        "row_limit": ROW_LIMIT,
        "qs_window": {k: qs(window=k, endpoint="", **{"from": "", "to": "", "t_from": "", "t_to": ""}) for k in WINDOWS},
        "qs_view": {k: qs(view=k, endpoint="") for k, _ in VIEWS},
        "qs_clear_endpoint": qs(endpoint=""),
        "qs_clear_user": qs(user="", endpoint=""),
        "qs_base": qs(endpoint="", user=""),
        "picker": picker,
        "slo": slo[:25],
        "slo_regressed": sum(1 for r in slo if r["regressed"]),
        "slo_breached": sum(1 for r in slo if r["breach"]),
        "slo_ms": SLO_MS, "slo_target": SLO_TARGET_PCT, "wow_pct": WOW_PCT,
        "consumers_ep": consumers_ep, "consumers_us": consumers_us,
        "heat_load": heat_load, "heat_slow": heat_slow,
        "busiest_hour": busiest_hour, "slowest_hour": slowest_hour,
        "min_requests": MIN_REQUESTS,
        "hours": [f"{h:02d}" for h in range(24)],
        "qs_insights": qs(view="insights", endpoint=""),
        "profile": profile,
        "methods": METHODS,
        "statuses": STATUS_FILTERS.items(),
        "f_method": method,
        "f_status": status,
        "f_status_label": STATUS_FILTERS.get(status, ""),
        "f_min_ms": min_ms or "",
        "flt_ignored": flt_ignored,
        "flt_active": any(flt_raw),
        "qs_clear_method": qs(method=""),
        "qs_clear_status": qs(status=""),
        "qs_clear_min": qs(min_ms=""),
        "qs_clear_code": qs(code=""),
        "f_code": code or "",
        "requests_list": requests_list, "page": page, "has_next": has_next, "has_prev": page > 1,
        "req_clamped": req_clamped,
        "qs_prev": qs(page=page - 1 if page > 2 else ""), "qs_next": qs(page=page + 1),
        "qs_failed": qs(view="requests", status="error", code="", page=""),
        "codes": [{"code": c["status_code"], "n": c["n"], "active": c["status_code"] == code,
                   "cls": "s5" if c["status_code"] >= 500 else "s4" if c["status_code"] >= 400 else "",
                   "href": qs(code="" if c["status_code"] == code else c["status_code"])} for c in codes],
        "codes_total": sum(c["n"] for c in codes),
        "qs_all_codes": qs(code=""),
        "qs_clear_search": qs(q=""),
        "qs_reset": urlencode({k: v for k, v in (
            {"window": window, "view": view} if window != "custom" else
            {"t_from": request.GET.get("t_from", ""), "t_to": request.GET.get("t_to", "")} if zoom else
            {"from": request.GET.get("from", ""), "to": request.GET.get("to", ""), "view": view}
        ).items() if v != ""} | ({"view": view} if zoom else {})),
        "today_ist": f"{real_now.astimezone(IST):%Y-%m-%d}",
        "presets": [
            ("Today", qs(**{"from": f"{real_now.astimezone(IST):%Y-%m-%d}", "to": f"{real_now.astimezone(IST):%Y-%m-%d}", "window": "custom", "endpoint": ""})),
            ("Yesterday", qs(**{"from": f"{(real_now.astimezone(IST) - timedelta(days=1)):%Y-%m-%d}",
                                "to": f"{(real_now.astimezone(IST) - timedelta(days=1)):%Y-%m-%d}", "window": "custom", "endpoint": ""})),
        ],
    }
    return render(request, "access_control/performance.html", context)
