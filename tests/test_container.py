"""Regression tests for the container setup (Dockerfile, .dockerignore, docker-compose.yml).

They read the files, so they run without Docker. The image itself is built, started and scanned with
Trivy in the "container" CI job.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
DOCKERIGNORE = [line.strip() for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.startswith("#")]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
API = COMPOSE["services"]["api"]


def instructions(name: str) -> list[str]:
    """Arguments of every Dockerfile instruction with this name (line continuations joined)."""
    text = re.sub(r"\\\n\s*", " ", DOCKERFILE)
    return [m.group(1).strip() for m in re.finditer(rf"^{name}\s+(.+)$", text, re.MULTILINE)]


def test_runs_as_a_user_without_privileges():
    users = instructions("USER")
    assert users, "the image must not run as root"
    assert users[-1] not in {"root", "0"}


def test_server_header_is_hidden():
    assert "--no-server-header" in instructions("CMD")[-1]


def test_image_has_no_pip_or_dev_dependencies():
    install = next(i for i in instructions("RUN") if "pip install" in i)
    assert "requirements-api.txt" in install
    assert "pip uninstall -y pip" in install


def test_api_requirements_do_not_pull_job_radar():
    """The API does not import job-radar; adding it back would bring pandas, numpy and git (green code)."""
    lines = (ROOT / "requirements-api.txt").read_text(encoding="utf-8").lower().splitlines()
    reqs = " ".join(line for line in lines if not line.startswith("#"))
    assert "job-radar" not in reqs
    assert "uvicorn[standard]" not in reqs


def test_api_does_not_import_job_radar():
    """Only api.py and __init__.py are copied into the image, so neither may need job-radar."""
    for name in ("api.py", "__init__.py"):
        assert "job_radar" not in (ROOT / "jobradar_db" / name).read_text(encoding="utf-8")


def test_dockerignore_is_an_allowlist():
    """Everything is excluded first, so secrets, .venv, .git or data/ never reach the image."""
    assert DOCKERIGNORE[0] == "*"
    allowed = {line[1:] for line in DOCKERIGNORE if line.startswith("!")}
    assert allowed == {"requirements-api.txt", "jobradar_db/__init__.py", "jobradar_db/api.py"}
    assert set(re.findall(r"^COPY\s+(?!--)(.+)\s+\S+$", DOCKERFILE, re.MULTILINE)) <= {
        "requirements-api.txt", "jobradar_db/__init__.py jobradar_db/api.py"}


@pytest.mark.parametrize("service", sorted(COMPOSE["services"]))
def test_ports_are_bound_to_localhost_only(service):
    for port in COMPOSE["services"][service]["ports"]:
        assert port.startswith("127.0.0.1:"), f"{service} would be reachable from the network: {port}"


def test_api_reaches_the_database_by_service_name():
    assert "@db:5432/" in API["environment"]["DATABASE_URL"]


def test_api_waits_for_a_healthy_database():
    assert API["depends_on"]["db"]["condition"] == "service_healthy"


def test_api_container_is_locked_down():
    assert API["read_only"] is True
    assert API["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in API["security_opt"]


def test_image_has_a_healthcheck():
    assert "/health" in instructions("HEALTHCHECK")[-1]
