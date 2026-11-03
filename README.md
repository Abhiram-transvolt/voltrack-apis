# Voltrack APIs

REST APIs for Voltrack vehicle data: telemetry (location, BMS, MCU, VCU), battery analytics, raw data exports and batch exports. The service is built with **FastAPI**, queries **AWS Athena** and **PostgreSQL**, and uses **Redis** for API-key caching and rate limiting. A separate **Django admin panel** manages API tokens, per-endpoint access and rate limits.

| | |
|---|---|
| API | FastAPI + Uvicorn (Python 3.11) |
| Admin panel | Django 5 + Gunicorn (separate project in `admin_panel/`) |
| Data | AWS Athena (S3), PostgreSQL |
| Cache / throttling | Redis 7+ |
| Deployment | Jenkins to AWS ECS Fargate (CloudFormation); Docker Compose for local stacks |

## Contents

- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Running the project](#running-the-project)
- [Project structure](#project-structure)
- [How a request flows](#how-a-request-flows)
- [Feature overview](#feature-overview)
- [Testing](#testing)
- [Adding a new endpoint](#adding-a-new-endpoint)
- [Maintenance jobs](#maintenance-jobs)
- [Deployment](#deployment)
- [Further documentation](#further-documentation)

---

## Quick start

**Prerequisites:** Python 3.11, Redis 7+ (needed for rate limiting), network access to the Postgres database, and AWS credentials with Athena and S3 access.

```bash
# 1. Create a virtual environment and install dependencies
python -m venv venv
source venv/bin/activate            # Windows (PowerShell): venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Start Redis (skip if you already have one running)
docker run -d --name voltrack-redis -p 6379:6379 redis:7-alpine

# 3. Create .env in the repo root (see Configuration below)

# 4. Run the API
uvicorn main:app --reload --port 9099
```

Then open:

| URL | What |
|---|---|
| http://localhost:9099/docs | Swagger UI |
| http://localhost:9099/redoc | ReDoc |
| http://localhost:9099/health | Health check (Redis, usage log and auth poller status) |
| http://localhost:9099/admin/ | Django admin panel, served by the same process (see below) |

All endpoints except `/`, `/health`, `/docs`, `/redoc` and `/openapi.json` need an `x-api-key` header. API keys live in the `tmpl_api_auth` table and are created from the admin panel.

---

## Configuration

Configuration is read from environment variables. For local development put them in a `.env` file in the repo root. It is git-ignored, so never commit it. The FastAPI service and the admin panel read the same file.

### Required

| Variable | Purpose |
|---|---|
| `AWS_REGION` | AWS region, for example `ap-south-1` |
| `ACCESS_KEY`, `SECRET_KEY` | AWS credentials for Athena and S3 |
| `ATHENA_DATABASE` | Athena database, `unified` |
| `ATHENA_OUTPUT_S3` | S3 location for Athena query results, for example `s3://bucket/athena-results/` |
| `VOLTRACK_PROD_DB_URL` | Postgres URL for auth, usage log and endpoint registry (`tmpl_api_auth`, `tmpl_api_endpoint`, `tmpl_api_usage_log`) |
| `REDIS_HOST`, `REDIS_PORT`, `REDIS_DB` | Redis connection (`REDIS_PASSWORD` is optional) |

### Optional

| Variable | Default | Purpose |
|---|---|---|
| `ENVIRONMENT` | `development` | Label shown on `/` and `/health` |
| `LOG_LEVEL` | `WARNING` | Terminal log level. The default shows only warnings and errors. Use `INFO` or `DEBUG` to see executed queries, timings and per-request detail. |
| `BATCH_EXPORT_BUCKET` | bucket of `ATHENA_OUTPUT_S3` | S3 bucket for batch and raw data exports |
| `VOLTRACK_JOB_DB`, `VOLTRACK_RAW_DB_URL`, `VOLTRACK_JOBS_CLONE_URL`, `TELEMETRY_DB_URL` | none | Postgres URLs used by the analytics and raw DB APIs in `voltrack_job_apis/` |
| `RATE_LIMIT_ENABLED` | `true` | Kill switch for rate limiting |
| `RATE_LIMIT_DEFAULT_PER_MIN` | `60` | Limit for users with no `rate_limit` set |
| `RATE_LIMIT_FAIL_OPEN` | `true` | Allow requests when Redis is down (`false` rejects them) |
| `AUTH_CACHE_BACKSTOP_TTL_SECONDS` | `86400` | Upper bound on a cached API-key record's lifetime |
| `AUTH_POLL_INTERVAL_SECONDS` | `10` | How often the poller checks `tmpl_api_auth` for raw SQL edits |
| `USAGE_LOG_ENABLED` | `true` | Request usage logging |

Admin panel variables (`DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, `DJANGO_DB_PATH`, `DJANGO_ADMIN_USERNAME`, `DJANGO_ADMIN_PASSWORD`) are described in [admin_panel/README.md](admin_panel/README.md).

Minimal `.env` for local development:

```env
AWS_REGION=ap-south-1
ACCESS_KEY=your_aws_access_key
SECRET_KEY=your_aws_secret_key
ATHENA_DATABASE=unified
ATHENA_OUTPUT_S3=s3://your-bucket/athena-results/
VOLTRACK_PROD_DB_URL=postgresql://user:password@host:5432/voltrack
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=1
```

---

## Running the project

### FastAPI service (local)

```bash
uvicorn main:app --reload --port 9099
```

On startup the app connects to Redis, syncs the endpoint registry into `tmpl_api_endpoint`, and starts the usage log writer and the auth change poller. If Redis is unreachable the API still starts: authentication falls back to Postgres and throttling is skipped.

### Admin panel

**Embedded (how production runs it).** The Django admin runs inside the API process: starting the API also serves it at `/admin/`, on the same host and port. `admin_embed.py` hands `/admin` and `/static` to Django and everything else to FastAPI, so admin requests use Django's login instead of an API key. In local development (`ENVIRONMENT` unset or `development`) it works out of the box; the first login is `admin` / `adminuser123`, so change it.

Outside development the admin only turns on when `DJANGO_SECRET_KEY` and `DJANGO_ADMIN_PASSWORD` are set. If they are missing the API still starts and `/admin` stays off, with a warning in the logs. Set `ADMIN_PANEL_ENABLED=false` to turn it off explicitly.

**Standalone (optional).**

The admin panel is a separate Django project with its own dependencies, so use its own virtual environment.

```bash
cd admin_panel
python -m venv venv
source venv/bin/activate            # Windows (PowerShell): venv\Scripts\Activate.ps1
pip install -r requirements.txt
python manage.py migrate            # creates admin_panel/db.sqlite3 (Django's own tables only)
python manage.py createsuperuser
python manage.py runserver          # http://localhost:8000/admin/
```

### Docker Compose (API + admin + Redis + nginx)

```bash
docker compose up --build -d        # build and start everything
docker compose logs -f voltrack-apis
docker compose down                 # stop
```

| Service | Role | Exposed |
|---|---|---|
| `nginx` | Single entry point: `/admin/` and `/static/` go to Django, everything else to FastAPI | port 80 |
| `voltrack-apis` | FastAPI service (uvicorn, 2 workers, port 8017) | internal only |
| `voltrack-admin` | Django admin panel (gunicorn, port 8000) | internal only |
| `redis-api` | Redis with persistence | internal only |

The compose file reads `.env` from the repo root. Once it is up, the API is at `http://localhost/docs` and the admin panel at `http://localhost/admin/`.

---

## Project structure

```
voltrack-apis/
├── main.py                      # FastAPI app: routers, middleware, startup/shutdown
├── admin_embed.py               # Serves the Django admin at /admin inside this process
├── apis.py                      # Core endpoints: /telemetry, /location, /bms, /mcu, /vcu
├── batch_process_api.py         # Batch (Parquet) exports to S3
├── raw_parsed_unified_apis.py   # Raw-parsed unified data endpoints
├── query_columns.py             # Column lists per table
├── utils.py                     # Shared helpers (IST/epoch conversion, etc.)
│
├── api_auth_service.py          # AuthMiddleware: API key check, access control, rate limit
├── rate_limit_service.py        # Redis rate limiter and auth cache
├── redis_client.py              # Async Redis connection pool
├── auth_change_poller.py        # Background thread: invalidates cache on raw SQL edits
├── endpoint_registry_service.py # Syncs FastAPI routes into tmpl_api_endpoint
├── endpoint_resolver.py         # Maps a request path to its endpoint code
├── usage_log_service.py         # Non-blocking request usage logging
├── aws_s3_service.py            # Athena client and query helper
│
├── voltrack_job_apis/           # Analytics APIs (battery, SOC, temperature, charging, alerts, ...)
│   ├── parameter_validator.py   # Shared validators (vendor, spv, registration_number, dates)
│   └── db_connection.py         # Postgres session factories
├── voltrack_raw_data_apis/      # Raw data export APIs (location, BMS) with S3 / .xlsx output
│
├── admin_panel/                 # Django admin for tokens, endpoint grants and rate limits
│   ├── access_control/          # models, admin, signals, DB router
│   └── voltrack_admin/          # Django project settings and URLs
│
├── usage_rollup.py              # Nightly job: daily usage summary
├── partition_maintenance.py     # Nightly job: usage log partitions
│
├── tests/                       # pytest suite (tests/integration needs live infrastructure)
├── docs/API_REFERENCE.md        # Detailed endpoint reference
├── helm/                        # Legacy Kubernetes chart (not used by the Jenkins pipeline)
├── nginx/nginx.conf             # Reverse proxy for Docker Compose
├── cloudformation/              # ECS service stack (used by the Jenkins pipeline)
├── Dockerfile, docker-compose.yml
├── Jenkinsfile                  # CI/CD: build, push to ECR, deploy via CloudFormation
└── requirements.txt
```

---

## How a request flows

```
Client ── x-api-key ──▶ AuthMiddleware (api_auth_service.py)
                          1. API key lookup: Redis cache first, Postgres on a miss
                          2. Resolve the endpoint code for the path
                          3. Access check: 403 if a restricted token lacks the endpoint
                          4. Rate limit check in Redis: 429 when over quota
                          5. Usage log entry (queued in memory, written in batches)
                        ──▶ Router handler ──▶ Athena / Postgres ──▶ JSON or S3 link
```

Tokens, access modes and limits are managed in the admin panel. A change reaches the running API without a restart: the admin panel deletes the cached entry, and `auth_change_poller.py` covers edits made directly in SQL.

---

## Feature overview

| Area | Endpoints (prefix `/api/v1`) | Notes |
|---|---|---|
| Telemetry | `/telemetry`, `/location`, `/bms`, `/mcu`, `/vcu` | Cursor pagination, queried from Athena |
| Batch export | `/batch/{location,bms,mcu,vcu}/export` | Large Parquet exports to S3, polled by job id |
| Raw data export | `/raw-data/{location,bms}/export` and `.../export/status/{job_id}` | Async, up to 7 days per query within the last 90 days, delivered as a styled `.xlsx` (CSV fallback) |
| Analytics | `/analytics/*`, `/processed/*`, `/raw-db/*` | Battery SOC/SOH, temperature and voltage differentials, charging sessions, alerts, and more |
| Rate limiting | built into the middleware | Per user and per endpoint, fixed 1-minute window, response headers `X-RateLimit-*` |
| Admin panel | `/admin/` | Per-endpoint access, limits and suspension per token |

Request and response examples for the telemetry and batch endpoints are in [docs/API_REFERENCE.md](docs/API_REFERENCE.md). The admin panel is covered in [admin_panel/README.md](admin_panel/README.md).
---

## Testing

```bash
pytest                              # full suite
pytest -m "not integration"         # unit tests only (integration tests are excluded from the CI deploy gate)
pytest tests/test_rate_limit.py -v  # a single file
pytest -k raw_data                  # tests matching a name
```

Unit tests mock Athena, Postgres and Redis (`fakeredis`), so they need no credentials. Tests marked `integration` (in `tests/integration/`) need live Postgres and Athena.

---

## Adding a new endpoint

1. Create a router file in `voltrack_job_apis/` (or `voltrack_raw_data_apis/` for exports), and use the validators from `voltrack_job_apis/parameter_validator.py` for `vendor`, `spv`, `registration_number` and dates.
2. Register it in `main.py` with `app.include_router(router, prefix="/api/v1/...", tags=["Section Name"])`. The tag becomes the section name in the admin panel.
3. Add tests under `tests/`.
4. Start the app. Startup syncs the new route into `tmpl_api_endpoint` and assigns it an endpoint code. It then shows up in the admin panel's token form, where you can grant it or set a limit.

Endpoint codes are never reused, so renaming or removing a route cannot make an old grant point at a different endpoint.

---

## Maintenance jobs

The usage log table `tmpl_api_usage_log` is partitioned by day. Two standalone scripts keep it bounded, and they run nightly as Kubernetes CronJobs (see `helm/templates/`).

```bash
python usage_rollup.py                                          # summarise yesterday (UTC)
python usage_rollup.py --since 2026-08-10 --until 2026-08-19    # backfill a range

python partition_maintenance.py --dry-run                       # preview partition create/drop
python partition_maintenance.py                                 # create ahead, drop expired
```

Run the rollup before partition maintenance. A partition is only dropped once its day has been rolled up.

### API key expiry reminders

`token_expiry_reminder.py` runs daily at 09:00 IST on ECS: an EventBridge Scheduler rule (`voltrack-apis-<env>-token-expiry-reminder`, defined in `cloudformation/voltrack-apis-service.yaml`) starts a one-off Fargate task from the same image. It is enabled in prod only; dev/uat have the rule DISABLED. The Helm CronJob in `helm/` is the legacy equivalent and is not used by the Jenkins/ECS pipeline. The job asks CNS to email a reminder for every key in `tmpl_api_auth` whose `ttl` is within 7 days. CNS sends only at 7/3/2/1 days left and never twice, so re-running is safe. The email's "Refresh token" button opens that key's page in the admin panel (`/admin/access_control/apiauth/<id>/change/`).

```bash
python token_expiry_reminder.py --dry-run     # list what would be sent
python token_expiry_reminder.py               # send
```

Needs `CNS_ACCESS_KEY` (Email service enabled) in the `voltrack-apis-<env>-config` Secrets Manager secret, and `TOKEN_EXPIRY_REFRESH_BASE_URL` (the public https base URL, on a domain CNS allows; the ECS task sets it to `https://<HostHeader>`, and it must be the base only, without `/admin/...`). Run history and errors are in the `/ecs/voltrack-apis-<env>` log group, stream prefix `token-reminder`. Optional: `CNS_BASE_URL`, `TOKEN_EXPIRY_SYSTEM_NAME`.

---

## Deployment

Jenkins deploys on push to these branches:

| Branch | Environment | Host |
|---|---|---|
| `development` | dev | dev-voltrack-apis.transvolt.org |
| `uat` | uat | uat-voltrack-apis.transvolt.org |
| `production` | prod | voltrack-apis.transvolt.org |

Pipeline (see [Jenkinsfile](Jenkinsfile)): build the Docker image and push it to ECR, run DB migrations, wait for tester sign-off (uat and prod), deploy the ECS service through CloudFormation (`cloudformation/voltrack-apis-service.yaml`), wait for the service to be stable, then health-check the host.

One container serves both the API and the admin panel. After a deploy, `https://<host>/docs` is the API and `https://<host>/admin/` is the admin panel.

**Config.** Settings are injected from AWS Secrets Manager (`voltrack-apis-<env>-config`). Every key the task definition references must exist in that secret, including the admin keys `DJANGO_SECRET_KEY` and `DJANGO_ADMIN_PASSWORD`. Add them before deploying.

`helm/`, `release.sh`, [JENKINS.md](JENKINS.md) and [DEPLOYMENT_ENVIRONMENTS.md](DEPLOYMENT_ENVIRONMENTS.md) describe an older Kubernetes setup that the pipeline no longer uses.

---

## Further documentation

| Document | Contents |
|---|---|
| [docs/API_REFERENCE.md](docs/API_REFERENCE.md) | Endpoint reference with parameters, examples and error responses |
| [admin_panel/README.md](admin_panel/README.md) | Admin panel setup and how access grants and limits work |
| [JENKINS.md](JENKINS.md) | CI/CD pipeline and required Jenkins credentials |
| [DEPLOYMENT_ENVIRONMENTS.md](DEPLOYMENT_ENVIRONMENTS.md) | Environment, namespace and port mapping |
