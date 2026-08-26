"""
Tests for Redis-backed per-endpoint rate limiting and the auth cache.

These exercise rate_limit_service directly against a fake Redis, so they cover
the window, the atomic counter, the access-resolution rules, and the failure
modes without needing a live server or the full middleware stack.
"""

import sys
import os
import time
import pytest

sys.path.append(os.path.join(os.path.dirname(__file__), '..'))

import redis_client
import rate_limit_service as rl

CODE = 12  # an arbitrary endpoint code, used wherever the value itself doesn't matter


@pytest.fixture
def fake_redis(monkeypatch):
    """Point the service at an in-memory Redis for the duration of a test."""
    fakeredis = pytest.importorskip("fakeredis")
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(redis_client, "_client", client)
    monkeypatch.setattr(rl, "RATE_LIMIT_ENABLED", True)
    return client


@pytest.fixture
def broken_redis(monkeypatch):
    """A Redis whose every call raises, to exercise the degraded paths."""
    class Broken:
        def pipeline(self, *args, **kwargs):
            # Real clients build the pipeline synchronously, so this raises here.
            raise ConnectionError("redis is down")

        def __getattr__(self, _name):
            async def _raise(*args, **kwargs):
                raise ConnectionError("redis is down")
            return _raise

    monkeypatch.setattr(redis_client, "_client", Broken())
    monkeypatch.setattr(rl, "RATE_LIMIT_ENABLED", True)


# ============================================================================
# Rate limit window (now scoped per user + endpoint code)
# ============================================================================

@pytest.mark.asyncio
async def test_requests_within_limit_are_allowed(fake_redis):
    for i in range(5):
        result = await rl.check_rate_limit(user_id=1, code=CODE, limit=5)
        assert result.allowed is True
        assert result.remaining == 5 - (i + 1)


@pytest.mark.asyncio
async def test_request_over_limit_is_rejected(fake_redis):
    for _ in range(3):
        await rl.check_rate_limit(user_id=1, code=CODE, limit=3)

    result = await rl.check_rate_limit(user_id=1, code=CODE, limit=3)
    assert result.allowed is False
    assert result.remaining == 0
    assert result.retry_after >= 1


@pytest.mark.asyncio
async def test_users_have_independent_buckets(fake_redis):
    for _ in range(3):
        await rl.check_rate_limit(user_id=1, code=CODE, limit=3)

    other = await rl.check_rate_limit(user_id=2, code=CODE, limit=3)
    assert other.allowed is True
    assert other.remaining == 2


@pytest.mark.asyncio
async def test_endpoints_have_independent_buckets_for_the_same_user(fake_redis):
    """A busy endpoint must not exhaust a quiet endpoint's quota on the same token."""
    for _ in range(3):
        await rl.check_rate_limit(user_id=1, code=1, limit=3)

    other_endpoint = await rl.check_rate_limit(user_id=1, code=2, limit=3)
    assert other_endpoint.allowed is True
    assert other_endpoint.remaining == 2


@pytest.mark.asyncio
async def test_per_endpoint_limits_are_configurable(fake_redis):
    generous = await rl.check_rate_limit(user_id=1, code=1, limit=600)
    strict = await rl.check_rate_limit(user_id=1, code=2, limit=10)

    assert generous.limit == 600
    assert strict.limit == 10


@pytest.mark.asyncio
async def test_null_limit_falls_back_to_default(fake_redis):
    result = await rl.check_rate_limit(user_id=1, code=CODE, limit=None)
    assert result.limit == rl.DEFAULT_RATE_LIMIT


@pytest.mark.asyncio
async def test_zero_limit_blocks_every_request(fake_redis):
    """0 means "allow nothing", not "unset". It is falsy, so this is easy to
    get wrong, and it is how one endpoint is suspended for a token without
    deleting the token or touching any other endpoint."""
    for _ in range(3):
        result = await rl.check_rate_limit(user_id=1, code=CODE, limit=0)
        assert result.allowed is False
        assert result.limit == 0
        assert result.remaining == 0


@pytest.mark.asyncio
async def test_zero_limit_never_touches_redis(fake_redis):
    await rl.check_rate_limit(user_id=1, code=CODE, limit=0)

    window = int(time.time()) // rl.WINDOW_SECONDS
    assert await fake_redis.exists(rl.rate_limit_key(1, CODE, window)) == 0


@pytest.mark.asyncio
async def test_zero_limit_is_flagged_as_blocked_not_throttled(fake_redis):
    """Suspension and "over quota" are different conditions with different
    status codes, so the caller has to be able to tell them apart."""
    suspended = await rl.check_rate_limit(user_id=1, code=CODE, limit=0)
    assert suspended.blocked is True
    assert "contact your administrator" in suspended.message

    for _ in range(2):
        await rl.check_rate_limit(user_id=2, code=CODE, limit=2)
    throttled = await rl.check_rate_limit(user_id=2, code=CODE, limit=2)
    assert throttled.allowed is False
    assert throttled.blocked is False
    assert "Rate limit exceeded" in throttled.message


