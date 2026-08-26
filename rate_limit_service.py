"""
Rate Limiting and Auth Cache Service

Two Redis-backed concerns, both sitting in front of Postgres:

1. Auth cache   - validated API key records are cached with NO TTL: a record
                  is read from Postgres once and then served from Redis until
                  something changes it. Correctness rests on invalidation
                  actually happening on every change, not on a TTL catching up
                  eventually — see the version stamp below.

2. Rate limit   - a fixed one-minute window counter per (user, endpoint) pair.
                  The window rolls by key expiry: the epoch minute is part of
                  the key name and the key carries a 60 second TTL, so there
                  is no counter to reset and no reset race.

Both degrade gracefully. If Redis is unreachable the auth path falls back to
Postgres, and the rate limiter fails open (configurable).

Cache invalidation, two layers
-------------------------------
Direct delete is the fast path: whatever writes tmpl_api_auth (the Django
admin) deletes that one row's cache key immediately, since access_key is
stored in plaintext and the cache key is just its hash.

The version stamp is the backstop: every cached record carries the config
version it was built from (`authcfg:version` at write time). A read whose
stamp doesn't match the CURRENT version is treated as a miss and reloaded.
One counter, bumped on any admin change, invalidates every cached record at
once — the recovery lever for a direct SQL edit, a bulk operation, or any
other path that bypasses the direct delete. A 24h backstop TTL sits under
the whole cache too, so even a missed version bump self-heals eventually.

Redis keys
----------
    auth:key:{sha256(api_key)}          JSON auth record        no TTL*
    auth:key:{sha256(api_key)}:invalid  negative cache marker   TTL 60s
    authcfg:version                     integer, bumped on any admin change
    ratelimit:{user_id}:{code}:{epoch_minute}  integer counter  TTL 60s

* capped at AUTH_CACHE_BACKSTOP_TTL_SECONDS (default 24h) as a self-healing
  floor, and never outlives the API key's own ttl.

The API key is hashed before it becomes part of a key name, raw credentials
must not appear in MONITOR, SLOWLOG or a keyspace dump.
"""

import os
import json
import time
import hashlib
import logging
from dataclasses import dataclass
from typing import Optional, Dict, Tuple

from dotenv import load_dotenv

from redis_client import get_redis

load_dotenv()

logger = logging.getLogger(__name__)

# ============================================================================
# Configuration
# ============================================================================

# Rate limit window. The TTL on the counter key matches this exactly.
WINDOW_SECONDS = 60

# Applied when a user's rate_limit column is NULL.
DEFAULT_RATE_LIMIT = int(os.getenv("RATE_LIMIT_DEFAULT_PER_MIN", "60"))

# Kill switch. When false, check_rate_limit() short circuits before touching Redis.
RATE_LIMIT_ENABLED = os.getenv("RATE_LIMIT_ENABLED", "true").lower() == "true"

# When Redis is unreachable: allow the request (true) or reject it (false).
RATE_LIMIT_FAIL_OPEN = os.getenv("RATE_LIMIT_FAIL_OPEN", "true").lower() == "true"

# Self-healing floor under the no-TTL auth cache: even a missed invalidation
# (version bump skipped, direct-delete path not taken) cannot persist past
# this. Not the normal invalidation path, direct delete and the version stamp
# are; this is only the backstop under both.
AUTH_CACHE_BACKSTOP_TTL_SECONDS = int(os.getenv("AUTH_CACHE_BACKSTOP_TTL_SECONDS", str(24 * 3600)))

# Back-compat alias: some call sites still pass an explicit ttl= expecting the
# old 1-hour default. Kept as a name so nothing has to change its call shape.
AUTH_CACHE_TTL = AUTH_CACHE_BACKSTOP_TTL_SECONDS

CONFIG_VERSION_KEY = "authcfg:version"

# How long an unknown API key is remembered as invalid, so a key guessing loop
# cannot hammer Postgres. Deliberately short.
AUTH_NEGATIVE_CACHE_TTL = int(os.getenv("AUTH_NEGATIVE_CACHE_TTL_SECONDS", "60"))

# ============================================================================
# Key helpers
# ============================================================================

