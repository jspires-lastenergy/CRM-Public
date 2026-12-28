#!/usr/bin/env bash
# Browser tests against an isolated copy of the app. Never touches the development database or real email.
#   e2e/run.sh            start the copy, seed it, run the tests, then remove the copy
#   KEEP=1 e2e/run.sh     leave the copy running afterwards (http://localhost:3200)
set -euo pipefail
cd "$(dirname "$0")/.."
compose=(docker compose -p crm-skeleton-e2e -f compose.yaml -f e2e/compose.e2e.yaml)
cleanup() { [ "${KEEP:-}" = "1" ] || "${compose[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT

"${compose[@]}" up -d --wait db
"${compose[@]}" run --rm backend python manage.py migrate --noinput
"${compose[@]}" run --rm backend python manage.py seed_demo
# Fictional demo accounts get a throwaway password for this copy only.
export E2E_PASSWORD="${E2E_PASSWORD:-$(node -e 'console.log(require("crypto").randomBytes(18).toString("base64url"))')}"
[ -n "$E2E_PASSWORD" ] || { echo "Could not create a test password." >&2; exit 1; }
"${compose[@]}" run --rm -e E2E_PASSWORD backend python manage.py shell -c "
import os
from identity.models import User
for name in ['demo.admin', 'demo.contributor', 'demo.viewer']:
    user = User.objects.get(username=name); user.set_password(os.environ['E2E_PASSWORD']); user.save()
"
"${compose[@]}" up -d backend frontend
for _ in $(seq 1 60); do curl -fsS http://localhost:3200/health/live/ >/dev/null 2>&1 && break; sleep 2; done

cd e2e
[ -d node_modules ] || npm ci
npx playwright install --with-deps chromium >/dev/null
BASE_URL=http://localhost:3200 npx playwright test "$@"
