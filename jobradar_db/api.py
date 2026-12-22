"""Read-only REST API over the jobs saved by save_jobs.py.

    uvicorn jobradar_db.api:app --port 8010 --no-server-header
    then open http://127.0.0.1:8010 (search page) or http://127.0.0.1:8010/docs (API)
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import HTMLResponse, Response
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from jobradar_db import database_url, web


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """A pool of open connections, reused by every request (green code: no new connection per request)."""
    app.state.pool = ConnectionPool(database_url(), min_size=1, max_size=10, open=True)
    try:
        yield
    finally:
        app.state.pool.close()


app = FastAPI(
    title="job-radar-cloud API",
    version="0.6.0",
    description="Jobs collected by job-radar, stored in PostgreSQL. Read-only.",
    lifespan=lifespan,
)

# ---------- Input limits (OWASP API4: unrestricted resource consumption) ----------
MAX_PAGE = 100
MAX_OFFSET = 10_000                 # deep pages are slow in SQL and nobody needs them
MAX_ID = 2**63 - 1                  # PostgreSQL BIGINT
TEXT_PATTERN = r"^[^\x00-\x1f\x7f]*$"  # no NUL or control characters (PostgreSQL rejects NUL -> 500)
MAX_WORDS = 5                       # words per repeated filter (q, location)
DOCS_PATHS = {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """OWASP API8 (security misconfiguration): safe defaults on every response."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path == "/":  # the search page: its own stylesheet and form, never a script
        response.headers["Content-Security-Policy"] = web.CSP
    elif request.url.path not in DOCS_PATHS:  # Swagger UI needs scripts from a CDN; the JSON API needs nothing
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    return response


# ---------- Response shapes (they also become the OpenAPI docs at /docs) ----------

class JobOut(BaseModel):
    id: int
    title: str
    company: str
    url: str
    location: str
    modality: str
    countries: list[str]
    study: str
    closes_on: date | None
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


# ---------- Database connection: borrowed from the pool for one request ----------

def get_conn(request: Request) -> Iterator[psycopg.Connection]:
    with request.app.state.pool.connection() as conn:
        yield conn


# ---------- SQL ----------
# Every value from the user goes in as a %(parameter)s, never pasted into the text:
# that is what prevents SQL injection.

# Green code: first pick the jobs of the page (only the jobs table), then collect the skills of
# those jobs alone. Aggregating skills for every job and cutting the page afterwards does work
# proportional to the whole table on every request.
JOB_SELECT = """
WITH page AS (
    SELECT j.id, j.title, j.company, j.url, j.location, j.modality, j.countries, j.study, j.closes_on,
           j.score, j.passed_filters,
           j.salary_usd_month_min, j.salary_usd_month_max, j.first_seen_at
    FROM jobs AS j
    WHERE {where}
    {order_limit}
)
SELECT p.*,
       COALESCE(sk.matched, '{{}}') AS matched_skills,
       COALESCE(sk.missing, '{{}}') AS missing_skills
FROM page AS p
LEFT JOIN LATERAL (
    SELECT array_agg(s.name ORDER BY s.name) FILTER (WHERE js.has_it)     AS matched,
           array_agg(s.name ORDER BY s.name) FILTER (WHERE NOT js.has_it) AS missing
    FROM job_skills AS js
    JOIN skills     AS s ON s.id = js.skill_id
    WHERE js.job_id = p.id
) AS sk ON TRUE
"""

# "Enfermería" and "enfermeria" are the same word for whoever searches
PLAIN = "translate(lower({}), 'áéíóúüñ', 'aeiouun')"


def _has_any(column: str, param: str, start: str = "") -> str:
    """SQL: no words given, or `column` contains at least one. strpos (not LIKE): % and _ are plain characters.

    start=" " only accepts the beginning of a word: "Ica" is not in "Huancavelica".

    `column` and `param` are names written in this file; the words themselves travel as a parameter.
    """
    return f"""(%({param})s::text[] IS NULL OR EXISTS (
        SELECT 1 FROM unnest(%({param})s::text[]) AS w
        WHERE strpos('{start}' || {PLAIN.format(column)}, '{start}' || {PLAIN.format("w")}) > 0))"""  # noqa: S608


LIST_WHERE = f"""
    {_has_any("j.title || ' ' || j.study", "q")}
AND {_has_any("translate(j.location, '(/-', '   ')", "location", start=" ")}
AND (NOT %(open_only)s OR j.closes_on IS NULL OR j.closes_on >= (now() AT TIME ZONE 'America/Lima')::date)
AND j.score >= %(min_score)s
AND (%(modality)s::text IS NULL OR j.modality = %(modality)s)
AND (%(country)s::text  IS NULL OR EXISTS (
        SELECT 1 FROM unnest(j.countries) AS c WHERE lower(c) = lower(%(country)s)))
AND (%(skill)s::text    IS NULL OR EXISTS (
        SELECT 1 FROM job_skills AS js2 JOIN skills AS s2 ON s2.id = js2.skill_id
        WHERE js2.job_id = j.id AND lower(s2.name) = lower(%(skill)s)))
AND (NOT %(passed_only)s OR j.passed_filters)
"""  # noqa: S608 (only fixed names from this file are joined)

