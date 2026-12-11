"""Builders for test data."""

from __future__ import annotations

from job_radar.models import Job


def make_job(id_: str = "1", **kw) -> Job:
    """A job-radar Job with sensible defaults; override any field with keyword arguments."""
    base = dict(source="getonbrd", id=id_, title="Backend Developer", company="Acme",
                url=f"https://example.com/{id_}", countries=["Peru"], modality="remote",
                score=70, matched_skills=["Python", "SQL"], missing_skills=["AWS"])
    base.update(kw)
    return Job(**base)


API_JOBS = [
    make_job("1", title="Python Backend", score=90, countries=["Peru"], modality="remote",
             matched_skills=["Python"], missing_skills=["AWS"]),
    make_job("2", title="Java Dev", score=50, countries=["Chile"], modality="hybrid",
             matched_skills=["Java"], missing_skills=["AWS", "Kafka"]),
    make_job("3", title="QA Tester", score=20, countries=["Peru", "Chile"], modality="onsite",
             matched_skills=["Postman"], missing_skills=[]),
]
API_PASSED = {"getonbrd:1", "getonbrd:2"}
