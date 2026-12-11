"""job-radar-cloud: stores job-radar results in PostgreSQL."""

import os

# 127.0.0.1, not "localhost": on Windows "localhost" tries IPv6 (::1) first, where Docker is not
# listening, and every connection waits ~2 s before falling back to IPv4.
DEFAULT_DATABASE_URL = "postgresql://jobradar:jobradar@127.0.0.1:5433/jobradar"


def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
