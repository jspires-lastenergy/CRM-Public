# CRM

A relationship-management web app: organizations, contacts, an activity log, follow-ups, a dashboard, and Excel import/export. This repository holds the application code only. All names and records in the tests and sample data are fictional.

**Stack:** Django 5.2 and Django REST Framework, PostgreSQL 17, React 19 with TypeScript and Vite, Docker Compose.

## Run locally

Requires Docker and Python 3.

```sh
python3 scripts/init_local.py        # creates .env with random secrets
docker compose build
docker compose up -d db
docker compose run --rm backend python manage.py migrate --noinput
docker compose run --rm backend python manage.py seed_demo      # optional fictional data
docker compose run --rm backend python manage.py manage_user demo.contributor --set-password
docker compose up -d
```

Open http://localhost:3000 and sign in as `demo.contributor`.

## Checks

```sh
docker compose run --rm -e APP_ENV=test -e DEV_LOGIN_ENABLED=false backend python manage.py test --noinput
docker compose run --rm --no-deps frontend npm run build
bash e2e/run.sh                      # browser tests on an isolated copy
```

## Layout

- `backend/config/`: settings, URLs, health checks
- `backend/identity/`: users, roles, invitations, Google sign-in
- `backend/crm/`: organizations, contacts, activities, import/export, dashboard
- `frontend/src/`: React app
- `e2e/`: Playwright browser tests
- `deploy/gcp/`: example Cloud Run build, configuration and database grants; replace every placeholder

Never commit `.env`, real workbooks or exports. The ignore rules exclude them by default.