# A job named "Contador" goes before one that only accepts that degree
_ORDER = "ORDER BY {title_first} DESC, {t}.score DESC, {t}.first_seen_at DESC, {t}.id"
LIST_JOBS = JOB_SELECT.format(
    where=LIST_WHERE,
    order_limit=_ORDER.format(t="j", title_first=_has_any("j.title", "q")) + " LIMIT %(limit)s OFFSET %(offset)s",
) + _ORDER.format(t="p", title_first=_has_any("p.title", "q"))

GET_JOB = JOB_SELECT.format(where="j.id = %(id)s", order_limit="")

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


# ---------- Search page (HTML) ----------

LIMA = timezone(timedelta(hours=-5))  # Peru has no daylight saving time


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def search_page(
    puesto: str = "", lugar: str = "", modalidad: str = "",
    pagina: int = Query(1, ge=1, le=web.MAX_PAGES),
    conn: psycopg.Connection = Depends(get_conn),
) -> HTMLResponse:
    """Jobs in Peru for people: the same query as GET /jobs. Unknown choices count as "all"."""
    job = web.clean(puesto)
    department = lugar if lugar in web.DEPARTMENTS else ""
    modality = modalidad if modalidad in web.MODALITIES else ""
    jobs = fetch_all(conn, LIST_JOBS, {
        "q": web.search_words(job), "location": web.place_words(department), "open_only": True, "min_score": 0,
        "modality": modality or None, "country": "Peru", "skill": None, "passed_only": False,
        "limit": web.PAGE_SIZE + 1, "offset": (pagina - 1) * web.PAGE_SIZE,  # one more: is there a next page?
    })
    return HTMLResponse(web.render(jobs, job, department, modality, pagina, datetime.now(LIMA).date()))


@app.get("/web.css", include_in_schema=False)
def stylesheet() -> Response:
    return Response(web.CSS, media_type="text/css")


# ---------- Endpoints ----------

Word = Annotated[str, Field(min_length=2, max_length=80, pattern=TEXT_PATTERN)]

@app.get("/health", tags=["status"])
def health(conn: psycopg.Connection = Depends(get_conn)) -> dict:
    """Is the API up and can it reach the database?"""
    conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/jobs", response_model=list[JobOut], tags=["jobs"])
def list_jobs(
    q: Annotated[list[Word] | None, Query(max_length=MAX_WORDS, description=(
        "Career or job: words in the title or in the degree asked for. Repeat it to accept any of them: "
        "q=contador&q=contabilidad"))] = None,
    location: Annotated[list[Word] | None, Query(max_length=MAX_WORDS, description=(
        "City or department. Public-sector jobs usually name only the department: "
        "location=Huancayo&location=Junin"))] = None,
    open_only: bool = Query(True, description="Hide jobs whose closing date has passed"),
    min_score: int = Query(0, ge=0, le=100, description="Only jobs with at least this score"),
    modality: Literal["remote", "hybrid", "onsite", "unknown"] | None = Query(None),
    country: str | None = Query(None, max_length=80, pattern=TEXT_PATTERN,
                                description="e.g. Peru (not case-sensitive)"),
    skill: str | None = Query(None, max_length=80, pattern=TEXT_PATTERN,
                              description="Jobs that ask for this skill, e.g. AWS"),
    passed_only: bool = Query(False, description="Only jobs that pass the config.yaml filters"),
    limit: int = Query(20, ge=1, le=MAX_PAGE),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    conn: psycopg.Connection = Depends(get_conn),
) -> list[dict]:
    """Jobs, best score first; with `q`, those that say it in the title go before. Filters can be combined."""
    return fetch_all(conn, LIST_JOBS, {
        "q": q, "location": location, "open_only": open_only,
        "min_score": min_score, "modality": modality, "country": country, "skill": skill,
        "passed_only": passed_only, "limit": limit, "offset": offset,
    })


@app.get("/jobs/{job_id}", response_model=JobOut, tags=["jobs"],
         responses={404: {"description": "No job with that id"}})
def get_job(job_id: int = Path(ge=1, le=MAX_ID), conn: psycopg.Connection = Depends(get_conn)) -> dict:
    rows = fetch_all(conn, GET_JOB, {"id": job_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Job not found")
    return rows[0]


@app.get("/skills/top", response_model=list[SkillCount], tags=["skills"])
def top_skills(
    passed_only: bool = Query(False, description="Count only jobs that pass the filters"),
    limit: int = Query(15, ge=1, le=MAX_PAGE),
    conn: psycopg.Connection = Depends(get_conn),
) -> list[dict]:
    """Skills asked for most often."""
    return fetch_all(conn, TOP_SKILLS, {"passed_only": passed_only, "limit": limit})


@app.get("/skills/missing", response_model=list[SkillCount], tags=["skills"])
def missing_skills(
    limit: int = Query(15, ge=1, le=MAX_PAGE),
    conn: psycopg.Connection = Depends(get_conn),
) -> list[dict]:
    """Skills the profile lacks most often, in the jobs that pass the filters: what to learn next."""
    return fetch_all(conn, MISSING_SKILLS, {"limit": limit})