def _hash_api_key(api_key: str) -> str:
    """Hash an API key for safe use inside a Redis key name."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def auth_cache_key(api_key: str) -> str:
    """Redis key holding the cached auth record for an API key."""
    return f"auth:key:{_hash_api_key(api_key)}"


def auth_negative_cache_key(api_key: str) -> str:
    """Redis key marking an API key as known-invalid."""
    return f"auth:key:{_hash_api_key(api_key)}:invalid"


def rate_limit_key(user_id: int, code: int, window: int) -> str:
    """
    Redis key holding the request counter for one (user, endpoint) pair, in
    one window. Endpoint-scoped: a busy endpoint cannot exhaust a quota that
    a quiet endpoint on the same token still needs.
    """
    return f"ratelimit:{user_id}:{code}:{window}"


# ============================================================================
# Rate limit
# ============================================================================

@dataclass
class RateLimitResult:
    """Outcome of a rate limit check for a single request."""

    allowed: bool
    limit: int
    remaining: int         # never negative, however far over the limit the caller is
    reset_at: int          # epoch seconds at which the window rolls
    blocked: bool = False  # limit is 0, the user is suspended rather than over quota

    @property
    def retry_after(self) -> int:
        """Seconds the caller should wait before retrying."""
        return max(self.reset_at - int(time.time()), 1)

    @property
    def message(self) -> str:
        """Human-readable reason this request was refused."""
        if self.blocked:
            return ("This token is not permitted to make any requests. "
                    "Please contact your administrator.")
        return "Rate limit exceeded. Try again shortly."


    def headers(self) -> Dict[str, str]:
        """Standard rate limit headers to attach to the response."""
        return {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(self.remaining),
            "X-RateLimit-Reset": str(self.reset_at),
        }


async def check_rate_limit(user_id: int, code: int, limit: Optional[int]) -> RateLimitResult:
    """
    Consume one unit of a user's per-minute quota for one endpoint.

    Args:
        user_id: Authenticated user id, from tmpl_api_auth.id. Keying on the
                 user rather than the API key means all of a user's keys draw
                 from one quota.
        code: The endpoint code this request resolved to (see
              endpoint_resolver.resolve). The counter is scoped to this pair,
              not the user alone, so one endpoint cannot exhaust another's
              quota.
        limit: The effective limit for this (user, endpoint) pair, already
               resolved by the caller from endpoint_access or the account
               default. None falls back to the global default; 0 blocks the
               endpoint for this user entirely.

    Returns:
        RateLimitResult describing whether the request may proceed.
    """
    now = int(time.time())
    window = now // WINDOW_SECONDS
    reset_at = (window + 1) * WINDOW_SECONDS

    # A NULL rate_limit means "not configured", so fall back to the default.
    # Note that 0 is falsy in Python, so it must be distinguished from None
    # rather than tested for truth.
    effective_limit = DEFAULT_RATE_LIMIT if limit is None else limit

    redis = get_redis()

    # The kill switch outranks everything, including a per-user 0. It is the
    # emergency "turn all throttling off" lever and has to be reliable.
    if not RATE_LIMIT_ENABLED:
        return RateLimitResult(True, effective_limit, max(effective_limit, 0), reset_at)

    # An explicit 0 blocks the user outright, a way to suspend access without
    # deleting their key. No counter is needed, so Redis is never consulted.
    if effective_limit <= 0:
        return RateLimitResult(False, 0, 0, reset_at, blocked=True)

    # No cache configured: allow, and report a full quota.
    if redis is None:
        return RateLimitResult(True, effective_limit, effective_limit, reset_at)

    key = rate_limit_key(user_id, code, window)

    # The counter is incremented and expired inside one MULTI/EXEC, in a single
    # round trip. Issuing INCR and EXPIRE as two separate calls has a real race: if
    # the process dies between them the key never expires and the user is locked
    # out permanently.
    #
    # EXPIRE ... NX arms the TTL only when the key has none, so a busy user's
    # window cannot slide forward indefinitely. It needs Redis >= 7.0, which is
    # what both docker-compose.yml and the Helm chart deploy.
    try:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, WINDOW_SECONDS, nx=True)
            used, _ = await pipe.execute()
    except Exception as e:
        logger.warning("Rate limit backend unavailable, failing %s: %s",
                       "open" if RATE_LIMIT_FAIL_OPEN else "closed", e)
        return RateLimitResult(
            RATE_LIMIT_FAIL_OPEN, effective_limit, effective_limit, reset_at
        )

    used = int(used)
    return RateLimitResult(
        allowed=used <= effective_limit,
        limit=effective_limit,
        remaining=max(effective_limit - used, 0),
        reset_at=reset_at,
    )


# ============================================================================
# Auth cache
# ============================================================================

async def get_config_version() -> int:
    """Current admin-config version. 0 if it was never bumped."""
    redis = get_redis()
    if redis is None:
        return 0
    try:
        raw = await redis.get(CONFIG_VERSION_KEY)
        return int(raw) if raw else 0
    except Exception:
        return 0


async def bump_config_version() -> None:
    """
    Invalidate every cached auth record at once.

    The recovery lever for anything that changes tmpl_api_auth without going
    through the direct per-key delete: a bulk update, a direct SQL edit during
    an incident, a forgotten code path. Cheap: one INCR, no matter how many
    tokens exist.
    """
    redis = get_redis()
    if redis is None:
        return
    try:
        await redis.incr(CONFIG_VERSION_KEY)
    except Exception as e:
        logger.warning("Could not bump config version: %s", e)


async def get_cached_auth(api_key: str) -> Optional[Dict]:
    """
    Return the cached auth record for an API key, or None on a miss.

    A miss means "ask Postgres", never "reject the request". Also a miss if
    the record's stamped version doesn't match the current one: an admin
    change happened somewhere that didn't reach this specific key via direct
    delete, and the version stamp is what catches it.

    Fetches the record and the current version in a single round trip (MGET),
    so the version check adds no extra Redis call on the hot path.
    """
    redis = get_redis()
    if redis is None:
        return None

    try:
        raw, version_raw = await redis.mget(auth_cache_key(api_key), CONFIG_VERSION_KEY)
    except Exception as e:
        logger.warning("Auth cache read failed, falling back to database: %s", e)
        return None

    if not raw:
        return None

    try:
        record = json.loads(raw)
    except (ValueError, TypeError):
        # Corrupt entry, treat as a miss and let it be overwritten.
        return None

    current_version = int(version_raw) if version_raw else 0
    if record.get("v", 0) != current_version:
        return None

    return record


async def cache_auth(api_key: str, auth_data: Dict, ttl: Optional[int] = None) -> None:
    """
    Cache a validated auth record with no TTL by default: it is served from
    Redis until an admin change invalidates it, not until a timer expires.

    AUTH_CACHE_BACKSTOP_TTL_SECONDS still applies as a self-healing floor
    (pass ttl=0 to disable it entirely), and the entry never outlives the API
    key's own ttl if that expires sooner.

    Stamps the record with the config version current at write time, so a
    later bump makes it read as stale even without a direct delete.
    """
    redis = get_redis()
    if redis is None:
        return

    backstop = AUTH_CACHE_BACKSTOP_TTL_SECONDS if ttl is None else ttl
    auth_data = {**auth_data, "v": await get_config_version()}

    try:
        if backstop > 0:
            await redis.setex(auth_cache_key(api_key), backstop, json.dumps(auth_data))
        else:
            await redis.set(auth_cache_key(api_key), json.dumps(auth_data))
    except Exception as e:
        logger.warning("Auth cache write failed: %s", e)


async def is_known_invalid(api_key: str) -> bool:
    """Return True if this API key was recently rejected by the database."""
    redis = get_redis()
    if redis is None:
        return False

    try:
        return await redis.exists(auth_negative_cache_key(api_key)) == 1
    except Exception:
        return False


async def cache_invalid(api_key: str) -> None:
    """Remember, briefly, that an API key is not valid."""
    redis = get_redis()
    if redis is None:
        return

    try:
        await redis.setex(auth_negative_cache_key(api_key), AUTH_NEGATIVE_CACHE_TTL, "1")
    except Exception:
        pass


async def invalidate_auth(api_key: str) -> None:
    """
    Drop the cached record for an API key.

    Call this after changing a user's rate_limit, ttl, or revoking a key, so
    the change takes effect immediately instead of after AUTH_CACHE_TTL.
    """
    redis = get_redis()
    if redis is None:
        return

    try:
        await redis.delete(auth_cache_key(api_key), auth_negative_cache_key(api_key))
    except Exception as e:
        logger.warning("Auth cache invalidation failed: %s", e)


async def reset_endpoint_rate_limit(user_id: int, code: int) -> None:
    """Clear a user's counter for one endpoint, for the current window."""
    redis = get_redis()
    if redis is None:
        return

    window = int(time.time()) // WINDOW_SECONDS
    try:
        await redis.delete(rate_limit_key(user_id, code, window))
    except Exception as e:
        logger.warning("Rate limit reset failed: %s", e)


def resolve_endpoint_limit(access_mode: str, endpoint_access: Dict, code: int,
                            account_default: Optional[int]) -> Tuple[bool, Optional[int]]:
    """
    Decide whether a request may proceed to rate-limit checking, and at what
    limit, given a token's access_mode and endpoint_access dict.

    endpoint_access keys are strings (JSON has no int keys) and three shapes
    are meaningful:
        code absent            -> not explicitly granted
        code present, value None (JSON null) -> granted, use the account default
        code present, value N  -> granted, limit is N (0 = suspended)

    In 'open' mode, absence and null behave identically (both fall back to the
    account default) because everything is allowed unless the code maps to an
    explicit 0. The distinction only matters in 'restricted' mode, where
    presence is what grants access at all — a null there means "granted, no
    override", not "not granted".

    Returns:
        (allowed, limit) - allowed is False only for a 'restricted' token
        whose endpoint_access has no entry for this code. limit is None when
        access is denied (irrelevant in that case).
    """
    key = str(code)

    if access_mode == "restricted" and key not in endpoint_access:
        return False, None

    override = endpoint_access.get(key)
    limit = account_default if override is None else override
    return True, limit
