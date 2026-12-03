#!/bin/sh
# Usage: loadtest/run_local.sh <replicas> <users> <seconds>
# Needs: postgres reachable via $DATABASE_URL (fresh empty DB), nginx, locust. Not Docker based.
N=${1:-1}; USERS=${2:-50}; SECS=${3:-30}
cd "$(dirname "$0")/.."
D=/tmp/lt$N; rm -rf $D; mkdir -p $D
UP=""; PIDS=""
for i in $(seq 1 $N); do
  P=$((8100+i))
  (cd backend && DATABASE_URL="$DATABASE_URL" uvicorn app.main:app --port $P --log-level warning >$D/b$i.log 2>&1 & echo $! >>$D/pids)
  UP="$UP server 127.0.0.1:$P;"
done
cat > $D/nginx.conf <<CONF
pid $D/nginx.pid; error_log $D/err.log; daemon on;
events { worker_connections 4096; }
http { access_log off; client_body_temp_path $D/t1; proxy_temp_path $D/t2; fastcgi_temp_path $D/t3; uwsgi_temp_path $D/t4; scgi_temp_path $D/t5;
  upstream api { $UP }
  server { listen 8080; location / { proxy_pass http://api; proxy_http_version 1.1; proxy_set_header Connection ""; } } }
CONF
sleep 6; nginx -c $D/nginx.conf
python loadtest/seed.py http://127.0.0.1:8080
locust -f loadtest/locustfile.py --host http://127.0.0.1:8080 -u $USERS -r 10 --headless -t ${SECS}s --csv $D/res --only-summary 2>&1 | tail -5
nginx -c $D/nginx.conf -s stop; kill $(cat $D/pids)
echo "== results ($N replica(s)) =="; cat $D/res_stats.csv | cut -d, -f2,3,4,6,19,20,21 | head -20
