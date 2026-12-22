# job-radar-cloud

Stores the jobs found by [job-radar](https://github.com/kev3322/job-radar) in **PostgreSQL** and answers
questions about the job market with **SQL**: which skills are asked for most, which ones the profile is missing,
salaries by work mode, and which skills are growing week over week.

It is set up for **applicants in Peru, of any career**: public sector (CAS, 728, 276), internships, the Ministry of
Labour's job board, Indeed and remote jobs open to Peru. The API finds jobs by career, city and closing date.

It also serves them through a read-only **REST API** built with **FastAPI**, documented with OpenAPI.

Collecting and saving are two separate services connected by a **Kafka** message queue:

```
collector ──► Kafka topic jobs.raw ──► saver ──► PostgreSQL ──► API (/jobs, /skills)
(job-radar:                  │        (validates,              └──► queries/*.sql
 search, score)              │         saves in batches)
                             └── messages that break the contract ──► jobs.dlq
```

If the saver is down, jobs wait in Kafka and nothing is lost. If Kafka is down, the saver container turns
`unhealthy`, and Docker restarts any service that crashes. `save_jobs.py` still does both steps in one
process, without Kafka.

The API and its database are also deployed on **AWS** (EC2), built with **Terraform** and updated by
**GitHub Actions** on every push to `main` (see [Deploy to AWS](#deploy-to-aws)).

## Run it

Requirements: Docker Desktop (and Python 3.10+ to collect jobs or develop).

The whole system with one command, then open http://127.0.0.1:8010 (search page) or http://127.0.0.1:8010/docs
(interactive API documentation):

```bash
docker compose up -d --build --wait     # PostgreSQL, Kafka (+ its topics), saver and API, all healthy
docker compose run --rm collector       # search jobs and publish them; the saver stores them
docker compose --profile tools up -d    # optional: Kafka web page on http://127.0.0.1:8080
docker compose down                     # stop everything (add -v to also delete the saved data)
```

| Service | Image | What it does |
|---|---|---|
| `db` | `postgres:17` | Stores jobs and skills (`127.0.0.1:5433`) |
| `kafka` | `apache/kafka:4.4.0` | Message queue (`127.0.0.1:9094` from this computer, `kafka:9092` between containers) |
| `kafka-init` | `apache/kafka:4.4.0` | Creates the `jobs.raw` and `jobs.dlq` topics, then exits (automatic topic creation is off) |
| `migrate` | `postgres:17` | Adds pending changes to the tables, then exits |
| `saver` | `Dockerfile.saver` | Reads `jobs.raw` in batches of up to 500 and saves them; always on |
| `collector` | `Dockerfile.collector` | Searches with job-radar and publishes one message per job; runs on demand (`collect` profile) |
| `api` | `Dockerfile` | The read-only REST API (`127.0.0.1:8010`) |
| `kafka-ui` | `kafbat/kafka-ui` | Web page to see topics, messages and consumer groups (`tools` profile, debug only) |

To collect jobs, run the queries and develop:

```bash
python -m venv .venv
.venv\Scripts\activate               # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements-dev.txt  # app + test and quality tools
python save_jobs.py                  # search jobs and save them directly, without Kafka
python -m jobradar_db.collector -v   # or: search and publish to Kafka (127.0.0.1:9094)...
python -m jobradar_db.saver --once   # ...and save what is in Kafka, then stop
python run_query.py queries/01_top_skills.sql
pytest                               # tests run against the Docker database and Kafka
ruff check .                         # linter
pytest --cov                         # coverage (fails below 95 %)
pip-audit                            # known vulnerabilities in dependencies
```

To run the API outside Docker while editing it (stop the `api` container first: `docker compose stop api`):

```bash
uvicorn jobradar_db.api:app --port 8010 --no-server-header --reload
```

Each image installs only its own `requirements-*.txt`: the API and the saver never import job-radar (with
pandas, numpy and git to install it), and the collector never talks to the database.

`config.yaml` and `profile.yaml` are job-radar's own files: use the examples here or point to other ones with
`--config` and `--profile` (the collector container mounts them read-only). Saving a job again never
duplicates it: it updates it.

### Jobs in Peru

| Source | What it adds |
|---|---|
| [Empleos Perú](https://www.empleosperu.gob.pe) | Free job board of the Ministry of Labour, every career and department |
| [Convocatorias de Trabajo](https://www.convocatoriasdetrabajo.com) | Public sector: CAS, 728 and 276, with the degree asked for, the pay and the closing date |
| [practicas.pe](https://www.practicas.pe) | Internships in companies and the public sector |
| Indeed Peru, freehire | Companies |
| Get on Board, Himalayas, Jobicy, Remotive | Remote jobs open to Peru |

The example `config.yaml` and `profile.yaml` stand for many careers at once. To search for one person, leave only
their job titles, languages and skills in `profile.yaml`, and empty `search_terms` and the `queries` lists in
`config.yaml`. Computrabajo and Bumeran are not read: their terms forbid automated
reading.

A database created by an older version is updated by the `migrate` service on `docker compose up`
([db/migrations](db/migrations); every file is safe to run again).

## Message contract (topic `jobs.raw`)

One message per job. **Key:** `job_key` (`source:id`), so every version of a job lands in the same partition,
in order. **Value:** UTF-8 JSON, version `"v": 1`, with the job already converted to database values (USD
salary, safe URL, score 0-100) and its `matched_skills` / `missing_skills`, so the saver does not need
job-radar ([jobradar_db/messages.py](jobradar_db/messages.py)).

The saver reads as the consumer group `jobradar-saver` and commits its position only **after** a batch is
in PostgreSQL ("at least once"): if it stops halfway, the batch is read again, and the upsert makes that
harmless. A message that breaks the contract is copied to `jobs.dlq`, with the reason in its `error` header,
and never blocks the rest.

## Data model

| Table | What it holds |
|---|---|
| `jobs` | one row per posting (`job_key` = `source:id`, unique), degree asked for (`study`), closing date (`closes_on`), salary in USD/month, score, `passed_filters`, first/last seen |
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
| `GET /` | The [search page](#search-page) (HTML) |
| `GET /health` | API and database are up |
| `GET /jobs` | Jobs still open, best score first (with `q`, titles that contain it go before). Filters: `q` (career or job title, repeatable), `location` (city or department, repeatable), `open_only`, `min_score`, `modality`, `country`, `skill`, `passed_only`; pages with `limit` (max 100) and `offset` |
| `GET /jobs/{id}` | One job with its matched and missing skills (404 if it does not exist) |
| `GET /skills/top` | Most requested skills |
| `GET /skills/missing` | Skills the profile lacks most often in the jobs that pass the filters |

Examples:

- Accounting jobs in Arequipa: `GET /jobs?q=contador&q=contabilidad&location=arequipa`
- Nursing jobs near Huancayo: `GET /jobs?q=enfermer&location=huancayo&location=junin` (public-sector jobs name only
  the department)
- `GET /jobs?skill=aws&country=chile&min_score=50`

`q` looks in the title and in the degree asked for, because a public-sector title is often vague ("Especialista II").
Accents and case do not matter.

### Search page

`/` is the same search for people who do not read JSON: job or career, department of Peru and work mode, with the
degree asked for, the last day to apply and a link to the original posting. "Enfermera" also finds "enfermero" and
"enfermería", and "contador" also finds "contabilidad". Only jobs in Peru are shown.

The server writes the finished HTML ([`web.py`](jobradar_db/web.py)): no JavaScript, no framework, no new dependency.
A page of 20 jobs is about 16 KB plus 2 KB of styles, works on phones and follows the light or dark theme. For
Computrabajo and Bumeran, which forbid automated reading, it only shows a link to the same search.

## Security

Assessed against the **OWASP API Security Top 10 (2023)** with manual testing, sqlmap (`--level=5 --risk=3`, no injection found), fuzzing (Schemathesis:
1,011 generated cases, 0 issues after fixes) and code review. Five findings were fixed, each with a
regression test in CI. Full report, including which web attack classes apply and why: [docs/SECURITY.md](docs/SECURITY.md).

Highlights: parameterized SQL only, validated and bounded inputs (`422`), read-only API (`405` on writes),
hardening headers, no CORS, and links from third-party job boards limited to `http(s)` in code and with a
database constraint.

Containers (API, saver, collector): non-root user, read-only filesystem, all Linux capabilities dropped,
`no-new-privileges`, ports bound to `127.0.0.1` only, no `pip` or build tools in the images. Scanned with
**Trivy** in CI: the build fails on any HIGH or CRITICAL vulnerability that has a published fix.

Message queue: every Kafka message is treated as untrusted input; the saver validates each field and moves
poison messages to `jobs.dlq` (SQL injection, XSS and NUL payloads through Kafka are tested).

## Tests and quality

`pytest` creates a throwaway schema per test, so tests never touch the saved data. They check that saving
twice does not duplicate, skills are shared and replaced correctly, salaries are converted to USD, every
query runs, every API endpoint and filter works, and the security fixes hold (`tests/test_security.py`).
Kafka tests use throwaway topics; one runs the whole chain collector → Kafka → saver → PostgreSQL with a
poison message included.
CI runs on every push (GitHub Actions, with PostgreSQL and Kafka services): `ruff` lint, tests with
**100 % coverage** (the build fails below 95 %) and `pip-audit`. `REQUIRE_DB` and `REQUIRE_KAFKA` turn a
missing service into a failure, never a skipped test. A second job builds the three images, starts the
system with `docker compose up --wait`, sends a message to Kafka and waits for it to appear in the API,
then scans every image with Trivy. `tests/test_container.py` keeps the container hardening from being
removed by accident.

## Performance (green code)

Measured on 1,541 real jobs, 400 requests with 10 in parallel (`scripts/load_test.py`):

| Change | Before | After |
|---|---|---|
| `127.0.0.1` instead of `localhost` (Windows tried IPv6 first) | ~2 s per DB connection | 0.02 s per request; test suite 126 s → 2 s |
| Connection pool instead of one connection per request | ~393 req/s, median 21 ms | ~750 req/s, median 10 ms |
| `/jobs`: pick the page first, then its skills (`EXPLAIN ANALYZE`) | 6.0 ms | 0.84 ms |
| CI: pip cache, a newer push cancels the run in progress, 10 min timeout | every run to the end | outdated runs stop |
| API image: only the API's dependencies (no job-radar, pandas, numpy, git), no `pip`, no uvicorn dev extras | 620 MB (143 MB compressed) | 284 MB (69.5 MB compressed) |
| Saver image: only `psycopg` + `confluent-kafka`, no job-radar | 620 MB (an image with every dependency) | 258 MB |
| Saver: one transaction per batch of 500 instead of one per job (1,424 real jobs, median of 3) | 8.49 s (168 jobs/s) | 3.87 s (368 jobs/s) |
| Kafka: `zstd` compression of the JSON messages (2,849 messages, ~1.7 MB of JSON) | ~1.7 MB on disk | 247 KB on disk |
| Analysis of each job for 14 career fields: prepared word searches are reused (same scores and keywords) | 130 ms per job | 6 ms per job |
| Search of the whole of Peru, 2,386 jobs from 9 sources | did not finish in 115 s | 58 s |

The API in the container serves the same load as the API run directly on Windows (both ~500 req/s, median
~17 ms, measured back to back with 1,000 requests) and uses ~48 MiB of memory. The image includes ~40 MB of
Debian security updates the base image did not have yet; that cost is kept on purpose.

The collector image is 610 MB because job-radar needs pandas, numpy and PDF libraries; it runs for about
40 s per search and then exits. The saver, always on, waits with ~27 MiB of memory and ~0.1 % CPU.

On AWS (`t4g.micro`, us-east-2), measured on 2026-12-21:

| Measure | Result |
|---|---|
| `terraform apply` from nothing (7 resources) | 28 s |
| Instance created → API answers `/health` (first boot builds the image) | ~2 min |
| Response time from Peru (20 requests, median / p90) | `/health` 224 / 233 ms, `/jobs?limit=20` 231 / 242 ms (almost all network distance) |
| Memory used on the instance (PostgreSQL + API) | 312 MiB of 910 MiB |
| Disk used | 3.8 GiB of 8 GiB; each deploy prunes old image layers |
| Cost (credits) | ~USD 0.014 per hour running (instance + public IPv4 + disk), ~USD 0.02 per day stopped |
| Arm (`t4g.micro`) instead of x86 (`t3.micro`) | USD 0.0084 vs 0.0104 per hour: ~19 % less, same 2 vCPU / 1 GiB |


## Deploy to AWS

```
git push (main) ──► GitHub Actions: tests, containers, infra checks ──► deploy job
                                                                          │ OIDC token, no stored keys
                                                                          ▼
                     EC2 t4g.micro (Amazon Linux 2023, arm64) ◄── Session Manager: git fetch + rebuild API
                     ├─ api      :8010  ◄── only one allowed IP (security group)
                     └─ db       PostgreSQL 17, no published port, random password
```

Everything is in [`infra/aws`](infra/aws) (Terraform) and [`deploy/aws`](deploy/aws) (the instance scripts):

| Piece | What it does |
|---|---|
| `aws_instance.api` | One `t4g.micro` (arm64, about 20 % cheaper than the x86 `t3.micro`), encrypted 8 GiB disk, IMDSv2 only with a hop limit of 1 |
| `aws_security_group.api` | Inbound TCP 8010 from one `/32` address; outbound HTTPS only. No SSH |
| `aws_iam_role.instance` | Lets the instance register with Session Manager, nothing else |
| `aws_iam_role.deploy` + OIDC provider | Lets the `deploy` job of this repository's `main` branch run commands on that one instance |
| `deploy/aws/user-data.sh` | First boot: swap, Docker, Git, the repository, a random database password, PostgreSQL, then the API |
| `deploy/aws/deploy-api.sh` | Builds the API image, applies pending changes to the tables, restarts only the API container and waits for `/health` |

Requirements: AWS CLI 2.32+ (signed in with `aws login`: temporary credentials, no access keys) and
Terraform 1.10+.

```bash
cd infra/aws
terraform init
terraform apply -var 'allowed_cidr=203.0.113.10/32'     # the only address allowed to call the API
terraform output api_url
```

To turn on CD, save `terraform output deploy_role_arn` as the repository variable `AWS_DEPLOY_ROLE_ARN`
(Settings > Secrets and variables > Actions > Variables). The `deploy` job runs after `test`, `container` and
`infra` pass on `main`; it does nothing while the instance is stopped, and is skipped when the variable is empty.

To save money: stop the instance when it is not needed (the disk keeps the data; the public IP changes).
To remove everything: `terraform destroy -var 'allowed_cidr=203.0.113.10/32'`, then delete the repository
variable. A monthly AWS Budget with e-mail alerts is kept outside Terraform, so it survives the destroy.

The database starts empty. To copy local data, take a `pg_dump --data-only` of `jobs`, `skills` and
`job_skills`, upload it to a private S3 bucket, and load it on the instance through Session Manager with a
presigned URL valid for 15 minutes (the instance role needs no S3 permission); then delete the bucket.

## Next steps

HTTPS with a domain, authentication and rate limiting before opening the API beyond one address (see
[docs/SECURITY.md](docs/SECURITY.md)); a scheduler running the collector in the cloud; a managed queue with TLS
instead of local Kafka.
