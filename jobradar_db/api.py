"""Read-only REST API over the jobs saved by save_jobs.py.

    uvicorn jobradar_db.api:app --reload
    then open http://127.0.0.1:8000/docs
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterator, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query
from psycopg.rows import dict_row
from pydantic import BaseModel

from jobradar_db import database_url

app = FastAPI(
    title="job-radar-cloud API",
    version="0.2.0",
    description="Jobs collected by job-radar, stored in PostgreSQL. Read-only.",
)


# ---------- Response shapes (they also become the OpenAPI docs at /docs) ----------

class JobOut(BaseModel):
    id: int
    title: str
    company: str
    url: str
    modality: str
    countries: list[str]
    score: int
    passed_filters: bool
    salary_usd_month_min: float | None
    salary_usd_month_max: float | None
    first_seen_at: datetime
    matched_skills: list[str]
    missing_skills: list[str]


class SkillCount(BaseModel):
    skill: str
    jobs: int


# ---------- Database connection: one per request ----------

def get_conn() -> Iterator[psycopg.Connection]:
    with psycopg.connect(database_url()) as conn:
        yield conn


# ---------- SQL ----------
# Every value from the user goes in as a %(parameter)s, never pasted into the text:
# that is what prevents SQL injection.

JOB_SELECT = """
SELECT j.id, j.title, j.company, j.url, j.modality, j.countries, j.score, j.passed_filters,
       j.salary_usd_month_min, j.salary_usd_month_max, j.first_seen_at,
       COALESCE(array_agg(s.name ORDER BY s.name) FILTER (WHERE js.has_it), '{{}}')     AS matched_skills,
       COALESCE(array_agg(s.name ORDER BY s.name) FILTER (WHERE NOT js.has_it), '{{}}') AS missing_skills
FROM jobs AS j
LEFT JOIN job_skills AS js ON js.job_id = j.id
LEFT JOIN skills     AS s  ON s.id = js.skill_id
WHERE {where}
GROUP BY j.id
"""

LIST_WHERE = """
    j.score >= %(min_score)s
AND (%(modality)s::text IS NULL OR j.modality = %(modality)s)
AND (%(country)s::text  IS NULL OR EXISTS (
        SELECT 1 FROM unnest(j.countries) AS c WHERE lower(c) = lower(%(country)s)))
AND (%(skill)s::text    IS NULL OR EXISTS (
        SELECT 1 FROM job_skills AS js2 JOIN skills AS s2 ON s2.id = js2.skill_id
        WHERE js2.job_id = j.id AND lower(s2.name) = lower(%(skill)s)))
AND (NOT %(passed_only)s OR j.passed_filters)
"""

LIST_JOBS = JOB_SELECT.format(where=LIST_WHERE) + """
ORDER BY j.score DESC, j.first_seen_at DESC, j.id
LIMIT %(limit)s OFFSET %(offset)s
"""

GET_JOB = JOB_SELECT.format(where="j.id = %(id)s")

TOP_SKILLS = """
SELECT s.name AS skill, COUNT(*) AS jobs
FROM job_skills AS js
JOIN skills     AS s ON s.id = js.skill_id
JOIN jobs       AS j ON j.id = js.job_id
WHERE (NOT %(passed_only)s OR j.passed_filters)
GROUP BY s.name
ORDER BY jobs DESC, skill
LIMIT %(limit)s
"""

MISSING_SKILLS = """
SELECT s.name AS skill, COUNT(*) AS jobs
FROM job_skills AS js
JOIN skills     AS s ON s.id = js.skill_id
JOIN jobs       AS j ON j.id = js.job_id
WHERE NOT js.has_it AND j.passed_filters
GROUP BY s.name
ORDER BY jobs DESC, skill
LIMIT %(limit)s
"""


def fetch_all(conn: psycopg.Connection, sql: str, params: dict) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


# ---------- Endpoints ----------

@app.get("/health", tags=["status"])
def health(conn: psycopg.Connection = Depends(get_conn)) -> dict:
    """Is the API up and can it reach the database?"""
    conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/jobs", response_model=list[JobOut], tags=["jobs"])
def list_jobs(
    min_score: int = Query(0, ge=0, le=100, description="Only jobs with at least this score"),
    modality: Literal["remote", "hybrid", "onsite", "unknown"] | None = Query(None),
    country: str | None = Query(None, max_length=80, description="e.g. Peru (not case-sensitive)"),
    skill: str | None = Query(None, max_length=80, description="Jobs that ask for this skill, e.g. AWS"),
    passed_only: bool = Query(False, description="Only jobs that pass your config.yaml filters"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    conn: psycopg.Connection = Depends(get_conn),
) -> list[dict]:
    """Jobs, best score first. Filters can be combined."""
    return fetch_all(conn, LIST_JOBS, {
        "min_score": min_score, "modality": modality, "country": country, "skill": skill,
        "passed_only": passed_only, "limit": limit, "offset": offset,
    })


@app.get("/jobs/{job_id}", response_model=JobOut, tags=["jobs"],
         responses={404: {"description": "No job with that id"}})
def get_job(job_id: int, conn: psycopg.Connection = Depends(get_conn)) -> dict:
    rows = fetch_all(conn, GET_JOB, {"id": job_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Job not found")
    return rows[0]


@app.get("/skills/top", response_model=list[SkillCount], tags=["skills"])
def top_skills(
    passed_only: bool = Query(False, description="Count only jobs that pass your filters"),
    limit: int = Query(15, ge=1, le=100),
    conn: psycopg.Connection = Depends(get_conn),
) -> list[dict]:
    """Skills asked for most often."""
    return fetch_all(conn, TOP_SKILLS, {"passed_only": passed_only, "limit": limit})


@app.get("/skills/missing", response_model=list[SkillCount], tags=["skills"])
def missing_skills(
    limit: int = Query(15, ge=1, le=100),
    conn: psycopg.Connection = Depends(get_conn),
) -> list[dict]:
    """Skills you lack most often, in the jobs that pass your filters: what to learn next."""
    return fetch_all(conn, MISSING_SKILLS, {"limit": limit})
