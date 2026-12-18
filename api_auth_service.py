"""
Authentication Service Module

Provides database connection management and authentication utilities
for API key verification, plus per-user rate limiting.

Request flow
------------
    1. Excluded path or CORS preflight  -> pass straight through
    2. Missing x-api-key               -> 401
    3. Authenticate                    -> Redis auth cache, Postgres on a miss
    4. Rate limit                      -> Redis counter, 1 minute window
    5. Handler                         -> X-RateLimit-* headers on the response
    6. Usage log                       -> queued, written by a background task

Steps 3 and 4 degrade gracefully when Redis is unavailable: authentication
falls back to Postgres, and the rate limiter fails open by default. Step 6 adds
no database work to the request, it only enqueues.

Every outcome is logged, including the 401/403/429 refusals and unhandled
exceptions. Who is being refused is the most useful thing in the dataset.
"""

import os
import time
import logging
from datetime import datetime, timezone
from typing import Optional, Dict, List
from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.concurrency import run_in_threadpool
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, Session
from dotenv import load_dotenv

import rate_limit_service as rate_limit
import usage_log_service as usage_log
import request_timing

# Time every SQLAlchemy query against the current request (no-op outside one).
request_timing.install_sqlalchemy_hooks()
import endpoint_resolver

load_dotenv()

logger = logging.getLogger(__name__)

# ============================================================================
# Database Configuration
# ============================================================================

DATABASE_URL = os.getenv("VOLTRACK_PROD_DB_URL")

if not DATABASE_URL:
    raise ValueError("VOLTRACK_PROD_DB_URL environment variable is not set")

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=15,
    pool_timeout=30,
    pool_recycle=1800,
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)


def get_db():
    """Provide database session to FastAPI routes."""
    db = SessionLocal()
    try:
        yield db
    finally:
        # See the matching comment in _load_api_key: an explicit rollback
        # before close guarantees no open transaction survives back into the
        # pool, whether or not the route handler committed.
        db.rollback()
        db.close()


# ============================================================================
# Authentication Middleware
# ============================================================================