@pytest.mark.asyncio
async def test_negative_limit_blocks_like_zero(fake_redis):
    result = await rl.check_rate_limit(user_id=1, code=CODE, limit=-5)
    assert result.allowed is False


@pytest.mark.asyncio
async def test_kill_switch_overrides_a_zero_limit(fake_redis, monkeypatch):
    """The kill switch has to turn off all throttling to be worth having."""
    monkeypatch.setattr(rl, "RATE_LIMIT_ENABLED", False)

    result = await rl.check_rate_limit(user_id=1, code=CODE, limit=0)
    assert result.allowed is True


@pytest.mark.asyncio
async def test_counter_key_carries_a_one_minute_ttl(fake_redis):
    await rl.check_rate_limit(user_id=1, code=CODE, limit=5)

    window = int(time.time()) // rl.WINDOW_SECONDS
    ttl = await fake_redis.ttl(rl.rate_limit_key(1, CODE, window))

    assert 0 < ttl <= rl.WINDOW_SECONDS


@pytest.mark.asyncio
async def test_ttl_is_not_rearmed_on_later_hits(fake_redis):
    """The window must not slide forward while a user keeps calling."""
    window = int(time.time()) // rl.WINDOW_SECONDS
    key = rl.rate_limit_key(1, CODE, window)

    await rl.check_rate_limit(user_id=1, code=CODE, limit=10)
    await fake_redis.expire(key, 5)          # simulate the window nearly over
    await rl.check_rate_limit(user_id=1, code=CODE, limit=10)

    assert await fake_redis.ttl(key) <= 5


@pytest.mark.asyncio
async def test_new_window_starts_a_fresh_count(fake_redis, monkeypatch):
    for _ in range(3):
        await rl.check_rate_limit(user_id=1, code=CODE, limit=3)

    # Advance the clock past the window boundary.
    real_time = time.time()
    monkeypatch.setattr(rl.time, "time", lambda: real_time + rl.WINDOW_SECONDS)

    result = await rl.check_rate_limit(user_id=1, code=CODE, limit=3)
    assert result.allowed is True
    assert result.remaining == 2


@pytest.mark.asyncio
async def test_reset_clears_the_current_window(fake_redis):
    for _ in range(3):
        await rl.check_rate_limit(user_id=1, code=CODE, limit=3)

    await rl.reset_endpoint_rate_limit(1, CODE)

    result = await rl.check_rate_limit(user_id=1, code=CODE, limit=3)
    assert result.allowed is True


# ============================================================================
# Degraded behaviour
# ============================================================================

@pytest.mark.asyncio
async def test_fails_open_when_redis_is_down(broken_redis, monkeypatch):
    monkeypatch.setattr(rl, "RATE_LIMIT_FAIL_OPEN", True)

    result = await rl.check_rate_limit(user_id=1, code=CODE, limit=1)
    assert result.allowed is True


@pytest.mark.asyncio
async def test_fails_closed_when_configured(broken_redis, monkeypatch):
    monkeypatch.setattr(rl, "RATE_LIMIT_FAIL_OPEN", False)

    result = await rl.check_rate_limit(user_id=1, code=CODE, limit=1)
    assert result.allowed is False


@pytest.mark.asyncio
async def test_kill_switch_skips_redis_entirely(fake_redis, monkeypatch):
    monkeypatch.setattr(rl, "RATE_LIMIT_ENABLED", False)

    for _ in range(50):
        result = await rl.check_rate_limit(user_id=1, code=CODE, limit=1)
        assert result.allowed is True

    window = int(time.time()) // rl.WINDOW_SECONDS
    assert await fake_redis.exists(rl.rate_limit_key(1, CODE, window)) == 0


# ============================================================================
# Endpoint access resolution — the "which limit, is it even granted" logic
# ============================================================================

def test_restricted_mode_denies_an_absent_code():
    allowed, limit = rl.resolve_endpoint_limit("restricted", {}, 12, account_default=60)
    assert allowed is False
    assert limit is None


def test_restricted_mode_allows_a_present_code():
    allowed, limit = rl.resolve_endpoint_limit("restricted", {"12": 20}, 12, account_default=60)
    assert allowed is True
    assert limit == 20


def test_restricted_mode_null_value_means_granted_with_account_default():
    """A code present with a JSON null value is "granted, no override" — not
    the same as absent, which denies in restricted mode."""
    allowed, limit = rl.resolve_endpoint_limit("restricted", {"12": None}, 12, account_default=60)
    assert allowed is True
    assert limit == 60


def test_open_mode_allows_an_absent_code_at_the_account_default():
    allowed, limit = rl.resolve_endpoint_limit("open", {}, 12, account_default=60)
    assert allowed is True
    assert limit == 60


def test_open_mode_override_replaces_the_account_default():
    allowed, limit = rl.resolve_endpoint_limit("open", {"12": 5}, 12, account_default=60)
    assert allowed is True
    assert limit == 5


def test_open_mode_zero_suspends_just_that_one_endpoint():
    allowed, limit = rl.resolve_endpoint_limit("open", {"12": 0}, 12, account_default=60)
    assert allowed is True   # access itself is not denied
    assert limit == 0        # but check_rate_limit(...) with limit=0 will block it


