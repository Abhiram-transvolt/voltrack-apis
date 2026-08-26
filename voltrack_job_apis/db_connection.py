import os
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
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

if not VOLTRACK_JOBS_CLONE_URL:
    raise ValueError("VOLTRACK_JOBS_CLONE_URL environment variable is not set")


POOL_KWARGS = dict(pool_pre_ping=True, pool_size=10, max_overflow=15, pool_timeout=30, pool_recycle=1800)

engine = create_engine(DATABASE_URL, **POOL_KWARGS)
voltrack_jobs_clone_engine = create_engine(VOLTRACK_JOBS_CLONE_URL, **POOL_KWARGS)

if VOLTRACK_RAW_DB_URL:
    raw_db_engine = create_engine(VOLTRACK_RAW_DB_URL, **POOL_KWARGS)
else:
    raw_db_engine = None

if TELEMETRY_DB_URL:
    telemetry_db_engine = create_engine(TELEMETRY_DB_URL, **POOL_KWARGS)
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
    if not raw_db_engine:
        raise HTTPException(status_code=500, detail="Raw DB not configured")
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

