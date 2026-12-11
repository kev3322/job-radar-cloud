# job-radar-cloud

Stores the jobs found by [job-radar](https://github.com/kev3322/job-radar) in **PostgreSQL** and answers
questions about the job market with **SQL**: which skills are asked for most, which ones the profile is missing,
salaries by work mode, and which skills are growing week over week.

It also serves them through a read-only **REST API** built with **FastAPI**, documented with OpenAPI.

```
job-radar (sources, scoring, filters)  ──►  save_jobs.py  ──►  PostgreSQL  ──►  queries/*.sql
                                                                   └──────►  FastAPI  ──►  /jobs, /skills
```

## Run it

Requirements: Python 3.10+, Docker Desktop.

```bash
docker compose up -d                 # PostgreSQL on localhost:5433, tables created on first start
python -m venv .venv
.venv\Scripts\activate               # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
python save_jobs.py                  # search jobs and save them (uses config.yaml + profile.yaml)
python run_query.py queries/01_top_skills.sql
pytest                               # tests run against the Docker database
```

Start the API, then open http://127.0.0.1:8010/docs to try every endpoint from the browser:

```bash
uvicorn jobradar_db.api:app --port 8010 --no-server-header --reload
```

`config.yaml` and `profile.yaml` are job-radar's own files: use the examples here or point to other ones with
`--config` and `--profile`. Running `save_jobs.py` again never duplicates jobs: it updates them.

## Data model

| Table | What it holds |
|---|---|
| `jobs` | one row per posting (`job_key` = `source:id`, unique), salary in USD/month, score, `passed_filters`, first/last seen |
| `skills` | each skill name once |
| `job_skills` | which skills each job asks for and whether the profile has them (`has_it`) |

## Queries

| File | Question | SQL concepts |
|---|---|---|
| `01_top_skills.sql` | Most requested skills | JOIN, GROUP BY |
| `02_jobs_by_country.sql` | Jobs per country | arrays, `unnest`, LATERAL |
| `03_salary_by_modality.sql` | Salary by work mode | NULLs, `COALESCE`, `FILTER` |
| `04_skills_to_learn.sql` | Skills missing most often | CTE, `RANK()` window |
| `05_trending_skills.sql` | Skills growing week over week | `date_trunc`, `LAG()` window |

## API

| Endpoint | What it returns |
|---|---|
| `GET /health` | API and database are up |
| `GET /jobs` | Jobs, best score first. Filters: `min_score`, `modality`, `country`, `skill`, `passed_only`; pages with `limit` (max 100) and `offset` |
| `GET /jobs/{id}` | One job with its matched and missing skills (404 if it does not exist) |
| `GET /skills/top` | Most requested skills |
| `GET /skills/missing` | Skills the profile lacks most often in the jobs that pass the filters |

Example: `GET /jobs?skill=aws&country=chile&min_score=50`

## Security

Assessed against the **OWASP API Security Top 10 (2023)** with manual testing, fuzzing (Schemathesis:
1,011 generated cases, 0 issues after fixes) and code review. Five findings were fixed, each with a
regression test in CI. Full report: [docs/SECURITY.md](docs/SECURITY.md).

Highlights: parameterized SQL only, validated and bounded inputs (`422`), read-only API (`405` on writes),
hardening headers, no CORS, and links from third-party job boards limited to `http(s)` in code and with a
database constraint.

## Tests

`pytest` creates a throwaway schema per test, so tests never touch the saved data. They check that saving
twice does not duplicate, skills are shared and replaced correctly, salaries are converted to USD, every
query runs, every API endpoint and filter works, and the security fixes hold (`tests/test_security.py`).
CI runs them on every push with GitHub Actions and a PostgreSQL service.

## Next steps

Full Docker Compose → cloud deploy (CD) → split into services with a message queue.
