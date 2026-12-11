"""job-radar-cloud: stores job-radar results in PostgreSQL."""

import os

DEFAULT_DATABASE_URL = "postgresql://jobradar:jobradar@localhost:5433/jobradar"


def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
