"""job-radar-cloud: stores job-radar results in PostgreSQL."""

import os

# 127.0.0.1, not "localhost": on Windows "localhost" tries IPv6 (::1) first, where Docker is not
# listening, and every connection waits ~2 s before falling back to IPv4.
DEFAULT_DATABASE_URL = "postgresql://jobradar:jobradar@127.0.0.1:5433/jobradar"


def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


# Kafka's door for programs on this computer (docker-compose.yml); containers use kafka:9092 instead
DEFAULT_KAFKA_SERVERS = "127.0.0.1:9094"


def kafka_servers() -> str:
    return os.environ.get("KAFKA_BOOTSTRAP_SERVERS", DEFAULT_KAFKA_SERVERS)
