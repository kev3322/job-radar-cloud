"""The message contract of the jobs.raw topic: what the collector writes and the saver reads.

One message per job. Key = job_key ("source:id"), so every version of the same job lands in the same
partition and is read in order. Value = UTF-8 JSON with the job already converted to database values
(USD salaries, safe URL, score 0-100) plus its skills, so a reader does not need job-radar at all.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import TYPE_CHECKING

from jobradar_db.store import job_row

if TYPE_CHECKING:  # type hints only: the saver reads messages without job-radar installed
    from job_radar.models import Job

TOPIC = "jobs.raw"
SCHEMA_VERSION = 1  # bump when a field changes meaning, so old and new readers can tell them apart


def to_message(job: Job, passed: bool, fx_to_usd: dict[str, float] | None) -> tuple[bytes, bytes]:
    """(key, value) ready to send to Kafka."""
    row = job_row(job, passed, fx_to_usd)
    posted = row["posted_at"]
    value = {
        "v": SCHEMA_VERSION,
        **row,
        "posted_at": posted.isoformat() if isinstance(posted, datetime) else None,
        "closes_on": row["closes_on"].isoformat() if row["closes_on"] else None,
        "matched_skills": list(dict.fromkeys(s for s in job.matched_skills if s)),
        "missing_skills": list(dict.fromkeys(s for s in job.missing_skills if s)),
    }
    return row["job_key"].encode(), json.dumps(value, ensure_ascii=False).encode()


def from_message(value: bytes) -> dict:
    """The job dict back from a message value (posted_at and closes_on as dates again)."""
    data = json.loads(value)
    if data.get("v") != SCHEMA_VERSION:
        raise ValueError(f"unsupported message version: {data.get('v')!r}")
    if data["posted_at"]:
        data["posted_at"] = datetime.fromisoformat(data["posted_at"])
    # Added later without a new version: messages already waiting in the topic do not have them
    data["study"] = data.get("study") or ""
    data["closes_on"] = date.fromisoformat(data["closes_on"]) if data.get("closes_on") else None
    return data
