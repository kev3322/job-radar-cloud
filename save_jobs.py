"""Searches jobs with job-radar and saves them in PostgreSQL.

    python save_jobs.py --config config.yaml --profile profile.yaml
"""

from __future__ import annotations

import argparse
import logging
import sys

import psycopg

from jobradar_db import database_url
from jobradar_db.search import find_jobs
from jobradar_db.store import save_jobs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Search jobs with job-radar and save them in PostgreSQL.")
    ap.add_argument("--config", default="config.yaml", help="job-radar config.yaml (filters, sources)")
    ap.add_argument("--profile", default="profile.yaml", help="job-radar profile.yaml (skills)")
    ap.add_argument("--database-url", default=database_url(), help="default: $DATABASE_URL or the local Docker one")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    print("Searching jobs (this can take a minute)...", file=sys.stderr)
    found = find_jobs(args.config, args.profile)

    with psycopg.connect(args.database_url) as conn:
        res = save_jobs(conn, found.jobs, found.passed_keys, found.fx_to_usd)
    print(f"Found {len(found.jobs)} jobs ({len(found.passed_keys)} pass the filters): "
          f"{res.new} new, {res.updated} already in the database.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
