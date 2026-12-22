"""Saves jobs into PostgreSQL without duplicates.

save_jobs() takes job-radar Job objects; save_rows() takes plain dicts (from Kafka messages), so the saver
service does not need job-radar installed.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # only for type hints: importing job-radar at runtime is not needed here
    from job_radar.models import Job

# Insert a job, or update it if its job_key already exists (an "upsert").
# first_seen_at is kept from the first time; last_seen_at moves to now.
# (xmax = 0) is TRUE only for a freshly inserted row: it tells new from updated.
UPSERT_JOB = """
INSERT INTO jobs (job_key, source, title, company, url, location, countries, modality,
                  salary_usd_month_min, salary_usd_month_max, score, passed_filters, posted_at,
                  study, closes_on)
VALUES (%(job_key)s, %(source)s, %(title)s, %(company)s, %(url)s, %(location)s, %(countries)s,
        %(modality)s, %(salary_min)s, %(salary_max)s, %(score)s, %(passed)s, %(posted_at)s,
        %(study)s, %(closes_on)s)
ON CONFLICT (job_key) DO UPDATE SET
    title                = EXCLUDED.title,
    company              = EXCLUDED.company,
    url                  = EXCLUDED.url,
    location             = EXCLUDED.location,
    countries            = EXCLUDED.countries,
    modality             = EXCLUDED.modality,
    salary_usd_month_min = EXCLUDED.salary_usd_month_min,
    salary_usd_month_max = EXCLUDED.salary_usd_month_max,
    score                = EXCLUDED.score,
    passed_filters       = EXCLUDED.passed_filters,
    posted_at            = EXCLUDED.posted_at,
    study                = EXCLUDED.study,
    closes_on            = EXCLUDED.closes_on,
    last_seen_at         = now()
RETURNING id, (xmax = 0) AS inserted
"""

# DO UPDATE (instead of DO NOTHING) so RETURNING gives the id even when the skill exists.
UPSERT_SKILL = """
INSERT INTO skills (name) VALUES (%s)
ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name
RETURNING id
"""

MODALITIES = {"remote", "hybrid", "onsite"}


def safe_url(url: str | None) -> str:
    """Only http(s) links from job boards (OWASP API10: unsafe consumption of APIs).

    A board could send "javascript:..." or "data:..."; any page that shows the link would then run it (XSS).
    """
    url = (url or "").strip()
    return url if url.lower().startswith(("https://", "http://")) else ""


@dataclass
class SaveResult:
    new: int = 0
    updated: int = 0


def job_row(job: Job, passed: bool, fx_to_usd: dict[str, float] | None) -> dict:
    """A Job as the values for UPSERT_JOB."""
    lo, hi = job.monthly_salary_usd(fx_to_usd)
    return {
        "job_key": job.key,
        "source": job.source,
        "title": job.title,
        "company": job.company or "",
        "url": safe_url(job.url),
        "location": job.location or "",
        "countries": list(job.countries),
        "modality": job.modality if job.modality in MODALITIES else "unknown",
        "salary_min": round(lo, 2) if lo is not None else None,
        "salary_max": round(hi, 2) if hi is not None else None,
        "score": max(0, min(100, int(job.score))),
        "passed": passed,
        "posted_at": job.posted_at,
        "study": job.study or "",
        "closes_on": job.closes_on,
    }


def job_rows(jobs: Iterable[Job], passed_keys: set[str], fx_to_usd: dict[str, float] | None) -> Iterable[dict]:
    """Every Job as a row dict with its skills, the same shape as a jobs.raw message."""
    for job in jobs:
        yield {**job_row(job, job.key in passed_keys, fx_to_usd),
               "matched_skills": job.matched_skills, "missing_skills": job.missing_skills}


def save_jobs(conn, jobs: Iterable[Job], passed_keys: set[str] | None = None,
              fx_to_usd: dict[str, float] | None = None) -> SaveResult:
    """Saves every job and its skills in one transaction. Running it twice adds no duplicates.

    passed_keys: keys of the jobs that passed the config.yaml filters (pipeline.matches).
    """
    return save_rows(conn, job_rows(jobs, passed_keys or set(), fx_to_usd))


def save_rows(conn, rows: Iterable[dict]) -> SaveResult:
    """Saves rows (job_row() values plus matched_skills / missing_skills) in one transaction."""
    result = SaveResult()
    skill_ids: dict[str, int] = {}
    with conn.transaction(), conn.cursor() as cur:
        for row in rows:
            cur.execute(UPSERT_JOB, row)
            job_id, inserted = cur.fetchone()
            if inserted:
                result.new += 1
            else:
                result.updated += 1

            # The skills of a job can change (e.g. a skill was added to the profile): replace them.
            cur.execute("DELETE FROM job_skills WHERE job_id = %s", (job_id,))
            matched = set(row["matched_skills"])
            names = dict.fromkeys(s for s in [*row["matched_skills"], *row["missing_skills"]] if s)  # unique, in order
            for name in names:
                if name not in skill_ids:
                    cur.execute(UPSERT_SKILL, (name,))
                    skill_ids[name] = cur.fetchone()[0]
                cur.execute(
                    "INSERT INTO job_skills (job_id, skill_id, has_it) VALUES (%s, %s, %s)",
                    (job_id, skill_ids[name], name in matched),
                )
    return result