class AuthMiddleware(BaseHTTPMiddleware):
    """
    Middleware to validate API key and attach user info to request state.
    
    Validates the API key on every request and stores authentication
    details in request.state for easy access in route handlers.
    """
    
    def __init__(self, app, exclude_paths: Optional[List[str]] = None):
        """
        Initialize the authentication middleware.
        
        Args:
            app: FastAPI application instance
            exclude_paths: List of paths to exclude from authentication (e.g., ["/", "/docs"])
        """
        super().__init__(app)
        self.exclude_paths = exclude_paths or ["/", "/docs", "/redoc", "/openapi.json"]
    
    async def dispatch(self, request: Request, call_next):
        """
        Time the request, run auth and rate limiting, then queue a usage row.

        Args:
            request: Incoming request
            call_next: Next middleware or route handler

        Returns:
            Response from the route handler or error response
        """
        # Skip authentication for excluded paths
        if request.url.path in self.exclude_paths:
            return await call_next(request)

        # Skip authentication for OPTIONS requests (CORS preflight)
        if request.method == "OPTIONS":
            return await call_next(request)

        requested_at = datetime.now(timezone.utc)
        started = time.perf_counter()
        status_code = 500
        response_bytes = None
        timing = request_timing.begin()

        try:
            response = await self._handle(request, call_next)
            status_code = response.status_code
            # Only known when the response declares a length; streamed bodies
            # have none, and that is recorded as NULL, not guessed.
            length = response.headers.get("content-length")
            response_bytes = int(length) if length and length.isdigit() else None
            return response
        finally:
            # In a finally block so refusals and unhandled exceptions are
            # recorded too, not just the requests that succeeded.
            auth = getattr(request.state, "auth", None)
            usage_log.record(
                user_id=auth["id"] if auth else None,
                username=auth.get("username") if auth else None,
                method=request.method,
                endpoint=self._endpoint_template(request),
                status_code=status_code,
                duration_ms=int((time.perf_counter() - started) * 1000),
                requested_at=requested_at,
                response_bytes=response_bytes,
                **timing.snapshot_ms(),
            )

    async def _handle(self, request: Request, call_next):
        """Authentication and rate limiting. Returns the response to send."""
        # Get API key from header
        api_key = request.headers.get("x-api-key")

        if not api_key:
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Missing API key header (x-api-key)"}
            )

        # --- Step 1: authenticate (Redis first, Postgres on a miss) ---
        timing = request_timing.current()
        auth_started = time.perf_counter()
        try:
            auth_data = await self._authenticate(api_key)
        except HTTPException as e:
            return JSONResponse(
                status_code=e.status_code,
                content={"detail": e.detail}
            )
        finally:
            if timing is not None:
                timing.add("auth", time.perf_counter() - auth_started)
                # Lookups made while authenticating belong to auth_ms, not to
                # the route handler's db_ms.
                timing.reset_queries()

        # Attach immediately: the usage log reads this in dispatch's finally
        # block, and a request refused at any step below still has a known user.
        request.state.auth = auth_data

        # --- Step 2: which endpoint is this, per the registry, not the URL ---
        code = endpoint_resolver.resolve(request.url.path)

        if code is None:
            # Not a known route (a 404, or a path outside the registry). No
            # access or rate-limit decision applies, let routing 404 it
            # normally rather than gating something that doesn't exist.
            response = await call_next(request)
            return response

        request.state.endpoint_code = code

        # --- Step 3: is this token granted this endpoint, and at what limit ---
        allowed, limit = rate_limit.resolve_endpoint_limit(
            auth_data.get("access_mode", "open"),
            auth_data.get("endpoint_access") or {},
            code,
            auth_data.get("rate_limit"),
        )

        if not allowed:
            logger.warning(
                "Denied '%s' (id=%s) for endpoint %d, not granted (restricted mode)",
                auth_data.get("username"), auth_data["id"], code
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "detail": "This token is not permitted to call this endpoint. "
                              "Please contact your administrator.",
                },
                headers={"X-RateLimit-Scope": f"endpoint:{code}"},
            )

        # --- Step 4: enforce the resolved per-minute quota for this endpoint ---
        result = await rate_limit.check_rate_limit(auth_data["id"], code, limit)

        # limit == 0 (explicit suspension of just this endpoint, or of the
        # whole account) is refused with 403, not 429. 429 means "slow down
        # and retry", and a client honouring Retry-After would retry forever
        # against something that will never succeed until an admin changes it.
        if result.blocked:
            logger.warning(
                "Blocked '%s' (id=%s) on endpoint %d, limit=0",
                auth_data.get("username"), auth_data["id"], code
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": result.message, "limit_per_minute": 0},
                headers={**result.headers(), "X-RateLimit-Scope": f"endpoint:{code}"},
            )

        if not result.allowed:
            logger.info(
                "Rate limit exceeded for '%s' (id=%s) on endpoint %d (limit=%s/min)",
                auth_data.get("username"), auth_data["id"], code, result.limit
            )
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={
                    "detail": result.message,
                    "limit_per_minute": result.limit,
                    "retry_after_seconds": result.retry_after,
                },
                headers={**result.headers(), "Retry-After": str(result.retry_after),
                         "X-RateLimit-Scope": f"endpoint:{code}"},
            )

        # --- Step 5: hand off to the route handler ---
        response = await call_next(request)
        response.headers.update(result.headers())
        response.headers["X-RateLimit-Scope"] = f"endpoint:{code}"
        return response

    @staticmethod
    def _endpoint_template(request: Request) -> str:
        """
        The matched route template, e.g. "/api/v1/vehicle/{vehicle_id}".

        Never the substituted URL: raw paths would make endpoint cardinality
        unbounded, which breaks the daily rollup and drags identifiers into
        long-term storage.

        Uses the same registry-backed resolver that decides access and rate
        limits in _handle, so the usage log and the enforcement path can never
        disagree about which endpoint a request belongs to. Anything that
        matches nothing (a 404, or a path outside the registry) collapses to
        one value, otherwise a scanner probing random URLs would invent
        endpoints without limit.
        """
        template = endpoint_resolver.resolve_template(request.url.path)
        return template or usage_log.UNMATCHED_ENDPOINT

    async def _authenticate(self, api_key: str) -> Dict:
        """
        Resolve an API key to its auth record, using Redis as a read-through cache.

        Args:
            api_key: API key from the x-api-key header

        Returns:
            Dictionary with authentication details, including the user's rate_limit

        Raises:
            HTTPException: If the API key is invalid or expired
        """
        # Recently rejected key: answer without touching Postgres.
        if await rate_limit.is_known_invalid(api_key):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key"
            )

        cached = await rate_limit.get_cached_auth(api_key)
        if cached is not None:
            # The key's own ttl can fall due while the entry is still cached.
            if self._is_expired(cached.get("ttl")):
                await rate_limit.invalidate_auth(api_key)
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="API key has expired"
                )
            return cached

        # Cache miss. SQLAlchemy is blocking, so keep it off the event loop.
        auth_data = await run_in_threadpool(self._load_api_key, api_key)

        if auth_data is None:
            await rate_limit.cache_invalid(api_key)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key"
            )

        if self._is_expired(auth_data["ttl"]):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="API key has expired"
            )

        await rate_limit.cache_auth(api_key, auth_data, ttl=self._cache_ttl(auth_data["ttl"]))
        return auth_data

    @staticmethod
    def _load_api_key(api_key: str) -> Optional[Dict]:
        """
        Read an API key record from Postgres.

        Runs in a worker thread. Returns None when the key does not exist,
        expiry is checked by the caller so an expired key is never cached.
        """
        db = SessionLocal()
        try:
            query = text("""
                SELECT id, username, access_key, ttl, rate_limit,
                       access_mode, endpoint_access, created_at, updated_at
                FROM tmpl_api_auth
                WHERE access_key = :key
            """)

            result = db.execute(query, {"key": api_key}).fetchone()

            if not result:
                return None

            return {
                "id": result.id,
                "username": result.username,
                "access_key": result.access_key,
                "ttl": result.ttl.isoformat() if result.ttl else None,
                "rate_limit": result.rate_limit,
                "access_mode": result.access_mode,
                # JSONB comes back already deserialized as a dict via psycopg2.
                "endpoint_access": result.endpoint_access or {},
            }
        finally:
            # Explicit rollback before close: this is a read-only lookup, but
            # SQLAlchemy still opens a transaction for it under autocommit=False,
            # and under concurrent load (a cold Redis cache sending every request
            # here at once) sessions were observed returning to the pool without
            # it, leaving the connection idle in transaction and eventually
            # blocking anything that needs a table-level lock (e.g. a migration).
            # A rollback here is a no-op on a clean session and guarantees the
            # connection goes back to the pool with no open transaction either way.
            db.rollback()
            db.close()

    @staticmethod
    def _is_expired(ttl: Optional[str]) -> bool:
        """Return True if an ISO-8601 ttl lies in the past. A null ttl never expires."""
        if not ttl:
            return False

        try:
            expires_at = datetime.fromisoformat(ttl)
        except ValueError:
            return False

        # Rows written without a timezone are read as UTC.
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)

        return datetime.now(timezone.utc) > expires_at

    @staticmethod
    def _cache_ttl(ttl: Optional[str]) -> int:
        """
        Cache lifetime for an auth record.

        Never outlives the API key itself: if the key expires sooner than the
        configured cache TTL, the shorter of the two wins.
        """
        if not ttl:
            return rate_limit.AUTH_CACHE_TTL

        try:
            expires_at = datetime.fromisoformat(ttl)
        except ValueError:
            return rate_limit.AUTH_CACHE_TTL

        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)

        remaining = int((expires_at - datetime.now(timezone.utc)).total_seconds())
        return max(min(rate_limit.AUTH_CACHE_TTL, remaining), 0)