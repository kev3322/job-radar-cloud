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
from confluent_kafka import KafkaException
from confluent_kafka.admin import AdminClient, NewTopic
from fastapi.testclient import TestClient

from factories import API_JOBS, API_PASSED
from jobradar_db import database_url, kafka_servers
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


@pytest.fixture
def test_db_url(conn, monkeypatch):
    """DATABASE_URL pointing at this test's throwaway schema, for code that opens its own connections."""
    schema = conn.execute("SHOW search_path").fetchone()[0]
    sep = "&" if "?" in database_url() else "?"
    monkeypatch.setenv("DATABASE_URL", f"{database_url()}{sep}options=-csearch_path%3D{schema}")
    return conn


@pytest.fixture
def kafka_admin():
    """Kafka admin client; skips the test without Kafka, unless REQUIRE_KAFKA is set (as in CI)."""
    admin = AdminClient({"bootstrap.servers": kafka_servers()})
    try:
        admin.list_topics(timeout=3)
    except KafkaException as e:
        if os.environ.get("REQUIRE_KAFKA"):  # in CI a green run must mean the Kafka tests really ran
            raise
        pytest.skip(f"Kafka not available ({e}): run `docker compose up -d`")
    return admin


@pytest.fixture
def new_topic(kafka_admin):
    """Creates throwaway topics on the local Kafka and deletes them afterwards."""
    created = []

    def make() -> str:
        name = f"test.{uuid.uuid4().hex[:12]}"
        kafka_admin.create_topics([NewTopic(name, num_partitions=1, replication_factor=1)])[name].result(timeout=10)
        created.append(name)
        return name

    yield make
    if created:
        for future in kafka_admin.delete_topics(created).values():
            future.result(timeout=10)
