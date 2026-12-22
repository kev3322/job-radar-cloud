# Image for the read-only API. Build: docker build -t job-radar-cloud-api .
#
# Green code: the API only needs requirements-api.txt (FastAPI, uvicorn, psycopg), not job-radar and its
# pandas/numpy/PDF libraries, which only save_jobs.py uses. That keeps the image small and leaves fewer
# packages that could carry vulnerabilities.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Security patches Debian already published but the base image does not have yet (found by Trivy)
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# Copied alone first, so Docker reuses this slow layer while the dependencies do not change.
# pip is removed afterwards: the running API never installs anything, and pip carries its own copies
# of urllib3, msgpack and setuptools, which had known vulnerabilities (found by Trivy).
COPY requirements-api.txt .
RUN pip install -r requirements-api.txt \
    && pip uninstall -y pip

COPY jobradar_db/__init__.py jobradar_db/api.py jobradar_db/web.py jobradar_db/web.css jobradar_db/

# Not root: if the API were ever compromised, the attacker gets an account with no privileges
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER app

EXPOSE 8010

# Asks the API itself (and through it, the database). The slim image has no curl, so Python does it.
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/health', timeout=2)"]

# --no-server-header: do not tell clients which server answers (OWASP API8)
CMD ["uvicorn", "jobradar_db.api:app", "--host", "0.0.0.0", "--port", "8010", "--no-server-header"]
