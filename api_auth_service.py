"""
Authentication Service Module

Provides database connection management and authentication utilities
for API key verification.
"""

import os
from datetime import datetime, timezone
from typing import Optional, Dict, List
from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, Session
from dotenv import load_dotenv

load_dotenv()

# ============================================================================
# Database Configuration
# ============================================================================

DATABASE_URL = os.getenv("AUTH_DB_URL")

if not DATABASE_URL:
    raise ValueError("AUTH_DB_URL environment variable is not set")

engine = create_engine(DATABASE_URL, pool_pre_ping=True)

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
        Process each request through authentication validation.
        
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
        
        # Get API key from header
        api_key = request.headers.get("x-api-key")
        
        if not api_key:
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Missing API key header (x-api-key)"}
            )
        
        # Validate API key
        db = SessionLocal()
        try:
            auth_data = await self._validate_api_key(api_key, db)
            
            # Attach auth data to request state for route handlers
            request.state.auth = auth_data
            request.state.db = db
            
            response = await call_next(request)
            return response
            
        except HTTPException as e:
            return JSONResponse(
                status_code=e.status_code,
                content={"detail": e.detail}
            )
        finally:
            db.close()
    
    async def _validate_api_key(self, api_key: str, db: Session) -> Dict:
        """
        Internal method to validate API key.
        
        Args:
            api_key: API key to validate
            db: Database session
            
        Returns:
            Dictionary with authentication details
            
        Raises:
            HTTPException: If API key is invalid or expired
        """
        query = text("""
            SELECT id, username, access_key, ttl, created_at, updated_at
            FROM tmpl_api_auth
            WHERE access_key = :key
        """)
        
        result = db.execute(query, {"key": api_key}).fetchone()
        
        if not result:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key"
            )
        
        # Check if expired
        if result.ttl is not None and datetime.now(timezone.utc) > result.ttl:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="API key has expired"
            )
        
        return {
            "id": result.id,
            "username": result.username,
            "access_key": result.access_key,
            "ttl": result.ttl.isoformat() if result.ttl else None
        }