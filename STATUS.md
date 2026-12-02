# Status

"Done" = implemented AND exercised by automated tests that pass. Nothing marked done is a mock.

## Verification matrix (all actually run)
| Check | Result |
|---|---|
| Backend tests on PostgreSQL 16 + real Redis (previous run; not repeated in this environment) | **51 passed** (includes 3 multi-threaded lock races) |
| Backend tests on SQLite (current re-run) | **47 passed, 4 skipped** |
| Alembic: upgrade, `alembic check` (schema == models), downgrade, upgrade | passed on PostgreSQL |
| Frontend component tests (previous verification; before UI redesign) | 6 passed |
| **Frontend end-to-end**: previously exercised against the real API (register, rank, submit, run round, see booking, read explanation) | 1 passed (pre-redesign) |
| React production build (pre-redesign bundle) | OK (`frontend/dist` included; UI source has since been redesigned and needs rebuild) |
| Live-update latency measured | **~11 ms with Redis vs ~1.3 s without** (DB poll) |
| Load test, Nginx round-robin, 1 vs 3 replicas, PostgreSQL | 0 errors, ~19 req/s each (see caveat below) |

## Current verification note

The backend test suite was re-run in the current environment: **47 passed, 4 skipped**. The demo seeder was smoke-tested against a fresh temporary SQLite-backed API and created 4 demo labs, 16 single-capacity future slots and an open round. Frontend dependencies could not be installed here because npm registry access timed out, so the redesigned frontend has not been run in Vitest or rebuilt into `frontend/dist` in this environment. Run `npm ci && npm test && npm run build` from `frontend/` before treating the UI changes as verified. Docker Compose also remains unexecuted here because Docker is unavailable.

## Implemented
**Original HLD** - lexicographic fairness (default) and numeric `P_i` (alternative), first-time quota, reproducible lottery, request queue,
idempotency, rounds + worker recovery, cancellation events -> fairness-ranked reallocation, outbox notifications with retries, SSE, audit,
PostgreSQL as source of truth, Redis optional, optional **waiting-time aging** protection tier (policy `aging_threshold_rounds`, off by default).
**Optimization** - matroid-greedy bipartite matching + Min-Cost Max-Flow; constraint filtering (equipment, duration, timetable); recommendations.
**FlexiSlot** - direct and circular exchanges (cycle detection), consent, version checks, deadlines, frequency limits.
**TeamSync** - teams, invitations, size limit, membership freeze, all-or-nothing group requests, multi-seat, consecutive-slot blocks,
team cancel, member removal, anti-bypass fairness policy, **admin opt-in partial allocation** (`allow_partial_team_allocation`).
**Smart availability** - offers with acceptance window (seat held), decline/expiry cascade, auto-accept, attendance confirmation with
at-risk/grace and policy-gated release.
**Simulator** - 5 policies, all requested metrics + Jain's index, reproducible, charts in the admin UI.
**Redis (optional, fail-open)** - pub/sub wake-ups for SSE, auth rate limiting; app verified with Redis up, disabled and dead.
**Migrations** - Alembic initial schema; compose runs a one-shot `migrate` service so replicas never race.
**Frontend** - React 18 + Vite + Tailwind. Student: lab discovery & slots, ranked request, alternatives, requests + explanations, bookings/history,
offers + auto-accept, teams, timetable (+CSV), exchange marketplace (+consent), notifications with live SSE. Admin: system monitoring, labs/slots
(+close), rounds, policy editor, queue/bookings/team/exchange monitors, simulator charts, audit log.
**Deployment** - Docker Compose: db, redis, migrate, backend (scalable), worker, frontend, nginx LB; health checks; JSON logs; graceful shutdown.

## Known limitations (read before relying on this)
- **No real-browser QA** is available here. The previous UI had jsdom tests, a real-API E2E run and a build, but the current redesign has not yet been rebuilt or browser-checked.
- **Docker/Compose files were never executed** (no Docker in my sandbox). Compose YAML parses and `nginx -t` passes; the same topology
  (Nginx -> N uvicorn -> PostgreSQL) was run without Docker for the load test.
- **Load-test scaling is inconclusive**: 1 vCPU sandbox, so 3 replicas cannot be faster. It was measured on the build *before* Redis/aging/React
  were added. Repeat `loadtest/run_local.sh` on a multi-core host. DB-contention and resource-utilisation metrics were not collected, and
  exchange/SSE load at scale was not load-tested.
- Only the 3 PostgreSQL race tests exercise true row-lock contention; other concurrency tests use SQLite compare-and-set / unique constraints.
- Notifications are in-app only (the worker's `deliver()` hook is a stub for email/push). No password reset or email verification. JWT is stateless
  (logout = client discards it). Change `JWT_SECRET` / admin credentials before any real use.
- Partial team allocation: members who get no seat are charged a failure and must queue individually; they are not auto-carried as a team.
- Team replacement = the new member joins without inheriting a removed member's seat.
- Exchange listing UI always means "any compatible slot"; the API also accepts `wanted_slot_ids` but the UI has no picker for it.
- Institute-calendar integration (optional in the spec) is not implemented. Admin list endpoints are capped (200-500 rows) with no pagination.
- Synthetic simulator model is simple (static slot popularity, fixed participation): a demonstration, not an institutional forecast.
