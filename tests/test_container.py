"""Regression tests for the container setup (Dockerfiles, .dockerignore, docker-compose.yml).

They read the files, so they run without Docker. The images themselves are built, started, tested end to
end and scanned with Trivy in the "container" CI job.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
DOCKERIGNORE = [line.strip() for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.startswith("#")]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]
API = SERVICES["api"]

# The images built from this repository: service -> (Dockerfile, requirements file)
OWN = {"api": ("Dockerfile", "requirements-api.txt"),
       "saver": ("Dockerfile.saver", "requirements-saver.txt"),
       "collector": ("Dockerfile.collector", "requirements-collector.txt")}


def instructions(dockerfile: str, name: str) -> list[str]:
    """Arguments of every instruction with this name in a Dockerfile (line continuations joined)."""
    text = re.sub(r"\\\n\s*", " ", (ROOT / dockerfile).read_text(encoding="utf-8"))
    return [m.group(1).strip() for m in re.finditer(rf"^{name}\s+(.+)$", text, re.MULTILINE)]


def requirements(name: str) -> str:
    lines = (ROOT / name).read_text(encoding="utf-8").lower().splitlines()
    return " ".join(line for line in lines if not line.startswith("#"))


# ---------- Images ----------

@pytest.mark.parametrize("service", sorted(OWN))
def test_compose_builds_each_service_from_its_dockerfile(service):
    build = SERVICES[service]["build"]
    assert (build if isinstance(build, str) else build.get("dockerfile", "Dockerfile")) in (".", OWN[service][0])


@pytest.mark.parametrize("service", sorted(OWN))
def test_runs_as_a_user_without_privileges(service):
    users = instructions(OWN[service][0], "USER")
    assert users, "the image must not run as root"
    assert users[-1] not in {"root", "0"}


@pytest.mark.parametrize("service", sorted(OWN))
def test_image_installs_only_its_own_requirements_and_drops_pip(service):
    dockerfile, reqs = OWN[service]
    install = next(i for i in instructions(dockerfile, "RUN") if "pip install" in i)
    assert f"-r {reqs}" in install
    assert "pip uninstall -y pip" in install


@pytest.mark.parametrize("service", sorted(OWN))
def test_image_applies_debian_security_updates(service):
    assert any("apt-get upgrade" in i for i in instructions(OWN[service][0], "RUN"))


def test_collector_keeps_git_out_of_the_final_image():
    """git is only in the build stage; the final stage starts again from the clean base image."""
    text = (ROOT / "Dockerfile.collector").read_text(encoding="utf-8")
    final_stage = text.split("FROM python:3.13-slim\n")[-1]
    assert "git" not in final_stage.replace("job-radar", "")
    assert "COPY --from=build /opt/venv /opt/venv" in final_stage


def test_server_header_is_hidden():
    assert "--no-server-header" in instructions("Dockerfile", "CMD")[-1]


@pytest.mark.parametrize(("dockerfile", "check"), [("Dockerfile", "/health"),
                                                   ("Dockerfile.saver", "--check-heartbeat")])
def test_long_running_images_have_a_healthcheck(dockerfile, check):
    assert check in instructions(dockerfile, "HEALTHCHECK")[-1]


# ---------- Dependencies: each service carries only what it uses (green code + smaller attack surface) ----------

def test_api_requirements_do_not_pull_job_radar_or_kafka():
    reqs = requirements("requirements-api.txt")
    assert "job-radar" not in reqs and "confluent-kafka" not in reqs
    assert "uvicorn[standard]" not in reqs


def test_saver_requirements_do_not_pull_job_radar():
    assert "job-radar" not in requirements("requirements-saver.txt")


def test_collector_requirements_do_not_pull_the_database_driver():
    assert "psycopg" not in requirements("requirements-collector.txt")


@pytest.mark.parametrize("module", ["jobradar_db.api", "jobradar_db.saver"])
def test_service_imports_without_job_radar(module):
    """The API and saver images do not install job-radar, so importing them must not need it."""
    code = f"import sys; sys.modules['job_radar'] = None; import {module}"
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, timeout=60)  # noqa: S603


def test_dockerignore_is_an_allowlist():
    """Everything is excluded first, so secrets, .venv, .git or data/ never reach an image."""
    assert DOCKERIGNORE[0] == "*"
    allowed = {line[1:] for line in DOCKERIGNORE if line.startswith("!")}
    assert allowed == {"requirements-api.txt", "requirements-saver.txt", "requirements-collector.txt",
                       "jobradar_db/*.py", "jobradar_db/web.css"}


# ---------- docker-compose.yml ----------

@pytest.mark.parametrize("service", sorted(SERVICES))
def test_ports_are_bound_to_localhost_only(service):
    for port in SERVICES[service].get("ports", []):
        assert port.startswith("127.0.0.1:"), f"{service} would be reachable from the network: {port}"


@pytest.mark.parametrize("service", sorted(OWN))
def test_own_containers_are_locked_down(service):
    svc = SERVICES[service]
    assert svc["read_only"] is True
    assert svc["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in svc["security_opt"]


@pytest.mark.parametrize("service", ["api", "saver"])
def test_services_reach_the_database_by_service_name(service):
    assert "@db:5432/" in SERVICES[service]["environment"]["DATABASE_URL"]


@pytest.mark.parametrize("service", ["saver", "collector"])
def test_services_reach_kafka_by_service_name(service):
    assert SERVICES[service]["environment"]["KAFKA_BOOTSTRAP_SERVERS"] == "kafka:9092"


@pytest.mark.parametrize("service", ["db", "kafka", "api", "saver"])
def test_always_on_services_come_back_by_themselves(service):
    assert SERVICES[service]["restart"] == "unless-stopped"


def test_start_order():
    assert SERVICES["migrate"]["depends_on"]["db"]["condition"] == "service_healthy"
    assert API["depends_on"]["migrate"]["condition"] == "service_completed_successfully"  # tables up to date
    assert SERVICES["saver"]["depends_on"] == {"migrate": {"condition": "service_completed_successfully"},
                                               "kafka-init": {"condition": "service_completed_successfully"}}
    assert SERVICES["kafka-init"]["depends_on"]["kafka"]["condition"] == "service_healthy"


def test_a_failed_migration_stops_the_start():
    script = SERVICES["migrate"]["command"][0]
    assert "ON_ERROR_STOP=1" in script and "|| exit 1" in script
    deploy = (ROOT / "deploy" / "aws" / "deploy-api.sh").read_text(encoding="utf-8")
    assert deploy.index("docker build") < deploy.index("db/migrations/*.sql") < deploy.index("docker rm -f api")


def test_topics_are_created_on_purpose():
    assert SERVICES["kafka"]["environment"]["KAFKA_AUTO_CREATE_TOPICS_ENABLE"] == "false"
    script = SERVICES["kafka-init"]["command"][0]
    assert "jobs.raw jobs.dlq" in script and "--if-not-exists" in script


def test_on_demand_and_debug_services_stay_out_of_a_normal_start():
    """`docker compose up` (and CI) must not hit the job boards or download the Kafka web page."""
    assert SERVICES["collector"]["profiles"] == ["collect"]
    assert SERVICES["kafka-ui"]["profiles"] == ["tools"]


def test_collector_reads_its_config_read_only():
    assert all(v.endswith(":ro") for v in SERVICES["collector"]["volumes"])
