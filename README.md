# job-radar-cloud

Stores the jobs found by [job-radar](https://github.com/kev3322/job-radar) in **PostgreSQL** and answers
questions about the job market with **SQL**: which skills are asked for most, which ones I am missing,
salaries by work mode, and which skills are growing week over week.

Step 1 of evolving job-radar from a local tool into a cloud service.

```
job-radar (sources, scoring, filters)  ──►  save_jobs.py  ──►  PostgreSQL  ──►  queries/*.sql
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

`config.yaml` and `profile.yaml` are job-radar's own files: use the examples here or point to yours with
`--config` and `--profile`. Running `save_jobs.py` again never duplicates jobs: it updates them.

## Data model

| Table | What it holds |
|---|---|
| `jobs` | one row per posting (`job_key` = `source:id`, unique), salary in USD/month, score, `passed_filters`, first/last seen |
| `skills` | each skill name once |
| `job_skills` | which skills each job asks for and whether my profile has them (`has_it`) |

## Queries

| File | Question | SQL concepts |
|---|---|---|
| `01_top_skills.sql` | Most requested skills | JOIN, GROUP BY |
| `02_jobs_by_country.sql` | Jobs per country | arrays, `unnest`, LATERAL |
| `03_salary_by_modality.sql` | Salary by work mode | NULLs, `COALESCE`, `FILTER` |
| `04_skills_to_learn.sql` | Skills I miss most | CTE, `RANK()` window |
| `05_trending_skills.sql` | Skills growing week over week | `date_trunc`, `LAG()` window |

## Tests

`pytest` creates a throwaway schema per test, so tests never touch your saved data. They check that saving
twice does not duplicate, skills are shared and replaced correctly, salaries are converted to USD, and every
query runs.

## Next steps

API with FastAPI → full Docker Compose → CI/CD with GitHub Actions → cloud deploy → split into services
with a message queue.
