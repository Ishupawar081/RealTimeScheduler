#!/usr/bin/env bash
# Run the complete production topology WITHOUT Docker: alembic migration, N backend replicas, background worker,
# GPU runner and Nginx load balancer serving the built React app.
#   DATABASE_URL=postgresql+psycopg2://user:pw@host/db REDIS_URL=redis://localhost:6379/0 scripts/local_stack.sh [replicas] [port]
# Stop with:  scripts/local_stack.sh stop
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN="${RUN_DIR:-/tmp/rts-stack}"
if [[ "${1:-}" == "stop" ]]; then
  for f in "$RUN"/*.pid; do [[ -f "$f" ]] && kill "$(cat "$f")" 2>/dev/null || true; done
  nginx -c "$RUN/nginx.conf" -s quit 2>/dev/null || true
  echo "stopped"; exit 0
fi
REPLICAS="${1:-2}"; PORT="${2:-8080}"
: "${DATABASE_URL:?set DATABASE_URL}"
export DATABASE_URL REDIS_URL="${REDIS_URL:-}" AUTO_CREATE_TABLES=false
export JWT_SECRET="${JWT_SECRET:-local-dev-secret-please-change-0123456789}"
export ADMIN_EMAIL="${ADMIN_EMAIL:-admin@example.edu}" ADMIN_PASSWORD="${ADMIN_PASSWORD:-admin12345}"
export RUNNER_CPU_SLOTS="${RUNNER_CPU_SLOTS:-2}" JOB_DATA_DIR="${JOB_DATA_DIR:-$RUN/jobdata}"
mkdir -p "$RUN"
[[ -d "$ROOT/frontend/dist" ]] || (cd "$ROOT/frontend" && npm ci && npm run build)
cd "$ROOT/backend"
alembic upgrade head
UP=""
for i in $(seq 1 "$REPLICAS"); do
  p=$((8000 + i))
  nohup uvicorn app.main:app --host 127.0.0.1 --port "$p" > "$RUN/backend$i.log" 2>&1 & echo $! > "$RUN/backend$i.pid"
  UP="$UP server 127.0.0.1:$p max_fails=3 fail_timeout=10s;"
done
nohup python -m app.worker > "$RUN/worker.log" 2>&1 & echo $! > "$RUN/worker.pid"
nohup python -m app.gpu_runner > "$RUN/runner.log" 2>&1 & echo $! > "$RUN/runner.pid"
sed -e "s#__RUN__#$RUN#g" -e "s#__UPSTREAMS__#$UP#" -e "s#__PORT__#$PORT#" -e "s#__DIST__#$ROOT/frontend/dist#" \
    "$ROOT/nginx/nginx.local.conf.template" > "$RUN/nginx.conf"
nginx -t -c "$RUN/nginx.conf" && nginx -c "$RUN/nginx.conf"
for _ in $(seq 1 40); do curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && break; sleep 0.5; done
curl -s "http://127.0.0.1:$PORT/health"; echo
echo "UI + API: http://127.0.0.1:$PORT   (logs in $RUN)"
