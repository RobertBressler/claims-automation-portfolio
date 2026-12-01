#!/bin/sh
# Simulated downstream systems on the container's loopback; the app on all container interfaces
# (Compose publishes it on the host's 127.0.0.1 only).
set -eu
mkdir -p /data/logs
uvicorn claims_lab.sims.app:app_from_env --factory --host 127.0.0.1 --port 8742 >/data/logs/sim.log 2>&1 &
# First start only: load the five fictional demo reports (same as ./lab seed) once the app is healthy.
if [ ! -f /data/.demo-seeded ]; then
  (
    for _ in $(seq 1 60); do
      python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8741/api/v1/health', timeout=1)" 2>/dev/null && break
      sleep 1
    done
    python scripts/seed_demo.py >/data/logs/seed.log 2>&1 && touch /data/.demo-seeded
  ) &
fi
exec uvicorn claims_lab.app:app_from_env --factory --host 0.0.0.0 --port 8741
