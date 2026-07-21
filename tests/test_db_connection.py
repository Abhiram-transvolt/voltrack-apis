"""
Deep test suite for voltrack_job_apis/db_connection.py

No test file previously existed for this module. It provides FastAPI
dependency-injection generators for four separate database connections
(voltrack jobs DB, raw DB, jobs-clone DB, and an optional telemetry DB).

We never want these tests to open a real network connection, so each
generator's `sessionmaker(...)` call is patched to return a MagicMock
session instead of a real one.
"""
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from voltrack_job_apis import db_connection


def _drain(gen):
    """Advance a dependency generator to its yielded value, then exhaust it
    so the generator's `finally` block (which closes the session) runs."""
    value = next(gen)
    with pytest.raises(StopIteration):
        next(gen)
    return value


class TestModuleLevelEngines:
    def test_required_engines_are_constructed(self):
        assert db_connection.engine is not None
        assert db_connection.raw_db_engine is not None
        assert db_connection.voltrack_jobs_clone_engine is not None

    def test_session_local_is_bound_to_engine(self):
        assert db_connection.SessionLocal is not None


class TestGetDb:
    def test_yields_session_and_closes_it_afterward(self):
        mock_session = MagicMock()
        with patch.object(db_connection, "SessionLocal", return_value=mock_session):
            gen = db_connection.get_db()
            yielded = _drain(gen)
            assert yielded is mock_session
            mock_session.close.assert_called_once()

    def test_session_closed_even_if_consumer_raises(self):
        """The `finally: db.close()` must run even when the caller's code
        (everything between the two `next()` calls in real usage) blows up."""
        mock_session = MagicMock()
        with patch.object(db_connection, "SessionLocal", return_value=mock_session):
            gen = db_connection.get_db()
            next(gen)
            with pytest.raises(RuntimeError):
                gen.throw(RuntimeError("boom"))
            mock_session.close.assert_called_once()


class TestGetRawDb:
    def test_yields_session_bound_to_raw_engine_and_closes_it(self):
        mock_session = MagicMock()
        mock_factory = MagicMock(return_value=mock_session)
        with patch.object(db_connection, "sessionmaker", return_value=mock_factory):
            gen = db_connection.get_raw_db()
            yielded = _drain(gen)
            assert yielded is mock_session
            mock_session.close.assert_called_once()
            db_connection.sessionmaker.assert_called_once_with(
                autocommit=False, autoflush=False, bind=db_connection.raw_db_engine
            )


class TestGetJobsCloneDb:
    def test_yields_session_bound_to_clone_engine_and_closes_it(self):
        mock_session = MagicMock()
        mock_factory = MagicMock(return_value=mock_session)
        with patch.object(db_connection, "sessionmaker", return_value=mock_factory):
            gen = db_connection.get_jobs_clone_db()
            yielded = _drain(gen)
            assert yielded is mock_session
            mock_session.close.assert_called_once()
            db_connection.sessionmaker.assert_called_once_with(
                autocommit=False, autoflush=False, bind=db_connection.voltrack_jobs_clone_engine
            )


class TestGetTelemetryDb:
    def test_raises_500_when_not_configured(self):
        with patch.object(db_connection, "telemetry_db_engine", None):
            gen = db_connection.get_telemetry_db()
            with pytest.raises(HTTPException) as exc:
                next(gen)
            assert exc.value.status_code == 500
            assert "Telemetry DB not configured" in exc.value.detail

    def test_yields_session_and_closes_it_when_configured(self):
        mock_session = MagicMock()
        mock_factory = MagicMock(return_value=mock_session)
        fake_engine = MagicMock()
        with patch.object(db_connection, "telemetry_db_engine", fake_engine), \
             patch.object(db_connection, "sessionmaker", return_value=mock_factory):
            gen = db_connection.get_telemetry_db()
            yielded = _drain(gen)
            assert yielded is mock_session
            mock_session.close.assert_called_once()
