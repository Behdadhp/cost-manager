# Cost Manager

A small self-hosted Django app for tracking personal spending. Upload a credit-card statement PDF, the app extracts the transactions with `pdfplumber`, classifies them by category, and shows totals, refunds, interest, and currency-conversion warnings on a dashboard.

## Stack

- Python 3 + Django 5
- SQLite (single-file DB, no server needed)
- `pdfplumber` for PDF parsing
- Single-user / login-required (superuser is created from env vars)

## Project layout

```
cost_manager/        Django project (settings, urls, wsgi)
costs/               Main app: models, parsers, categorization, views
templates/           Project-level templates (login page, base layout)
manage.py
requirements.txt
.env.example         Copy to .env and fill in
```

## Setup

1. Clone the repo and `cd` into it.
2. Copy the env template and edit it:
   ```bash
   cp .env.example .env
   # edit .env: set DJANGO_SECRET_KEY, DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_PASSWORD, etc.
   ```
3. Create a virtualenv and install dependencies:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install --upgrade pip
   .venv/bin/pip install -r requirements.txt
   ```
4. Apply migrations and create the superuser:
   ```bash
   .venv/bin/python manage.py migrate
   .venv/bin/python manage.py createsuperuser_from_env
   ```
5. Run the dev server:
   ```bash
   .venv/bin/python manage.py runserver 127.0.0.1:9876
   ```
6. Open http://127.0.0.1:9876/ and sign in with the credentials from `.env`.

### One-shot script (not in git)

The repo originally ships with a `start.sh` that does steps 3–5 in one go (creates the venv if missing, installs requirements, sources `.env`, runs migrations, ensures the superuser, and starts the dev server on `PORT` — default `9876`). It is gitignored because it's a local convenience. To recreate it, save the following as `start.sh` in the project root and `chmod +x start.sh`:

```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt

if [ -f ".env" ]; then
  set -a; source .env; set +a
else
  echo "WARNING: .env not found. Copy .env.example to .env and edit it."
fi

.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py createsuperuser_from_env

PORT="${PORT:-9876}"
exec .venv/bin/python manage.py runserver "127.0.0.1:${PORT}"
```

Then just run `./start.sh`.

## Environment variables

Set these in `.env` (see `.env.example`):

| Variable                     | Purpose                                       |
|------------------------------|-----------------------------------------------|
| `DJANGO_SECRET_KEY`          | Django secret key (required in production)    |
| `DJANGO_DEBUG`               | `True` / `False`                              |
| `DJANGO_ALLOWED_HOSTS`       | Comma-separated hostnames                     |
| `DJANGO_SUPERUSER_USERNAME`  | Login username for the single user            |
| `DJANGO_SUPERUSER_PASSWORD`  | Login password                                |
| `DJANGO_SUPERUSER_EMAIL`     | Optional                                      |
| `PORT`                       | Dev-server port (default `9876`)              |

## Notes

- The database (`db.sqlite3`) is gitignored — every checkout starts empty. Run migrations and the superuser command after cloning.
- Uploaded PDFs are parsed in memory and discarded; nothing is written to disk.
