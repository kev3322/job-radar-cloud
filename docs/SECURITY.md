# Security assessment: job-radar-cloud API

Security assessment of this project's API against the **OWASP API Security Top 10 (2023)**.

- **Target:** `jobradar_db/api.py` v0.2.0 (FastAPI + PostgreSQL), run locally on `127.0.0.1:8010`; since
  2026-12-21 also deployed on AWS (see "Cloud deployment")
- **Date:** 2026-12-11
- **Method:** manual testing with hostile inputs (curl), sqlmap (`--level=5 --risk=3`), schema-based fuzzing with
  [Schemathesis](https://schemathesis.io) from the OpenAPI spec, and code review. Every finding has a
  regression test in [`tests/test_security.py`](../tests/test_security.py) that runs in CI on every push.

## Summary

| # | OWASP API risk | Result |
|---|---|---|
| API1 | Broken Object Level Authorization (BOLA / IDOR) | **Not applicable yet**: no users or private objects (see below) |
| API2 | Broken Authentication | **Risk accepted locally**: no auth, bound to localhost. Required before any deploy (R1) |
| API3 | Broken Object Property Level Authorization | Pass: responses limited to a declared model; no write endpoints (no mass assignment) |
| API4 | Unrestricted Resource Consumption | **Findings F1 and F5, fixed**. Rate limiting pending (R2) |
| API5 | Broken Function Level Authorization | Pass: only `GET`; other methods return `405`, no hidden admin routes |
| API6 | Unrestricted Access to Sensitive Business Flows | Not applicable: no business flows (purchase, signup...) |
| API7 | Server-Side Request Forgery | Not applicable: the API never fetches a URL given by the user |
| API8 | Security Misconfiguration | **Findings F2 and F3, fixed**. Server banner hidden in the container (R3); container hardening below |
| API9 | Improper Inventory Management | Pass: one version, every endpoint in the OpenAPI spec |
| API10 | Unsafe Consumption of APIs | **Finding F4, fixed**: links from job boards are now validated |

**Fuzzing (Schemathesis 4.35):** before the fixes, the coverage phase failed on 1 of 5 operations. After the
fixes: **1,011 generated test cases, 0 issues** (coverage, fuzzing and 129 stateful scenarios, all checks).

```bash
pip install schemathesis
uvicorn jobradar_db.api:app --port 8010 --no-server-header
schemathesis run http://127.0.0.1:8010/openapi.json --max-examples 100 --checks all
```

**Filters `q` and `location` (added on 2026-12-21):** sqlmap at `--level=5 --risk=3` found neither injectable. The
80-character limit rejected most payloads with `422`, so both were tested again on a temporary copy without the
limit, where the payloads reach PostgreSQL: not injectable either. Schemathesis 4.36 on the new version: **1,057
cases, 0 issues**. The words are bound parameters compared with `strpos`, so `%` and `_` are not wildcards; at most
5 words of 80 characters per filter (tested).

**Search page `/` (added on 2026-12-21):** the first endpoint that returns HTML, so XSS became possible and was
tested again. Everything from outside (the search and the texts of the jobs) is escaped in one place (`web.e`), links
are written only when they are `http(s)`, and the page has no scripts: its policy
(`default-src 'none'; style-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'`) makes a browser
refuse any script even if an escape were missing. Reflected and stored payloads, odd characters and 5,000-character
texts are regression tests in [`tests/test_web.py`](../tests/test_web.py). sqlmap at `--level=5 --risk=3` on `puesto`,
`lugar`, `modalidad` and `pagina`, and again on `q` and `location` of `/jobs`, whose SQL changed: none injectable, also on a
temporary copy without the 80-character limit.
Schemathesis: 1,293 cases, one report that is not a defect (`location=false` is accepted because in a URL every value
is text, and "false" is a valid word to search).

**Dependencies:** `pip-audit` runs in CI on every push. Known on 2026-12-21: CVE-2026-137940 in `pillow` 13.0.0
(moderate, no fixed version published yet). A crafted TIFF can crash a program that divides images with `ImageMath`.
Not reachable here: `pillow` comes with job-radar's PDF library, no code of this project opens images, and no installed
package outside `pillow` mentions `ImageMath`. The API and saver images do not contain `pillow`. CI ignores only this
number; `test_the_vulnerable_pillow_function_is_not_used` fails if the function starts being used. The exception must
be removed once a fixed version is published.
**Static analysis:** `ruff` with the bandit security rules (`S`) passes.

## Web attack classes

Each class was either tested or ruled out with a reason. A class marked "not applicable" means the API has
no feature it could attack today; it is re-checked whenever such a feature is added.

| Attack | Result | How / why |
|---|---|---|
| **SQL injection** | Not vulnerable | **sqlmap 1.10 at `--level=5 --risk=3`** on all 4 endpoints: every query parameter (`min_score`, `modality`, `country`, `skill`, `passed_only`, `limit`, `offset`), the `/jobs/{id}` path and the `User-Agent`, `Referer` and `Host` headers: none injectable. Also manual payloads in `tests/test_security.py` (`' OR '1'='1`, `UNION`, stacked queries, `pg_sleep`). Every value is a bound query parameter; the only formatted SQL text is fixed by the code, never by input |
| **NoSQL injection** | Not applicable | No NoSQL database; all data is in PostgreSQL |
| **XSS (stored / reflected)** | Not vulnerable | Search page: escaped output, no scripts and a policy that forbids them (see above). API responses are `application/json` with `nosniff` and `Content-Security-Policy: default-src 'none'`, so a browser never renders them as HTML. Input is not reflected in error messages. Stored XSS through third-party links was a real finding (F4), fixed |
| **CSRF** | Not applicable | Read-only API (`GET` only, writes return `405`), no cookies or sessions, CORS disabled. The search form only sends `GET` |
| **SSRF** | Not applicable | The API never fetches a URL (links to other boards are opened by the person's browser); `save_jobs.py` calls fixed job-board APIs, not URLs chosen by a user |
| **File upload** | Not applicable | No upload endpoint |
| **Path traversal / LFI** | Not vulnerable | The API reads no files from user input (the stylesheet is loaded once at start, from a fixed name); `/../etc/passwd`, `/.env` and similar paths return `404` (tested) |
| **Command injection** | Not applicable | No shell or subprocess calls |
| **Authentication / authorization (BOLA, BFLA, JWT)** | Not applicable yet | No users or private data (see below); write methods return `405` |
| **Mass assignment** | Not applicable | No endpoint accepts a request body |
| **Resource exhaustion** | Fixed | F1 and F5; bounded inputs and page size |

## Containers (Dockerfiles + docker-compose.yml)

Checked on the running containers on 2026-12-11 (API) and 2026-12-15 (saver and collector, same rules). Every row has a regression test in
[`tests/test_container.py`](../tests/test_container.py), and the CI `container` job builds, starts and scans
the image on every push.

| Check | Result | How |
|---|---|---|
| Known vulnerabilities (OWASP A06) | **Fixed: 0 HIGH/CRITICAL with a published fix** | Trivy 0.77. First scan: 5 HIGH in Python packages (`urllib3`, `msgpack`, `setuptools` vendored inside `pip`) and 9 Debian packages with fixes (`openssl`, `libc6`, `libzstd`). Fixed by removing `pip` after installing and applying Debian security updates. On 2026-12-15 all three images (`api`, `saver`, `collector`) have 0 fixable; 48 HIGH remain in Debian packages (`util-linux`, `ncurses`, `systemd` libraries...) with **no fix published yet**; CI uses `--ignore-unfixed` and fails as soon as a fix exists and the image lacks it |
| Secrets in the image | None | Trivy secret scanner; `.dockerignore` is an allowlist (only the three `requirements-*.txt` and `jobradar_db/*.py`), and each image copies only the modules it runs, so `.env`, `.git`, `.venv` and `data/` never reach the build |
| Runs as root | No | `USER app` (uid 10001) in all three images; `id` inside the containers and in CI |
| Writable filesystem | No | `read_only: true`; writing to `/app` fails, only `/tmp` (in memory) is writable |
| Linux capabilities / privilege escalation | None | `cap_drop: [ALL]` (`CapEff` = 0) and `no-new-privileges` (`NoNewPrivs` = 1) |
| Network exposure | Local only | Both ports published on `127.0.0.1`; inside Docker the API reaches the database by service name |
| Server banner (R3) | Hidden | No `server` header in responses |
| Attack surface | Reduced | Each image has only its own dependencies: the API and saver have no job-radar, pandas or numpy; the collector has no database driver; none has `git` (the collector uses it only in its build stage), `pip` or uvicorn dev extras. `config.yaml` and `profile.yaml` are mounted read-only, not baked in |

```bash
docker compose up -d --build --wait
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy:0.77.0 \
  image --scanners vuln,secret --severity HIGH,CRITICAL job-radar-cloud-api
```

## Message queue and services (Kafka, collector, saver)

The saver treats every Kafka message as **untrusted input**, like an API request: anyone able to write to
the topic could send anything. Each class was tested (`tests/test_saver.py`) or ruled out:

| Risk | Result | How / why |
|---|---|---|
| **Malformed / poison message** (blocks the consumer forever) | Not vulnerable | Every field is checked (type, range, list, no NUL); a message that breaks the contract is copied to the dead-letter topic `jobs.dlq` with the reason and its origin, and the batch goes on. If the database still rejects a row, the batch is retried row by row and only that row goes to `jobs.dlq` |
| **SQL injection through a message** | Not vulnerable | Same bound parameters as the rest of the project; payloads in `title`, `company` and skill names are stored as plain text (tested) |
| **Stored XSS through a message** | Not vulnerable | Scripts stay inert text in JSON responses (CSP + `nosniff`); `javascript:` and `data:` links are dropped again by the saver (defense in depth for F4, tested) |
| **NUL byte through a message** (F2 again) | Not vulnerable | Rejected to `jobs.dlq` before reaching PostgreSQL (tested) |
| **Lost messages** | Not vulnerable | Producer with `acks=all` and idempotence; the saver commits its position only after the batch is in PostgreSQL ("at least once"); a database outage stops the saver without committing, so the batch is read again. Saving twice is harmless (upsert, tested) |
| **Duplicated messages** | Not vulnerable | Idempotent producer; and an upsert by `job_key` makes a re-read batch change nothing (tested) |
| **Resource exhaustion** | Bounded | Batches of at most 500 messages; Kafka's default 1 MB message limit; Kafka heap capped at 512 MB |
| **Topic typos / unexpected topics** | Not possible | Automatic topic creation is off; `kafka-init` creates exactly `jobs.raw` and `jobs.dlq` |
| **SSRF from the collector** | Not applicable | It only calls the job boards job-radar knows (links found in the Peruvian listing pages are stored only if they belong to the same site, and are never opened), built from the local, read-only `config.yaml`; no URL comes from a message or a user |
| **Kafka without authentication** | Risk accepted locally (R6) | Plain-text Kafka, reachable only on `127.0.0.1:9094` and inside the Docker network |
| **Kafka web page without login** | Risk accepted locally (R7) | Off by default (`tools` profile), bound to `127.0.0.1:8080` |

`jobs.dlq` holds the original, unchanged bytes of each rejected message: whoever reads it must treat them as
data too.

## Cloud deployment (AWS: EC2, IAM, GitHub Actions)

The API and its database run on one EC2 instance (`t4g.micro`, Amazon Linux 2023) built by Terraform
([`infra/aws`](../infra/aws)) and its first-boot script ([`deploy/aws/user-data.sh`](../deploy/aws/user-data.sh)).
Checked on the running instance on 2026-12-21, from the allowed IP and from inside AWS. The Terraform code
and the scripts are checked in CI on every push (`infra` job).

| Attack class / risk | Result | How |
|---|---|---|
| **Exposed ports** | Only the API | Security group: inbound TCP 8010 from one `/32` address, nothing else. From the allowed IP, ports 22, 80, 443 and 5432 are closed and 8010 is open. Terraform refuses `0.0.0.0/0` for that rule (variable validation) |
| **Access from any other address** | Blocked | A request to the API from another address (the instance's own public IP, from inside AWS) times out |
| **SSH brute force / stolen keys** | Not applicable | No key pair, port 22 never opened, and the SSH server is turned off (`sshd` inactive). Administration goes through Session Manager, authenticated by IAM and logged by AWS |
| **Database reachable from outside** | No | PostgreSQL publishes no port (0 listeners on 5432 on the host); only the API container reaches it on a private Docker network |
| **Default or leaked database password** (R5) | Closed | A random 48-character password is generated on the instance at first boot, stored in `/root` with mode `600`; it is not in Git, Terraform state or user data |
| **SSRF to the instance metadata service** (OWASP API7, cloud) | Not vulnerable | IMDSv2 only: a request without a token gets `401`. Hop limit `1`: from inside the API container, even the token request times out, so a future SSRF in the API could not steal the instance's credentials |
| **Over-privileged instance** | No | Its role has one AWS-managed policy, `AmazonSSMManagedInstanceCore`; the "default AWS service access" option was left off |
| **Unencrypted disk** | No | Root volume encrypted (gp3, AWS-managed key), deleted with the instance |
| **Unrestricted outbound traffic** (Trivy AWS-0104) | Restricted to HTTPS | Outbound only TCP 443 (packages, GitHub, Docker Hub, Session Manager); plain HTTP from the instance is blocked (tested). The destination stays `0.0.0.0/0` because those services have no fixed address list; Trivy's rule is ignored for that one resource, with the reason in `main.tf` |
| **Stored cloud credentials** | None | Locally, `aws login` gives temporary credentials (rotated every 15 minutes, 12-hour session). In GitHub, the deploy job gets credentials through OIDC for one run: no AWS keys exist in GitHub or on the PC |
| **Deploy role abuse** | Bounded | `jobradar-github-deploy` can be assumed only by workflows of this repository running for `refs/heads/main` (not forks, pull requests or other branches). The repository is matched by GitHub's immutable owner and repository ids, so a deleted and re-created repository with the same name gets no access, and may only send the `AWS-RunShellScript` document to this one instance and read the result |
| **Misconfigured infrastructure code** | 0 findings | Trivy 0.77 `config` scan of `infra/` at all severities, `terraform validate` and `terraform fmt`; ShellCheck on the instance scripts. All in CI |
| **Forgotten resources / surprise costs** | Controlled | Every resource is tagged `Project=job-radar-cloud` and removed by `terraform destroy`; a monthly AWS Budget (USD 15, three e-mail alerts) lives outside Terraform on purpose, so it keeps watching after a destroy |

The API code did not change in this step: the web attack classes above and their regression tests still apply.

## Findings

### F1 · Huge `offset` crashes the request (500) · Low · API4 · Fixed
`GET /jobs?offset=99999999999999999999` returned `500 Internal Server Error`: the value is larger than
PostgreSQL's BIGINT. Any unhandled error is a reliability and denial-of-service risk.
**Fix:** `offset` capped at 10,000 and `job_id` to `1..2^63-1`; out-of-range values get `422`.
**Test:** `test_oversized_requests_are_rejected`.

### F2 · NUL byte in a filter crashes the request (500) · Low · API8 · Fixed
`GET /jobs?country=%00` (also `skill`) returned `500`: PostgreSQL rejects NUL characters in text.
**Fix:** `country` and `skill` reject NUL and control characters (regex pattern) with `422`.
**Test:** `test_control_characters_are_rejected_not_a_500`.

### F3 · Missing security headers · Info · API8 · Fixed
Responses had no hardening headers. **Fix:** a middleware adds `X-Content-Type-Options: nosniff`,
`Cache-Control: no-store`, `Referrer-Policy: no-referrer` and, outside `/docs` and the search page (own policy),
`Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`. CORS stays disabled.
**Test:** `test_security_headers`, `test_no_cors_for_other_origins`.

### F4 · Links from job boards stored without validation · Medium · API10 · Fixed
`save_jobs.py` trusted the `url` sent by third-party job boards. A `javascript:` or `data:` link would be
stored and served, and any page that renders it as a link would run it (stored XSS). All 1,541 links
stored so far were `https`, so this was not exploited.
**Fix (defense in depth):** `store.safe_url()` keeps only `http(s)` links, and a database `CHECK`
constraint rejects anything else (migration `db/migrations/001_url_http_only.sql`).
**Test:** `test_only_http_links_are_kept`, `test_malicious_link_from_a_job_board_is_not_stored`,
`test_database_rejects_non_http_links_too`.

### F5 · Every database connection waited ~2 s on Windows · Info · API4 (availability) · Fixed
Found while fuzzing (the run was unusually slow). The default address `localhost` resolved to IPv6 `::1`
first, where Docker does not listen, so each connection waited ~2 s before trying IPv4. With one connection
per request, a few parallel requests were enough to tie the API up.
**Fix:** default address `127.0.0.1`. One request went from ~2 s to **0.02 s**; the test suite from 126 s
to 2 s.

## BOLA / IDOR: why it does not apply yet

BOLA means "user A can read or change user B's object by changing an id". This API has **no users and no
private objects**: every job is equally visible to anyone who can reach it, so changing `/jobs/1` to
`/jobs/2` is not a vulnerability. Sequential ids are fine here.

It becomes relevant as soon as the API stores something per person (for example, notes and application
status for each job). That feature will come with authentication and BOLA tests: user A must get `404` for
user B's objects, on every method.

## Remaining risks

| # | Risk | Plan |
|---|---|---|
| R1 | No authentication (API2) | **Mitigated in the cloud** by the network: only one IP address reaches the API. Before opening it wider: API key or JWT, keeping `/health` public |
| R2 | No rate limiting (API4) | **Mitigated** by the one-address rule. Before opening it wider: rate limit at a gateway or with middleware |
| R3 | `server: uvicorn` banner (API8) | **Closed**: the container's command has `--no-server-header` (checked by `tests/test_container.py`) |
| R4 | `/docs` public | Reachable only from the allowed address; disable or protect it before opening the API wider |
| R5 | Local database password `jobradar` | Only for local Docker. **Closed in the cloud**: random password generated on the instance |
| R6 | Kafka without authentication or TLS | Only for local Docker; in the cloud, a managed Kafka (or queue) with TLS and per-service credentials: the collector may only write `jobs.raw`, the saver only read it and write `jobs.dlq` |
| R7 | Kafka web page without login | Debug tool only; never deploy it, or put it behind a login |
| R8 | Plain HTTP between the client and AWS (no TLS) | Accepted: the data are public job postings and there are no credentials in transit. Before opening it wider: HTTPS (a domain and a certificate, for example a reverse proxy with Let's Encrypt) |
| R9 | The allowed address is a home connection that can change | If the API stops answering, run `terraform apply` with the new `/32`. Never widen it to `0.0.0.0/0` (Terraform refuses) |
| R10 | Single instance: no backups, no high availability | Accepted for a demo. The data can be reloaded from a local `pg_dump`; a real service would use RDS with automated backups |