def test_access_dict_uses_string_keys_matching_json_round_trip():
    """endpoint_access comes back from JSONB with string keys; passing an int
    key must not silently miss."""
    allowed, limit = rl.resolve_endpoint_limit("restricted", {"12": 30}, 12, account_default=60)
    assert allowed is True
    assert limit == 30


# ============================================================================
# Auth cache
# ============================================================================

@pytest.mark.asyncio
async def test_auth_record_round_trips_through_the_cache(fake_redis):
    record = {"id": 7, "username": "fleet-ops", "access_key": "k", "ttl": None, "rate_limit": 120}

    await rl.cache_auth("secret-key", record)
    cached = await rl.get_cached_auth("secret-key")

    # cache_auth stamps a version onto the record; everything else round-trips.
    assert {k: v for k, v in cached.items() if k != "v"} == record


@pytest.mark.asyncio
async def test_cached_auth_carries_the_backstop_ttl_by_default(fake_redis):
    """Not literally no TTL: a 24h self-healing floor sits under the no-TTL
    design, in case an invalidation is ever missed. Normal invalidation is
    direct delete + the version stamp, both immediate; this is only the net
    under both."""
    await rl.cache_auth("secret-key", {"id": 1})

    ttl = await fake_redis.ttl(rl.auth_cache_key("secret-key"))
    assert rl.AUTH_CACHE_BACKSTOP_TTL_SECONDS - 2 <= ttl <= rl.AUTH_CACHE_BACKSTOP_TTL_SECONDS


@pytest.mark.asyncio
async def test_ttl_zero_disables_the_backstop_entirely(fake_redis):
    """The literal no-TTL case, opted into explicitly with ttl=0."""
    await rl.cache_auth("secret-key", {"id": 1}, ttl=0)

    ttl = await fake_redis.ttl(rl.auth_cache_key("secret-key"))
    assert ttl == -1   # -1 means "exists, no expiry" in Redis


@pytest.mark.asyncio
async def test_explicit_ttl_still_overrides_the_no_ttl_default(fake_redis):
    await rl.cache_auth("secret-key", {"id": 1}, ttl=3600)

    ttl = await fake_redis.ttl(rl.auth_cache_key("secret-key"))
    assert 0 < ttl <= 3600


@pytest.mark.asyncio
async def test_raw_api_key_never_appears_in_a_key_name(fake_redis):
    await rl.cache_auth("super-secret-key", {"id": 1})

    assert "super-secret-key" not in rl.auth_cache_key("super-secret-key")
    assert all("super-secret-key" not in k for k in await fake_redis.keys("*"))


@pytest.mark.asyncio
async def test_invalidate_removes_the_cached_record(fake_redis):
    await rl.cache_auth("secret-key", {"id": 1})
    await rl.invalidate_auth("secret-key")

    assert await rl.get_cached_auth("secret-key") is None


@pytest.mark.asyncio
async def test_invalid_keys_are_negatively_cached(fake_redis):
    assert await rl.is_known_invalid("bogus") is False

    await rl.cache_invalid("bogus")
    assert await rl.is_known_invalid("bogus") is True


@pytest.mark.asyncio
async def test_cache_miss_when_redis_is_down(broken_redis):
    """A dead cache must read as a miss, so the caller falls back to Postgres."""
    assert await rl.get_cached_auth("secret-key") is None
    assert await rl.is_known_invalid("secret-key") is False


@pytest.mark.asyncio
async def test_corrupt_cache_entry_reads_as_a_miss(fake_redis):
    await fake_redis.set(rl.auth_cache_key("secret-key"), "not json")

    assert await rl.get_cached_auth("secret-key") is None


# ============================================================================
# Version stamp — the backstop for a missed direct-delete invalidation
# ============================================================================

@pytest.mark.asyncio
async def test_a_bumped_version_invalidates_every_cached_record(fake_redis):
    """This is the whole point of the version stamp: one INCR, and every
    no-TTL record everywhere reads as stale without deleting a single key."""
    await rl.cache_auth("key-a", {"id": 1})
    await rl.cache_auth("key-b", {"id": 2})

    assert await rl.get_cached_auth("key-a") is not None
    assert await rl.get_cached_auth("key-b") is not None

    await rl.bump_config_version()

    assert await rl.get_cached_auth("key-a") is None
    assert await rl.get_cached_auth("key-b") is None


@pytest.mark.asyncio
async def test_writes_after_a_bump_are_stamped_current_and_stay_valid(fake_redis):
    await rl.bump_config_version()
    await rl.cache_auth("key-a", {"id": 1})

    assert await rl.get_cached_auth("key-a") is not None


@pytest.mark.asyncio
async def test_version_defaults_to_zero_before_any_bump(fake_redis):
    assert await rl.get_config_version() == 0

    await rl.cache_auth("key-a", {"id": 1})
    assert await rl.get_cached_auth("key-a") is not None  # 0 == 0, still valid
