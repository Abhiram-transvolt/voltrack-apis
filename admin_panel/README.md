# Voltrack Access Control Admin

Django admin for managing API tokens: per-endpoint access grants, per-endpoint
rate limits, and viewing what each token can currently call.

## What this touches, and what it doesn't

This project is deliberately isolated from the existing Django application
that also runs against the Voltrack Postgres database:

- **Its own identity.** `auth_user`, sessions, and the admin log all live in
  `admin_panel/db.sqlite3` — a separate database, separate login, separate
  superusers. Nothing here shares accounts with the other app.
- **Two tables, and only two.** The `voltrack` database connection (the real
  Postgres database) is restricted by `access_control/routers.py` to
  `tmpl_api_auth` and `tmpl_api_endpoint`. The router refuses to migrate
  *anything* onto that connection — this project cannot create, alter, or
  drop a table there, and cannot touch any table it didn't define.
- **`tmpl_api_endpoint` is read-only here.** FastAPI's startup sync owns that
  table; the admin only reads it to populate the endpoint grid.

## Setup

```bash
cd admin_panel
pip install -r requirements.txt          # or use the main venv, already has these
python manage.py migrate                 # creates db.sqlite3 — Django's own tables only
python manage.py createsuperuser
python manage.py runserver
```

Visit `http://localhost:8000/admin/`.

Reads its connection details from the same `.env` the FastAPI service uses
(`VOLTRACK_PROD_DB_URL`, `REDIS_HOST`, etc.) — one file is the source of truth
for both.

## How a change reaches the running API

1. Edit a token in the admin, save.
2. `access_control/signals.py` fires on save: deletes that token's cached
   Redis entry directly (its `access_key` is stored in plaintext, so the
   cache key — its SHA-256 hash — is computable without a lookup), and
   increments `authcfg:version` as a backstop for anything that bypasses the
   signal (a bulk update, a direct SQL edit).
3. The next request with that token reads fresh from Postgres and re-caches.
   No restart of the FastAPI service is required.

## Setting a token's access

Open a token, expand its section. Each endpoint has a checkbox and an
optional limit:

| State | Meaning |
|---|---|
| Unchecked | Not granted (in `restricted` mode) / no override (in `open` mode) |
| Checked, limit blank | Granted, uses the token's account-wide default limit |
| Checked, limit = N | Granted, capped at N requests/minute for this endpoint |
| Checked, limit = 0 | Granted the endpoint exists for this token, but suspended |

`access_mode` controls what "unchecked" means for the token as a whole:
`open` allows anything not explicitly turned off; `restricted` allows only
what's explicitly checked.

The "Permitted endpoints" section on the token's page summarizes all of this
by section, in plain language, instead of the raw JSON.
