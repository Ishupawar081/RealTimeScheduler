# RealTimeScheduler v2 — Implementation report

Everything below was implemented in the existing code base (modular FastAPI monolith + React) and verified by
running it. "Verified" always means an automated test or a real-browser run that passed; where something could not
be run here it is listed under *Known limitations*. Diff against the uploaded project: `git log` / `git diff 7d3ddf6`.

## 1. Audit — what was broken, missing or disconnected

| # | Finding (in the uploaded project) | Fix |
|---|---|---|
| A1 | **Login screen bug**: the "Sign in" / "Register" switch buttons called the submit handler, so clicking the *Register* tab immediately POSTed a registration with empty fields. | One form with explicit **Log in** and **Register** actions; component test proves Register never logs in and vice-versa. |
| A2 | The original real-API UI test (`e2e.test.jsx`) no longer worked after the UI redesign (two elements named "Register"). STATUS.md admitted the redesigned UI was never run. | Passes again against a real backend; the whole UI is now covered by Playwright. |
| A3 | **Redis client poisoning**: when any SSE client disconnected, its pub/sub error was reported through `_fail()`, which marks the *shared* Redis client down for 5 s for the whole replica (rate limiting off, live updates fall back to polling). Every closed browser tab triggered it. Found by Playwright (`redis: down` on one replica). | Per-connection errors only affect that stream; regression test in `tests/test_redis.py`. |
| A4 | `Lab.seats` existed but there were no physical seats at all; bookings were pure headcounts. | Seat model, seat maps, seat-level booking, automatic seat assignment everywhere a booking is created. |
| A5 | Waitlist **Offers page existed but had no navigation entry** (unreachable). | Added to the student navigation. |
| A6 | FlexiSlot: no way for the proposer to withdraw; proposals never expired; after an exchange executed, other proposals on the same bookings stayed "pending" until someone consented; frequency limit counted *lifetime* exchanges; identical duplicate proposals allowed; team bookings could be listed; the UI could not state which slots one would accept (so circular exchanges were only "any ↔ any"), could not unlist, and history showed only slot ids. | All fixed (see §3.4). |
| A7 | Numeric fairness policy weights (100/10/5/50) hard-coded. | Admin-configurable weights. |
| A8 | No booking limits, no cancellation deadline, no admin cancellation, no student management, no deactivation. | Implemented (policy keys + admin UI); deactivated accounts are refused even with an old token. |
| A9 | Admin "Run now" bypassed any lock/log; nothing prevented two allocation executions from overlapping except the round CAS; runs were not recorded. | Single locked + logged execution path for manual, periodic and deadline runs. |
| A10 | Creating a second slot with the same (lab, start) returned a 500 (unique-constraint crash). | Clean 409. |
| A11 | Bugs found *in my own new code* during testing and fixed before delivery: automatic mode closed and reopened an empty round every interval (found by the multi-cycle test); admin tab switching rendered the previous tab's data with the new view and crashed React (found by Playwright, regression test added). | Fixed. |

Existing features re-verified (tests still green, nothing weakened or deleted): authentication, labs/slots, rounds,
lexicographic/numeric fairness, first-time quota, Kuhn augmenting-path admission, Min-Cost Max-Flow assignment,
cancellation reallocation, waitlist offers + auto-accept, attendance confirmation, round-based team requests,
simulator + Jain index, outbox notifications + SSE, audit log, idempotency.

## 2. Architecture (what changed)

```
Browser (React) ──► Nginx ──► backend replica 1..N (FastAPI, stateless)
                               │                └─ /api/* + SSE
                               ▼
                        PostgreSQL (source of truth) ◄── worker (allocation scheduler, offers, exchanges expiry,
                               ▲                          stale-GPU-job recovery, integrity checks, notifications)
                               └──────────────────────── gpu-runner (one per GPU node; runs training subprocesses)
                        Redis (optional: SSE wake-ups, rate limiting)
```

New backend modules: `seats.py`, `seat_groups.py` (pure algorithm), `teamsync_consecutive.py`, `teamsync_nearby.py`,
`autoalloc.py`, `gpu.py`, `gpu_runner.py`, `training/` (training programs), `admin_ops.py`, `api_ext.py` (routes).
`scheduling.py`, `exchange.py`, `teams.py`, `api.py`, `worker.py`, `cache.py`, `auth.py` were repaired/extended.

## 3. Features and algorithms

