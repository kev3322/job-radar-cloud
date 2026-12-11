"""The command-line scripts and the real database dependency, against the test schema."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import run_query
import save_jobs
from factories import make_job
from jobradar_db import database_url
from jobradar_db.api import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def test_db_url(conn, monkeypatch):
    """DATABASE_URL pointing at this test's throwaway schema, for code that opens its own connections."""
    schema = conn.execute("SHOW search_path").fetchone()[0]
    sep = "&" if "?" in database_url() else "?"
    monkeypatch.setenv("DATABASE_URL", f"{database_url()}{sep}options=-csearch_path%3D{schema}")
    return conn


def test_as_table():
    assert run_query.as_table(["skill", "jobs"], [("Python", 2), (None, 1)]) == (
        "skill  | jobs\n"
        "-------+-----\n"
        "Python | 2   \n"
        "       | 1   \n"
        "(2 rows)"
    )


def test_run_query_prints_every_statement(test_db_url, tmp_path, capsys):
    sql = tmp_path / "q.sql"
    sql.write_text("INSERT INTO skills (name) VALUES ('Go'); SELECT name FROM skills;", encoding="utf-8")
    assert run_query.main([str(sql)]) == 0
    out = capsys.readouterr().out
    assert "INSERT 0 1" in out and "Go" in out and "(1 rows)" in out


def test_run_query_needs_one_file(capsys):
    assert run_query.main([]) == 2
    assert "run_query.py" in capsys.readouterr().err


def test_save_jobs_script_end_to_end(test_db_url, monkeypatch, capsys):
    """The whole script with job-radar's network calls replaced by two known jobs."""
    jobs = [make_job("1", title="Backend Developer"), make_job("2", title="Senior Staff Engineer")]
    monkeypatch.setattr(save_jobs.pipeline, "collect", lambda cfg: list(jobs))
    monkeypatch.setattr(save_jobs.pipeline, "analyze", lambda js, profile: js)
    monkeypatch.setattr(save_jobs.fx, "resolve", lambda cfg: {})
    args = ["--config", str(ROOT / "config.yaml"), "--profile", str(ROOT / "profile.yaml")]

    assert save_jobs.main(args) == 0
    assert "2 new, 0 already in the database" in capsys.readouterr().out
    assert save_jobs.main(args) == 0  # second run: nothing duplicated
    assert "0 new, 2 already in the database" in capsys.readouterr().out
    assert test_db_url.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 2


def test_real_database_dependency(test_db_url):
    """/health through the real pool (no override). `with` runs the app's startup and shutdown."""
    app.dependency_overrides.clear()
    with TestClient(app) as client:
        for _ in range(3):  # connections are returned to the pool and reused
            assert client.get("/health").json() == {"status": "ok"}
        assert client.app.state.pool.get_stats()["pool_size"] <= 10
