# RealTimeScheduler

Intelligent, fairness-aware, collaborative lab scheduling. FastAPI + PostgreSQL modular monolith, React + Tailwind UI,
optional Redis. **Read STATUS.md for what is verified and the known limitations.**

The original HLD is retained in `docs/Original_HLD.pdf` (and its architecture image).

For an easy classroom walkthrough, see [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md). It includes setup, demo-data seeding, student/admin demo sequences and a system-design talk track.

## Quick start with Docker (3 backend replicas behind Nginx)
```bash
cp .env.example .env            # set strong secrets
docker compose up --build --scale backend=3
# UI + API: http://localhost:8080   API docs: http://localhost:8080/docs
# log in as the admin from .env (ADMIN_EMAIL / ADMIN_PASSWORD); students register themselves
```
Stop `redis` at any time: everything keeps working on PostgreSQL (live updates just fall back to a ~2 s poll).

## Run locally without Docker (SQLite)
```bash
cd backend && pip install -r requirements.txt
cd ../frontend && npm ci && npm run build       # rebuilds the redesigned frontend into dist/
cd ../backend
FRONTEND_DIST=../frontend/dist uvicorn app.main:app --reload     # UI at http://localhost:8000/
python -m app.worker                                               # second terminal: rounds, events, offers, retries
```
Local dev defaults: admin `admin@example.edu` / `admin12345` (override ADMIN_EMAIL / ADMIN_PASSWORD). Docker uses values from `.env`; change all example secrets before startup.
Frontend dev server with hot reload: `cd frontend && npm run dev` (proxies /api to :8000).
Production schema: `cd backend && alembic upgrade head` (set `AUTO_CREATE_TABLES=false`).

## Tests
```bash
cd backend && python -m pytest -q                         # SQLite (3 Postgres-only races skipped)
TEST_DATABASE_URL=postgresql+psycopg2://u:p@host/rts_test TEST_REDIS_URL=redis://localhost:6379/0 python -m pytest -q   # everything
cd frontend && npm test                                   # component tests
E2E_BASE=http://127.0.0.1:8300 npm test                   # + React UI against a running backend
python -m scripts.simulate 1                              # policy comparison table
DATABASE_URL=... loadtest/run_local.sh 3 40 30            # load test (needs nginx + locust)
```
## Typical flow
admin creates lab, slots and a round -> students rank slots and submit (or teams request blocks) -> at the deadline the worker (or "Run now")
allocates -> students see bookings, explanations and live notifications -> cancellations/offers/exchanges reshuffle capacity under the same fairness rules.
Docs: docs/ARCHITECTURE.md (diagrams, ER, algorithms, complexity, decisions, measurements).


## Demo data

After starting the backend, create repeatable demo labs, single-capacity future slots and an open round:

```bash
cd backend
DEMO_API_URL=http://127.0.0.1:8080/api ADMIN_EMAIL=your-admin-email ADMIN_PASSWORD=your-admin-password python -m scripts.seed_demo
```

See [the full demo guide](docs/DEMO_GUIDE.md) for local/Docker commands, workflow order, troubleshooting and the System Design explanation.