### 3.1 Physical seat booking
Labs get a seat layout generated as a grid (rows × seats per row, aisle gaps, GPU seats); seats can be disabled.
The seat map shows free / taken / yours / disabled per slot. A student books a chosen seat or "any free seat".

Rules checked in one transaction: slot open and in the future, lab active, no timetable/booking overlap, not already in
the slot, max active bookings, max hours per ISO week, booking horizon, remaining capacity, and **fairness-queue
protection** (seats that waiting round requests ranking this slot could still win are not sold first-come).
Round allocation, cancellation reallocation, offers and exception approvals assign the lowest free seat automatically.

Double-booking prevention (defence in depth): `SELECT … FOR UPDATE` on the slot row (serialises all bookings of a
slot), partial unique index `uq_slot_seat_active (slot_id, seat_id) WHERE confirmed`, `uq_active_booking
(student_id, slot_id) WHERE confirmed`, and a post-insert capacity re-check. Race-tested: 30 threads → 1 winner for
one seat; 40 threads on 6 places → exactly 6 bookings on 6 distinct seats.

### 3.2 TeamSync — two independent variants
**Variant 1 – consecutive time slots** (`teamsync_consecutive.py`). Input: explicit slots or start slot + count (1–6).
Validation: same lab, each slot ends exactly when the next starts, all open/future; every member conflict-free and
within limits; every slot has capacity ≥ team size. All slot rows are locked **in ascending id order** (deadlock-free
when transactions overlap), then seats are planned: the intersection of free seats across all slots is used so each
member keeps one seat for the whole block; otherwise per-slot seats. Everything is inserted in one savepoint — any
failure means nothing is written (tested: full 2nd slot, a member's lecture, a gap). The pre-existing *round-based*
team request remains available as the queued alternative of this variant.

**Variant 2 – nearby seats** (`teamsync_nearby.py` + `seat_groups.py`). One lab, one slot, one seat per member:
1. Graph G over **free** seats; edge if king-move neighbours (8-adjacency, policy) or orthogonal (4). Aisles are real
   gaps in the column coordinate, so they break adjacency. O(F²) build.
2. BFS connected components; a seed whose component has < k seats is skipped. O(F+E).
3. From each viable seed grow best-first: add the frontier seat (graph neighbour of the group) closest to the group
   centroid. Growth follows edges, so the group is always **connected**; centroid-greed makes it compact (2×2 beats
   1×4). O(F·k·F).
4. Score = (sum of pairwise distances, bounding-box area, seed position) → deterministic best group.
5. Optional "nearby" fallback: k nearest seats with max pairwise distance ≤ `team_nearby_max_distance`.
Leaders can also hand-pick seats; they are validated (connected, or within the distance). Free seats are computed
*after* locking the slot. Property test: 200 random layouts → every returned group is connected and of size k.
Race test: two teams of 3 for 5 seats in a row → exactly one wins.

### 3.3 Background GPU training
* **Queue**: `queued → running → succeeded | failed | timeout | cancelled`; per-student limits (running, queued),
  device count, memory, runtime; idempotent submission; templates only by default (custom commands need an explicit
  admin policy).
* **Scheduling**: fair-share order — fewer running jobs, then fewer GPU-minutes in the last 7 days, then FIFO. Gang
  scheduling: a job starts only when *all* requested devices are free on one node.
* **Resource management**: claim = CAS `queued→running` + one `GpuAllocation` per device in the same transaction;
  partial unique index `uq_gpu_device_active` makes a device impossible to double-allocate whatever the number of
  runners (race-tested). Devices can be put in maintenance or the "interactive" pool (excluded from batch).
* **Isolation**: each job is its own process group with `CUDA_VISIBLE_DEVICES` limited to its devices, private work
  directory, `nice 10`, one BLAS thread, rlimits (CPU seconds, address space for CPU jobs, file size, open files).
  Training never runs in the web process, so interactive users are unaffected (E2E: another student books a seat in
  < 15 s while a job trains).
* **Monitoring**: progress/metrics files + log tail copied to the DB every tick; job lease renewed; nvidia-smi
  utilisation. Lost runner → lease expires → job requeued (max 2 attempts) and devices freed; device offline alerts.
* **Real hardware only**: GPUs are detected with `nvidia-smi`. With none (this sandbox), the runner registers
  `RUNNER_CPU_SLOTS` CPU execution slots labelled "kind=cpu" — shown as such in the UI, never as GPUs.
  Templates: MLP classifier (numpy; PyTorch on CUDA when available) and logistic regression — real training.

### 3.4 FlexiSlot (repaired)
* Direct exchange = 2-cycle; circular exchange = k-cycle (3..`exchange_max_cycle_len`).
* **Graph**: vertices = listed bookings, edge i→j if owner(i) accepts slot(j) (`wanted_slot_ids`, empty = any).
  Bounded DFS enumerates simple cycles once each (rotated to the smallest node). O(V·d^(L-1)).
* **Validation** (at proposal and again at execution): confirmed, not team bookings, distinct students, exchange
  deadline, rolling-window frequency limit, every participant's timetable/bookings compatible with the slot received,
  nobody receives a slot they already hold, version snapshot unchanged.
* **Consent**: every participant; proposer auto-consents. Reject, proposer **cancel**, automatic **expiry**.
* **Atomic execution**: lock bookings in id order, re-validate, then two-phase update (CAS on version and free seats,
  then move (slot, seat) to the successor's) so unique indexes hold after every statement; history rows,
  notifications, listings deactivated, **competing proposals failed immediately**. Cancelling a booking fails its
  pending proposals at once.

### 3.5 Automatic allocation scheduler
* Config row `scheduler_state` (enabled — default **ON**, paused, `interval_minutes` — default **5**, next/last run).
* Runs in the **background worker**, never the browser. Each cycle: fetch waiting individual + team requests of the
  open round → capacity of open future slots → fairness ranking (lexicographic/numeric with weights, quota, aging) →
  Kuhn admission + MCMF assignment → seats → booking statuses, explanations, history, notifications → next round
  (deadline = now + interval) with unsuccessful requests carried forward.
* **No overlap across instances**: lease acquired with one conditional UPDATE (`lock_until < now`); expired leases are
  taken over. Inside, the round is claimed by CAS; `uq_request_active_booking` makes duplicate bookings from repeated
  runs impossible. Race test: 8 concurrent schedulers → 1 run, 2 bookings, 1 log row.
* Every execution (auto / manual / deadline) is recorded in `allocation_runs`: timestamp, trigger, status
  (success / empty / skipped / failed), pending, allocated, rejected, team results, failures, capacity, duration,
  details, error. Failures roll back completely, reopen the round, raise a deduplicated critical alert and retry after
  one interval (no hot loop). Tested across 9 consecutive cycles incl. empty queues, conflicts, injected failure.
* Admin: ON/OFF, pause/resume, interval, run now, run log with details. OFF = only admin-deadline rounds run.

### 3.6 Admin dashboard
Overview (16 KPIs + open alerts) · Auto allocation · Rounds · Queues & bookings (live fairness queue in exact
allocation order, requests, bookings with cancel, team requests, team bookings, exchanges, **exceptional requests
approve/reject**, attendance with present/no-show) · Alerts · Labs & slots (labs CRUD/deactivate, seat-layout editor,
equipment with maintenance status, single + bulk slot generation, capacity edit, close/reopen) · GPU cluster (devices,
pools, maintenance, all jobs) · Students & teams (activity, fairness history, deactivate, per-student bookings) ·
Policy (39 settings in 6 groups: fairness weights, booking limits, slot duration, cancellation deadline, TeamSync,
FlexiSlot, attendance, GPU) · **Analytics on live data** (utilisation per lab, allocation success per round, Jain's
index, waiting rounds/minutes, cancellations, run statistics, GPU) · Simulator · Audit.
Alerts are raised for failed allocation runs, overbooked slots, capacity > seats, lost GPU runners, offline devices,
failed jobs and worker errors (deduplicated per hour; acknowledging re-arms them).

## 4. Database changes (Alembic `0002`)
New tables: `seats`, `equipment`, `team_bookings`, `gpu_devices`, `training_jobs`, `gpu_allocations`,
`scheduler_state`, `allocation_runs`, `alerts`, `exception_requests`.
New columns: `bookings.seat_id, team_booking_id, presence, checked_in_at`; `labs.active, description`;
`students.active`; `notifications.read_at`; `slot_exchange_requests.expires_at, decided_at`.
New constraints/indexes: `uq_slot_seat_active`, `uq_request_active_booking`, `uq_gpu_device_active` (partial unique),
`uq_seat_label`, `uq_seat_pos`, `uq_equipment_lab_name`, `uq_teambooking_idem`, `uq_job_idem`,
`uq_gpu_node_index`, plus query indexes. Verified: upgrade → `alembic check` (schema == models) → downgrade →
upgrade on **PostgreSQL 16 and SQLite** (batch mode for SQLite FK changes).

## 5. Test results (all run in this environment, final run after the last code change)
| Suite | Result |
|---|---|
| Backend on **PostgreSQL 16 + Redis 7** (incl. 9 multi-threaded row-lock races, repeated 5× without flake) | **104 passed** |
| Backend on SQLite (PG-only races skipped) | 94 passed, 10 skipped |
| Frontend component tests (Vitest) — 6 original + 4 new | **10 passed** |
| Original real-API UI test (`E2E_BASE`, fresh backend) | 1 passed |
| **Playwright E2E** in Google Chrome, 3 students + admin, Nginx → 2 replicas → PostgreSQL, worker + GPU runner | **11 passed**, twice in a row on the same database |
| Alembic upgrade/check/downgrade/upgrade | PostgreSQL + SQLite OK |
| `docker compose config` (incl. `--profile gpu`) | valid |
| Production build (`vite build`) | OK |

Playwright covers: bad password; seat booking + double-booking prevention across two students; fair-queue request
allocated by "Run allocation now" with a seat and explanation; team creation/invites/acceptance; consecutive block
booking + gap rejection; nearby-seat suggestion + booking; team bookings visible to members; direct FlexiSlot exchange
with consent; GPU job training to completion with live progress while another student books; exceptional request
approved by admin; scheduler pause/resume/interval/log; lab + seat layout + equipment + bulk slots; analytics; GPU
cluster; admin cancel → student notified; mobile layout. Screenshots: `e2e/screenshots/`.

## 6. Deployment
Docker (production):
```bash
cp .env.example .env              # set POSTGRES_PASSWORD, JWT_SECRET (32+ chars), ADMIN_EMAIL/PASSWORD
docker compose up --build --scale backend=3
# NVIDIA host: set RUNNER_CPU_SLOTS=0 and add the PyTorch CUDA wheel to backend/requirements.txt, then
docker compose --profile gpu up --build
docker compose exec backend python -m scripts.seed_demo   # optional demo data (DEMO_API_URL=http://localhost:8000/api)
```
Services: db, redis, migrate (one-shot `alembic upgrade head`), backend (scalable), worker, gpu-runner,
[gpu-runner-cuda], frontend, nginx (:8080).

Without Docker (exactly what was verified here):
```bash
cd frontend && npm ci && npm run build && cd ..
DATABASE_URL=postgresql+psycopg2://user:pw@localhost/rts REDIS_URL=redis://localhost:6379/0 scripts/local_stack.sh 2 8080
cd backend && DEMO_API_URL=http://127.0.0.1:8080/api python -m scripts.seed_demo
E2E_BASE=http://127.0.0.1:8080 python -m pytest ../e2e -q      # pip install playwright; uses /usr/bin/google-chrome
scripts/local_stack.sh stop
```

## 7. Known limitations (honest list)
* **Docker images were not built/run here**: Docker Hub is blocked by this sandbox's network allowlist. The Compose
  file validates, and the identical topology (Nginx, 2 replicas, worker, GPU runner, PostgreSQL 16, Redis 7,
  Alembic migrate) was run natively and passed all tests. Run `docker compose up --build` once before the demo.
* **No GPU in this environment**: the CUDA path (nvidia-smi detection, utilisation, PyTorch training on the GPU) is
  implemented but not executed here; all GPU tests ran on labelled CPU execution slots. PyTorch is not in
  `requirements.txt` (large, platform-specific) — add the CUDA wheel for GPU nodes.
* Job isolation uses processes, rlimits and `CUDA_VISIBLE_DEVICES`, not containers/cgroups; GPU memory is not
  enforced. That is why custom commands are disabled by default — it is not a sandbox for untrusted code.
* Row-lock guarantees are verified on PostgreSQL (production). SQLite (dev) has no row locks; unique indexes still
  prevent double seats there.
* Direct seat booking coexists with fairness rounds by design; queue protection keeps seats wanted by waiting round
  requests. Admins can switch direct booking off.
* Slot generation times are UTC; the UI displays local time. Notifications are in-app/SSE only (email hook is a stub).
* Admin lists are capped (200–500 rows) without pagination; load test from the previous version was not repeated.
* Fonts load from Google Fonts; offline, the UI falls back to system fonts.
