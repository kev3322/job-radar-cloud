from __future__ import annotations

import pytest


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
