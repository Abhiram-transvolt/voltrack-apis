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
VOLTRACK_RAW_DB_URL = os.getenv("VOLTRACK_RAW_DB_URL")
VOLTRACK_JOBS_CLONE_URL = os.getenv("VOLTRACK_JOBS_CLONE_URL")
TELEMETRY_DB_URL = os.getenv("TELEMETRY_DB_URL")

if not DATABASE_URL:
    raise ValueError("VOLTRACK_JOB_DB environment variable is not set")

if not VOLTRACK_RAW_DB_URL:
    raise ValueError("VOLTRACK_RAW_DB_URL environment variable is not set")

if not VOLTRACK_JOBS_CLONE_URL:
    raise ValueError("VOLTRACK_JOBS_CLONE_URL environment variable is not set")


engine = create_engine(DATABASE_URL, pool_pre_ping=True)
raw_db_engine = create_engine(VOLTRACK_RAW_DB_URL, pool_pre_ping=True)
voltrack_jobs_clone_engine = create_engine(VOLTRACK_JOBS_CLONE_URL, pool_pre_ping=True)

if TELEMETRY_DB_URL:
    telemetry_db_engine = create_engine(TELEMETRY_DB_URL, pool_pre_ping=True)
else:
    telemetry_db_engine = None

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

def get_raw_db():
    """Provide raw database session to FastAPI routes."""
    db = sessionmaker(autocommit=False, autoflush=False, bind=raw_db_engine)()
    try:
        yield db
    finally:
        db.close()

def get_jobs_clone_db():
    """Provide jobs clone database session to FastAPI routes."""
    db = sessionmaker(autocommit=False, autoflush=False, bind=voltrack_jobs_clone_engine)()
    try:
        yield db
    finally:
        db.close()        

def get_telemetry_db():
    """Provide telemetry database session to FastAPI routes."""
    if not telemetry_db_engine:
        raise HTTPException(status_code=500, detail="Telemetry DB not configured")
    db = sessionmaker(autocommit=False, autoflush=False, bind=telemetry_db_engine)()
    try:
        yield db
    finally:
        db.close()

