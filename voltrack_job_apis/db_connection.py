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

DATABASE_URL = os.getenv("VOLTRACK_JOB_DB")

if not DATABASE_URL:
    raise ValueError("VOLTRACK_JOB_DB environment variable is not set")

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