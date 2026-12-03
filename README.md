# RealTimeScheduler

Intelligent, fairness-aware, collaborative lab scheduling: physical seat booking, TeamSync (consecutive slots /
nearby seats), FlexiSlot exchanges, background GPU training and automatic fair allocation every 5 minutes.
FastAPI + PostgreSQL modular monolith, React + Tailwind UI, optional Redis.
**Read [STATUS.md](STATUS.md) and [docs/IMPLEMENTATION_REPORT.md](docs/IMPLEMENTATION_REPORT.md)** (audit, algorithms,
DB changes, test results, limitations). API reference: [docs/API.md](docs/API.md) (or `/docs` when running).

The original HLD is retained in `docs/Original_HLD.pdf` (and its architecture image).

For an easy classroom walkthrough, see [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md). It includes setup, demo-data seeding, student/admin demo sequences and a system-design talk track.

## Demo Login Credentials

The following credentials are intended for local development and classroom demonstrations.

### 1. Admin Account

| Field | Credential |
|---|---|
| Email | `admin@example.edu` |
| Password | `admin12345` |
| Role | Administrator |

The administrator can:
- Create and manage laboratories.
- Configure equipment, resources, and seat layouts.
- Create and manage booking slots and allocation rounds.
- Trigger allocation manually.
- Monitor student requests and booking status.
- View scheduling and fairness analytics.

### 2. Student Demo Accounts

The following accounts are available in the seeded demo environment.

| Student | Email | Password |
|---|---|---|
| Student 1 | `student1@demo.edu` | `password123` |
| Student 2 | `student2@demo.edu` | `password123` |
| Student 3 | `student3@demo.edu` | `password123` |
| Student 4 | `student4@demo.edu` | `password123` |
| Student 5 | `student5@demo.edu` | `password123` |
| Student 6 | `student6@demo.edu` | `password123` |

### 3. Creating Demo Accounts and Data

After starting the backend, run:

```bash
cd backend
DEMO_API_URL=http://127.0.0.1:8080/api \
ADMIN_EMAIL=admin@example.edu \
ADMIN_PASSWORD=admin12345 \
python -m scripts.seed_demo
```

This initializes the demonstration environment with laboratories, seat maps, slots, and student accounts.

### 4. Important Security Notice

- These are demonstration credentials only.
- Change the default administrator password before deployment.
- Never commit production passwords, API keys, database credentials, or secret environment files to GitHub.
- Production deployments should use strong, unique credentials configured through environment variables.


## Quick start with Docker (3 backend replicas behind Nginx)
```bash
cp .env.example .env            # set strong secrets
docker compose up --build --scale backend=3
# UI + API: http://localhost:8080   API docs: http://localhost:8080/docs
# log in as the admin from .env (ADMIN_EMAIL / ADMIN_PASSWORD); students register themselves
```
Stop `redis` at any time: everything keeps working on PostgreSQL (live updates just fall back to a ~2 s poll).

Services: db, redis, migrate, backend (scalable), worker (allocation scheduler), gpu-runner (training jobs; CPU
execution slots when the node has no GPU), frontend, nginx. NVIDIA hosts: `docker compose --profile gpu up --build`.

## Full stack without Docker (what the E2E tests run against)
```bash
cd frontend && npm ci && npm run build && cd ..
DATABASE_URL=postgresql+psycopg2://user:pw@localhost/rts REDIS_URL=redis://localhost:6379/0 scripts/local_stack.sh 2 8080
cd backend && DEMO_API_URL=http://127.0.0.1:8080/api python -m scripts.seed_demo      # labs, seat maps, slots, students
cd .. && E2E_BASE=http://127.0.0.1:8080 python -m pytest e2e -q                         # Playwright (Chrome)
scripts/local_stack.sh stop
```

## Run locally without Docker (SQLite)
```bash
cd backend && pip install -r requirements.txt
cd ../frontend && npm ci && npm run build       # rebuilds the redesigned frontend into dist/
cd ../backend
FRONTEND_DIST=../frontend/dist uvicorn app.main:app --reload     # UI at http://localhost:8000/
python -m app.worker                                               # second terminal: auto allocation, events, offers, retries
RUNNER_CPU_SLOTS=2 python -m app.gpu_runner                        # third terminal: GPU/CPU training jobs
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
