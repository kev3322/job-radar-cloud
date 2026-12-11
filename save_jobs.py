"""Searches jobs with job-radar and saves them in PostgreSQL.

    python save_jobs.py --config config.yaml --profile profile.yaml
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import psycopg
from job_radar import fx, pipeline
from job_radar.cli import load_yaml
from job_radar.scoring import Profile

from jobradar_db import database_url
from jobradar_db.store import save_jobs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Search jobs with job-radar and save them in PostgreSQL.")
    ap.add_argument("--config", default="config.yaml", help="job-radar config.yaml (filters, sources)")
    ap.add_argument("--profile", default="profile.yaml", help="job-radar profile.yaml (your skills)")
    ap.add_argument("--database-url", default=database_url(), help="default: $DATABASE_URL or the local Docker one")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    # Same preparation as job-radar's own CLI (job_radar/cli.py)
    cfg = load_yaml(args.config)
    profile = Profile.from_dict(load_yaml(args.profile), base_dir=Path(args.profile).parent)
    cfg["search_terms"] = cfg.get("search_terms") or profile.target_roles
    cfg["_fields"] = profile.fields
    cfg["fx_to_usd"] = fx.resolve(cfg)

    print("Searching jobs (this can take a minute)...", file=sys.stderr)
    jobs = pipeline.dedupe(pipeline.collect(cfg))
    pipeline.analyze(jobs, profile)
    passed, _ = pipeline.matches(jobs, cfg, profile)

    with psycopg.connect(args.database_url) as conn:
        res = save_jobs(conn, jobs, {j.key for j in passed}, cfg["fx_to_usd"])
    print(f"Found {len(jobs)} jobs ({len(passed)} pass your filters): "
          f"{res.new} new, {res.updated} already in the database.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
