"""Each test gets its own empty schema in the local database, dropped afterwards.

Needs PostgreSQL running (`docker compose up -d`); otherwise the database tests are skipped,
unless REQUIRE_DB is set (as in CI), where they fail.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from factories import API_JOBS, API_PASSED
from jobradar_db import database_url
from jobradar_db.api import app, get_conn
from jobradar_db.store import save_jobs

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_SQL = (ROOT / "db" / "schema.sql").read_text(encoding="utf-8")


@pytest.fixture
def conn():
    try:
        c = psycopg.connect(database_url(), connect_timeout=3, autocommit=True)
    except psycopg.OperationalError as e:
        if os.environ.get("REQUIRE_DB"):  # set in CI: a green run must mean the tests really ran
            raise
        pytest.skip(f"PostgreSQL not available ({e.__class__.__name__}): run `docker compose up -d`")
    schema = f"test_{uuid.uuid4().hex[:12]}"
    c.execute(f"CREATE SCHEMA {schema}")
    c.execute(f"SET search_path TO {schema}")
    c.execute(SCHEMA_SQL)
    try:
        yield c
    finally:
        c.execute(f"DROP SCHEMA {schema} CASCADE")
        c.close()


@pytest.fixture
def client(conn):
    """The API, talking to this test's throwaway schema (with 3 sample jobs) instead of the real data."""
    save_jobs(conn, API_JOBS, passed_keys=API_PASSED)
    app.dependency_overrides[get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()
