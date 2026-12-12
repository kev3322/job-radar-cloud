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

Requirements: Docker Desktop (and Python 3.10+ to collect jobs or develop).

Database + API with one command, then open http://127.0.0.1:8010/docs:

```bash
docker compose up -d --build --wait  # PostgreSQL on 127.0.0.1:5433 + API on 127.0.0.1:8010, both healthy
docker compose down                  # stop both (add -v to also delete the saved jobs)
```

To collect jobs, run the queries and develop:

```bash
python -m venv .venv
.venv\Scripts\activate               # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements-dev.txt  # app + test and quality tools
python save_jobs.py                  # search jobs and save them (uses config.yaml + profile.yaml)
python run_query.py queries/01_top_skills.sql
pytest                               # tests run against the Docker database
ruff check .                         # linter
pytest --cov                         # coverage (fails below 95 %)
pip-audit                            # known vulnerabilities in dependencies
```

To run the API outside Docker while editing it (stop the `api` container first: `docker compose stop api`):

```bash
uvicorn jobradar_db.api:app --port 8010 --no-server-header --reload
```

The API image only installs `requirements-api.txt` (FastAPI, uvicorn, psycopg): the API reads PostgreSQL and
never imports job-radar, which is needed only by `save_jobs.py`.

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

Assessed against the **OWASP API Security Top 10 (2023)** with manual testing, sqlmap (`--level=5 --risk=3`, no injection found), fuzzing (Schemathesis:
1,011 generated cases, 0 issues after fixes) and code review. Five findings were fixed, each with a
regression test in CI. Full report, including which web attack classes apply and why: [docs/SECURITY.md](docs/SECURITY.md).

Highlights: parameterized SQL only, validated and bounded inputs (`422`), read-only API (`405` on writes),
hardening headers, no CORS, and links from third-party job boards limited to `http(s)` in code and with a
database constraint.

Container: runs as a non-root user, read-only filesystem, all Linux capabilities dropped,
`no-new-privileges`, ports bound to `127.0.0.1` only, no `pip` or build tools in the image. Scanned with
**Trivy** in CI: the build fails on any HIGH or CRITICAL vulnerability that has a published fix.

## Tests and quality

`pytest` creates a throwaway schema per test, so tests never touch the saved data. They check that saving
twice does not duplicate, skills are shared and replaced correctly, salaries are converted to USD, every
query runs, every API endpoint and filter works, and the security fixes hold (`tests/test_security.py`).
CI runs on every push (GitHub Actions, with a PostgreSQL service): `ruff` lint, tests with **100 % coverage**
(the build fails below 95 %) and `pip-audit`. A second job builds the image, starts database + API with
`docker compose up --wait`, calls the API through the published port and scans the image with Trivy.
`tests/test_container.py` keeps the container hardening from being removed by accident.

## Performance (green code)

Measured on 1,541 real jobs, 400 requests with 10 in parallel (`scripts/load_test.py`):

| Change | Before | After |
|---|---|---|
| `127.0.0.1` instead of `localhost` (Windows tried IPv6 first) | ~2 s per DB connection | 0.02 s per request; test suite 126 s → 2 s |
| Connection pool instead of one connection per request | ~393 req/s, median 21 ms | ~750 req/s, median 10 ms |
| `/jobs`: pick the page first, then its skills (`EXPLAIN ANALYZE`) | 6.0 ms | 0.84 ms |
| CI: pip cache, a newer push cancels the run in progress, 10 min timeout | every run to the end | outdated runs stop |
| API image: only the API's dependencies (no job-radar, pandas, numpy, git), no `pip`, no uvicorn dev extras | 620 MB (143 MB compressed) | 284 MB (69.5 MB compressed) |

The API in the container serves the same load as the API run directly on Windows (both ~500 req/s, median
~17 ms, measured back to back with 1,000 requests) and uses ~48 MiB of memory. The image includes ~40 MB of
Debian security updates the base image did not have yet; that cost is kept on purpose.


## Next steps

Cloud deploy (CD) → split into services with a message queue.
