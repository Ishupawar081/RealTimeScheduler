# Status (v2)

"Done" = implemented AND exercised by automated tests or a real-browser run that passed in this environment.
Full details, algorithms and the audit list: [docs/IMPLEMENTATION_REPORT.md](docs/IMPLEMENTATION_REPORT.md).

| Check (final run) | Result |
|---|---|
| Backend on PostgreSQL 16 + Redis 7 (incl. 9 multi-threaded row-lock races, 5× repeated) | 104 passed |
| Backend on SQLite | 94 passed, 10 skipped (PostgreSQL-only races) |
| Frontend component tests | 10 passed |
| Original real-API UI test | 1 passed |
| Playwright E2E, Chrome, 3 students + admin, Nginx → 2 replicas → PostgreSQL + worker + GPU runner | 11 passed (twice, same DB) |
| Alembic upgrade / check / downgrade / upgrade | PostgreSQL 16 and SQLite OK |
| `docker compose config` | valid |

## Implemented
Physical seat booking (seat maps, double-booking prevention) · TeamSync consecutive slots (atomic) · TeamSync nearby
seats (adjacency graph + BFS) · background GPU training (queue, fair share, device locking, isolation, monitoring,
recovery) · FlexiSlot direct + circular exchanges (consent, cancel, expiry, atomic seat-aware execution, history) ·
automatic allocation scheduler (5-min default, ON/OFF, pause, interval, run now, DB lease, run log, alerts) · admin
management of labs/seats/equipment/slots/GPUs/students/teams/bookings/waitlists/exceptions/attendance/policy ·
live analytics (utilisation, success, Jain, waiting, cancellations) · all pre-existing features retained.

## Known limitations
See section 7 of the implementation report. Most important: Docker images could not be pulled in this sandbox (Compose
validated, identical topology run natively), and no GPU was available (CUDA path implemented, not executed here; CPU
execution slots used and labelled as such).
