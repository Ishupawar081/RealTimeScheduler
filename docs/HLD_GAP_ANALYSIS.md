# RealTimeScheduler — HLD preservation and implementation gap analysis

This project keeps the original 4-page HLD as its baseline. The HLD describes a student/admin portal, request/API entry, request queue, round/event manager, fairness-aware scheduler, allocation/transaction manager, PostgreSQL, optional Redis, notifications/monitoring, and the three workflows: allocation rounds, cancellation reallocation, and live status.


## Original HLD — retained

| HLD responsibility | Current implementation | Preservation status |
|---|---|---|
| Student portal / admin dashboard | Role-based React pages | Retained; interface redesigned |
| API gateway / request management | FastAPI router, validation, auth | Retained |
| Request queue | Persistent booking requests with statuses and idempotency | Retained |
| Round / event manager | Round lifecycle, durable events, worker recovery | Retained |
| Fairness-aware engine | Lexicographic ranking, first-time quota, optional numeric policy | Retained; lexicographic default |
| Allocation/transaction manager | Transactional allocation and conflict guards | Retained |
| PostgreSQL source of truth | SQLAlchemy models, constraints and Alembic schema | Retained |
| Optional Redis | Fail-open pub/sub wake-ups and auth throttling | Retained; non-authoritative |
| Notification/monitoring | In-app notifications, SSE, health and audit | Retained |
| Cancellation | Cancellation events followed by fairness-ranked reallocation | Retained |


## Extended master specification — current implementation coverage

| Capability | State | Important limitation / note |
|---|---|---|
| Ranked preferences + constraint filtering | Implemented | UI selection is by slot ID; richer preference editor could improve demo |
| Bipartite matching + Min-Cost Max-Flow | Implemented | Matching algorithm documented; test suite should be rerun after any algorithm changes |
| Alternative recommendations | Implemented | Deterministic recommendation logic |
| FlexiSlot direct exchange | Implemented | Marketplace UI currently offers any compatible slot, not a custom wanted-slot selection |
| FlexiSlot circular exchange | Implemented | Consent required; atomic execution and graph-cycle detection |
| TeamSync | Implemented | Partial allocation is opt-in; unallocated members are handled individually |
| Dynamic waitlist offers | Implemented | Worker and offer acceptance/expiry workflow |
| Attendance confirmation / at-risk | Implemented | Release is policy-gated; no-show release is not enabled by default |
| Timetable conflict detection + CSV | Implemented | Institute calendar synchronization is not implemented |
| Multi-seat and consecutive team requests | Implemented | Team fairness is treated as a coordinated request |
| Fairness simulator | Implemented | Synthetic workload; not an institutional forecast |
| Explainable allocation | Implemented | Explanations are shown per request; avoid exposing other students' private records |
| SSE / live status | Implemented | Redis wakes listeners faster; polling fallback remains |
| Horizontal backend scale / Nginx | Implemented in deployment configuration | Docker Compose not executed in the current environment |
| Load testing | Script included | Prior measurements were on a constrained single-vCPU sandbox; scaling results are inconclusive and should be re-run on a multi-core host |
| Email/push delivery | Not implemented | Notifications are in-app; worker delivery hook is a stub |
| Password reset / email verification | Not implemented | Authentication supports registration/login but no email workflow |
| Admin/student list pagination | Not implemented | API lists are bounded; larger datasets need pagination/filtering |
| Institute calendar integration | Not implemented | Optional integration requires an authorized source/API |
| Frontend visual/browser QA | Pending | UI source was refreshed; dependency installation timed out in this environment, so Vitest/build/browser checks remain pending |


## UI changes in this update

- Replaced the flat tab strip with a role-aware left navigation grouped by student/admin workflow.
- Added workspace role/profile area, live-update badge, contextual page title and descriptions, responsive mobile navigation, and clearer page spacing.
- Redesigned the sign-in/register landing screen and shared buttons, cards, fields, tables and badges.
- Preserved the same React feature pages and API calls; this is a presentation/navigation refactor rather than a scheduling algorithm rewrite.
- Added a repeatable demo seeder and a walkthrough for both student and admin workflows.


## Remaining recommended implementation order

1. Install frontend dependencies and run tests/build; then perform browser QA on desktop and mobile breakpoints.
2. Add an admin/student seeded-demo toggle or richer demo dataset generation if a scripted presentation is desired.
3. Add custom target-slot selection in FlexiSlot listing (the backend already accepts desired slot IDs).
4. Add pagination/filtering to large admin lists.
5. Add an outbox-based email adapter with retry/dead-letter policy (keep notification failure isolated from booking commits).
6. Consider calendar export/integration only when a reliable, authorized calendar source is available.
7. Re-run load tests on a multi-core host and capture actual p95/p99, DB contention and CPU/memory measurements.
