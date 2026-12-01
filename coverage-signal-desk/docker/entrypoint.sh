#!/bin/sh
# Runs the synthetic end-to-end demo, publishes its output for the portfolio landing page,
# then serves the token-protected local API on the demo database.
set -eu
mkdir -p /data/demo /data/report
if [ -z "${COVERAGE_DESK_API_TOKEN:-}" ]; then
  if [ ! -s /data/api-token ]; then
    umask 077
    python -c "import secrets; print(secrets.token_urlsafe(32))" > /data/api-token
  fi
  COVERAGE_DESK_API_TOKEN="$(cat /data/api-token)"
  echo "No COVERAGE_DESK_API_TOKEN supplied: generated one in the container at /data/api-token (not printed)."
fi
export COVERAGE_DESK_API_TOKEN
if [ ! -s /data/demo/desk.sqlite3 ]; then
  python -m coverage_desk demo --workdir /data/demo | sed '/^Working files:/d' > /data/report/demo-output.txt
  python -m coverage_desk sheet --db /data/demo/desk.sqlite3 --date 2026-11-30 --format csv > /data/report/verification-queue.csv
fi
exec python -m coverage_desk serve --db /data/demo/desk.sqlite3 --crm /data/demo/crm.jsonl --host 0.0.0.0 --port 8701
