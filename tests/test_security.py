"""Security tests mapped to the OWASP API Security Top 10 (2023). See docs/SECURITY.md."""

from __future__ import annotations

from importlib.util import find_spec
from pathlib import Path

import pytest
from job_radar.models import Job

from factories import make_job
from jobradar_db.store import safe_url, save_jobs

PUBLIC_JOB_FIELDS = {
    "id", "title", "company", "url", "location", "modality", "countries", "study", "closes_on", "score",
    "passed_filters", "salary_usd_month_min", "salary_usd_month_max", "first_seen_at", "matched_skills",
    "missing_skills",
}


# --- API3: Broken Object Property Level Authorization (excessive data exposure) ---

def test_jobs_expose_only_the_documented_fields(client):
    for job in client.get("/jobs").json():
        assert set(job) == PUBLIC_JOB_FIELDS  # no internal columns (job_key, last_seen_at...) leak


# --- API4: Unrestricted Resource Consumption ---

@pytest.mark.parametrize("path", [
    "/jobs?limit=101",
    "/jobs?offset=10001",
    "/jobs?offset=99999999999999999999",          # was a 500 before the fix
    "/jobs?country=" + "a" * 81,
    "/skills/top?limit=101",
    "/skills/missing?limit=0",
    "/jobs/0",
    "/jobs/99999999999999999999",                  # beyond PostgreSQL BIGINT
])
def test_oversized_requests_are_rejected(client, path):
    assert client.get(path).status_code == 422


# --- API5: Broken Function Level Authorization ---

@pytest.mark.parametrize("method, path", [
    ("POST", "/jobs"), ("PUT", "/jobs/1"), ("PATCH", "/jobs/1"), ("DELETE", "/jobs/1"),
    ("POST", "/skills/top"), ("DELETE", "/skills/missing"),
])
def test_api_is_read_only(client, method, path):
    assert client.request(method, path).status_code == 405


@pytest.mark.parametrize("path", ["/admin", "/debug", "/jobs/1/delete", "/.env", "/../etc/passwd"])
def test_no_hidden_endpoints(client, path):
    assert client.get(path).status_code == 404


# --- API8: Security Misconfiguration ---

@pytest.mark.parametrize("value", ["%00", "a%00b", "%0d%0aSet-Cookie:x=1", "%1b[31m"])
def test_control_characters_are_rejected_not_a_500(client, value):
    for param in ("country", "skill"):
        assert client.get(f"/jobs?{param}={value}").status_code == 422  # NUL was a 500 before the fix


def test_security_headers(client):
    h = client.get("/jobs").headers
    assert h["X-Content-Type-Options"] == "nosniff"
    assert h["Cache-Control"] == "no-store"
    assert h["Referrer-Policy"] == "no-referrer"
    assert "default-src 'none'" in h["Content-Security-Policy"]


def test_docs_still_work_with_headers(client):
    resp = client.get("/docs")
    assert resp.status_code == 200 and "Content-Security-Policy" not in resp.headers


def test_no_cors_for_other_origins(client):
    resp = client.get("/jobs", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in resp.headers


def test_errors_do_not_leak_internals(client):
    body = client.get("/jobs/999999").text
    assert body == '{"detail":"Job not found"}'


# --- Injection (API8 / classic OWASP A03) ---

@pytest.mark.parametrize("payload", [
    "' OR '1'='1",
    "Peru'; DROP TABLE jobs; --",
    "x' UNION SELECT NULL,NULL--",
    "%' OR 1=1 --",
    "\\'; SELECT pg_sleep(5); --",
])
def test_sql_injection_payloads_are_plain_text(client, conn, payload):
    for param in ("country", "skill"):
        resp = client.get("/jobs", params={param: payload})
        assert resp.status_code == 200 and resp.json() == []
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 3


# --- API10: Unsafe Consumption of APIs (data from job boards) ---

@pytest.mark.parametrize("url, expected", [
    ("https://example.com/job/1", "https://example.com/job/1"),
    ("http://example.com/job/1", "http://example.com/job/1"),
    ("javascript:alert(document.cookie)", ""),
    ("JaVaScRiPt:alert(1)", ""),
    ("  javascript:alert(1)", ""),
    ("data:text/html,<script>alert(1)</script>", ""),
    ("//evil.example", ""),
    ("", ""),
    (None, ""),
])
def test_only_http_links_are_kept(url, expected):
    assert safe_url(url) == expected


def test_malicious_link_from_a_job_board_is_not_stored(conn):
    save_jobs(conn, [make_job("x", url="javascript:alert(1)")])
    assert conn.execute("SELECT url FROM jobs").fetchone()[0] == ""


def test_database_rejects_non_http_links_too(conn):
    import psycopg
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO jobs (job_key, source, title, url) VALUES ('a:1', 'a', 't', 'javascript:x')")


def test_html_in_titles_is_returned_as_data_not_markup(client, conn):
    save_jobs(conn, [Job(source="s", id="9", title="<img src=x onerror=alert(1)>", company="c",
                         url="https://e.com", score=99)])
    resp = client.get("/jobs?min_score=99")
    assert resp.headers["content-type"] == "application/json"  # a browser will not render it as HTML
    assert resp.json()[0]["title"] == "<img src=x onerror=alert(1)>"


# --- Known vulnerability without a fix: CVE-2026-137940 (pillow, ImageMath) ---

def test_the_vulnerable_pillow_function_is_not_used():
    """pip-audit ignores this CVE in CI only because nothing that handles job data calls ImageMath."""
    folders = [Path(find_spec(name).origin).parent for name in ("jobradar_db", "job_radar", "fpdf", "pypdf", "jobspy")]
    files = [f for folder in folders for f in folder.rglob("*.py")]
    assert len(files) > 100
    assert [str(f) for f in files if "ImageMath" in f.read_text(encoding="utf-8", errors="ignore")] == []
