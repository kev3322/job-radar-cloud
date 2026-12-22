from __future__ import annotations

from datetime import date
from pathlib import Path

from psycopg import sql

from factories import make_job
from jobradar_db.store import save_jobs

ROOT = Path(__file__).resolve().parent.parent
QUERIES = sorted((ROOT / "queries").glob("*.sql"))


def count(conn, table: str) -> int:
    return conn.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table))).fetchone()[0]


def test_saves_a_job_with_its_skills(conn):
    res = save_jobs(conn, [make_job()])
    assert (res.new, res.updated) == (1, 0)
    assert count(conn, "jobs") == 1
    rows = conn.execute("""
        SELECT s.name, js.has_it FROM job_skills js JOIN skills s ON s.id = js.skill_id ORDER BY s.name
    """).fetchall()
    assert rows == [("AWS", False), ("Python", True), ("SQL", True)]


def test_saving_twice_does_not_duplicate(conn):
    save_jobs(conn, [make_job()])
    first_seen = conn.execute("SELECT first_seen_at FROM jobs").fetchone()[0]
    res = save_jobs(conn, [make_job(score=90)])
    assert (res.new, res.updated) == (0, 1)
    assert count(conn, "jobs") == 1
    assert count(conn, "job_skills") == 3
    score, first, last = conn.execute("SELECT score, first_seen_at, last_seen_at FROM jobs").fetchone()
    assert score == 90             # updated with the latest data
    assert first == first_seen     # but we remember when it first appeared
    assert last >= first


def test_skills_are_shared_between_jobs(conn):
    save_jobs(conn, [make_job("1"), make_job("2", missing_skills=["AWS", "Kafka"])])
    assert count(conn, "skills") == 4  # Python, SQL, AWS, Kafka: each only once


def test_skills_are_replaced_when_they_change(conn):
    save_jobs(conn, [make_job()])
    save_jobs(conn, [make_job(matched_skills=["Python", "SQL", "AWS"], missing_skills=[])])
    has_aws = conn.execute("""
        SELECT js.has_it FROM job_skills js JOIN skills s ON s.id = js.skill_id WHERE s.name = 'AWS'
    """).fetchone()[0]
    assert has_aws is True
    assert count(conn, "job_skills") == 3


def test_salary_is_converted_to_usd_per_month(conn):
    job = make_job(salary_min=3000, salary_max=4000, salary_currency="PEN", salary_period="month")
    save_jobs(conn, [job], fx_to_usd={"PEN": 0.25})
    lo, hi = conn.execute("SELECT salary_usd_month_min, salary_usd_month_max FROM jobs").fetchone()
    assert (float(lo), float(hi)) == (750.0, 1000.0)


def test_passed_filters_flag_and_unknown_modality(conn):
    save_jobs(conn, [make_job("1"), make_job("2", modality="weird")], passed_keys={"getonbrd:1"})
    rows = conn.execute("SELECT job_key, passed_filters, modality FROM jobs ORDER BY job_key").fetchall()
    assert rows == [("getonbrd:1", True, "remote"), ("getonbrd:2", False, "unknown")]


def test_top_skills_query(conn):
    save_jobs(conn, [make_job("1"), make_job("2", matched_skills=["Python"], missing_skills=[])])
    rows = conn.execute((QUERIES[0]).read_text(encoding="utf-8")).fetchall()
    assert rows[0] == ("Python", 2)


def test_every_query_runs(conn):
    save_jobs(conn, [make_job("1", salary_min=1000, salary_currency="USD", salary_period="month"),
                     make_job("2", countries=["Chile", "Peru"], modality="hybrid")],
              passed_keys={"getonbrd:1"})
    assert len(QUERIES) == 5
    for q in QUERIES:
        cur = conn.execute(q.read_text(encoding="utf-8"))
        assert cur.fetchall(), f"{q.name} returned no rows"


def test_migrations_update_an_old_database_and_can_run_again(conn):
    """A database created before the columns existed gets them, keeps its jobs, and a second run changes nothing."""
    save_jobs(conn, [make_job("1")])
    conn.execute("ALTER TABLE jobs DROP COLUMN study, DROP COLUMN closes_on")
    for _ in range(2):
        for file in sorted((ROOT / "db" / "migrations").glob("*.sql")):
            conn.execute(file.read_text(encoding="utf-8"))
    save_jobs(conn, [make_job("1", study="Bachiller en Derecho", closes_on=date(2026, 12, 31))])
    rows = conn.execute("SELECT study, closes_on FROM jobs").fetchall()
    assert rows == [("Bachiller en Derecho", date(2026, 12, 31))]
