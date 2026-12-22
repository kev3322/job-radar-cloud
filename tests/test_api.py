from __future__ import annotations

from datetime import timedelta

import pytest

from factories import make_job
from jobradar_db.store import save_jobs


def titles(resp) -> list[str]:
    assert resp.status_code == 200, resp.text
    return [j["title"] for j in resp.json()]


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_jobs_best_score_first_with_skills(client):
    jobs = client.get("/jobs").json()
    assert [j["title"] for j in jobs] == ["Python Backend", "Java Dev", "QA Tester"]
    assert jobs[0]["matched_skills"] == ["Python"]
    assert jobs[0]["missing_skills"] == ["AWS"]
    assert jobs[2]["missing_skills"] == []


@pytest.mark.parametrize("query, expected", [
    ("min_score=50", ["Python Backend", "Java Dev"]),
    ("modality=hybrid", ["Java Dev"]),
    ("country=peru", ["Python Backend", "QA Tester"]),       # not case-sensitive
    ("skill=kafka", ["Java Dev"]),
    ("passed_only=true", ["Python Backend", "Java Dev"]),
    ("country=Chile&min_score=30", ["Java Dev"]),             # filters combine
    ("limit=1&offset=1", ["Java Dev"]),                        # pages
])
def test_job_filters(client, query, expected):
    assert titles(client.get(f"/jobs?{query}")) == expected


def test_one_job_and_not_found(client):
    first = client.get("/jobs").json()[0]
    assert client.get(f"/jobs/{first['id']}").json()["title"] == "Python Backend"
    assert client.get("/jobs/999999").status_code == 404


@pytest.mark.parametrize("query", ["limit=1000", "min_score=101", "modality=moon", "offset=-1"])
def test_invalid_parameters_are_rejected(client, query):
    assert client.get(f"/jobs?{query}").status_code == 422


def test_sql_injection_is_treated_as_text(client, conn):
    resp = client.get("/jobs", params={"country": "Peru'; DROP TABLE jobs; --"})
    assert resp.status_code == 200 and resp.json() == []
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 3  # table still there


def test_top_and_missing_skills(client):
    top = client.get("/skills/top").json()
    assert top[0] == {"skill": "AWS", "jobs": 2}
    missing = client.get("/skills/missing").json()
    assert missing == [{"skill": "AWS", "jobs": 2}, {"skill": "Kafka", "jobs": 1}]


# ---------- Any applicant finds their career, place and deadline ----------

@pytest.fixture
def peru_client(client, conn):
    today = conn.execute("SELECT (now() AT TIME ZONE 'America/Lima')::date").fetchone()[0]
    save_jobs(conn, [
        make_job("p1", title="CAS 01: ESPECIALISTA II", study="Titulado en Contabilidad", location="Junín, Peru",
                 closes_on=today, score=45),
        make_job("p2", title="Enfermera UCI 100% presencial", study="Licenciada en Enfermería",
                 location="Lima, Peru", score=44),
        make_job("p3", title="Contador", location="Lima, Peru", closes_on=today - timedelta(days=1), score=43),
    ])
    return client


@pytest.mark.parametrize("query, expected", [
    ("q=contabilidad", ["CAS 01: ESPECIALISTA II"]),                      # found by the degree, not the title
    ("q=ENFERMERIA", ["Enfermera UCI 100% presencial"]),                  # accents and case do not matter
    ("q=contabilidad&q=enfermera", ["Enfermera UCI 100% presencial", "CAS 01: ESPECIALISTA II"]),  # any; title first
    ("location=Huancayo&location=junin", ["CAS 01: ESPECIALISTA II"]),
    ("q=enfermera&location=junin", []),
    ("q=contador", []),                                                   # closed yesterday
    ("q=contador&open_only=false", ["Contador"]),
    ("q=100%25", ["Enfermera UCI 100% presencial"]),                      # % is a plain character, not a wildcard
    ("q=%25%25", []), ("q=__", []),
])
def test_search_by_career_place_and_deadline(peru_client, query, expected):
    assert titles(peru_client.get(f"/jobs?{query}")) == expected


def test_job_shows_degree_place_and_deadline(peru_client):
    job = peru_client.get("/jobs?q=contabilidad").json()[0]
    assert (job["study"], job["location"]) == ("Titulado en Contabilidad", "Junín, Peru")
    assert len(job["closes_on"]) == len("2026-12-31")


@pytest.mark.parametrize("field", ["q", "location"])
def test_bad_search_words_are_rejected(client, field):
    for value in ("a", "x" * 81, "bad\x00word"):
        assert client.get("/jobs", params={field: value}).status_code == 422
    assert client.get("/jobs", params={field: ["word"] * 6}).status_code == 422
    assert client.get("/jobs", params={field: "x' OR '1'='1"}).json() == []
