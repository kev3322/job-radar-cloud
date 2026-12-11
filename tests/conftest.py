"""Each test gets its own empty schema in the local database, dropped afterwards.

Needs PostgreSQL running (`docker compose up -d`); otherwise the database tests are skipped.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import psycopg
import pytest

from jobradar_db import database_url

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_SQL = (ROOT / "db" / "schema.sql").read_text(encoding="utf-8")


@pytest.fixture
def conn():
    try:
        c = psycopg.connect(database_url(), connect_timeout=3, autocommit=True)
    except psycopg.OperationalError as e:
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
