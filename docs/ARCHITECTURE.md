# Architecture

## 1. Components (modular monolith, mirrors the HLD)
```mermaid
flowchart TD
  UI[React UI via nginx] --> NG[Nginx LB]
  NG --> B1[FastAPI #1] & B2[FastAPI #2] & B3[FastAPI #3]
  B1 & B2 & B3 --> PG[(PostgreSQL - source of truth)]
  W[Worker: rounds, events, offers, confirmations, retries] --> PG
  B1 & B2 & B3 -. optional pub/sub + rate limit .-> R[(Redis - optional)]
  B1 & B2 & B3 -. SSE polls notifications by id .-> PG
```
| HLD component | Module |
|---|---|
| API gateway / request mgmt | `api.py`, `auth.py` |
| Request queue manager | `scheduling.submit_request` |
| Round & event manager | `scheduling.run_round/handle_event`, `worker.py` |
| Fairness-aware engine | `scheduler_core.py` |
| Allocation & transaction manager | `scheduling._execute_round` |
| Notifications & monitoring | `common.notify`, SSE in `api.py`, audit log, `/health` |
| FlexiSlot | `exchange.py` |
| TeamSync / consecutive bookings | `teams.py` |
| Smart availability (offers, confirmation) | `availability.py` |
| Simulation | `analytics.py` |

## 2. ER diagram
```mermaid
erDiagram
  students ||--|| student_fairness : has
  students ||--o{ booking_requests : submits
  allocation_rounds ||--o{ booking_requests : contains
  booking_requests ||--o{ booking_preferences : ranks
  lab_slots ||--o{ booking_preferences : preferred
  labs ||--o{ lab_slots : offers
  booking_requests ||--o| bookings : yields
  lab_slots ||--o{ bookings : holds
  students ||--o{ bookings : owns
  allocation_rounds ||--o{ allocation_history : records
  booking_requests ||--o| allocation_explanations : explained_by
  students ||--o{ student_availability : unavailable
  bookings ||--o| exchange_listings : listed
  slot_exchange_requests ||--o{ exchange_history : produces
  students ||--o{ notifications : receives
  teams ||--o{ team_members : has
  teams ||--o{ team_booking_requests : submits
  team_booking_requests ||--o{ bookings : yields
  booking_requests ||--o{ waitlist_entries : offered
  lab_slots ||--o{ waitlist_entries : held_by
```
Safety constraints: partial unique index `(student_id, slot_id) WHERE status='confirmed'`;
`unique(student_id, round_id)` and `unique(student_id, idempotency_key)` on requests;
`unique(round_id, request_id)` on allocation_history; `unique(event_key)` on bookings; `unique(key)` on events.
Capacity is enforced by locking the slot row and counting confirmed bookings inside the allocating transaction.
Nothing is deleted: cancellations are status changes; history tables are append-only.

## 3. Fairness policy (HLD preserved)
Default **lexicographic** key: (missed previous round desc, consecutive failures desc,
[already allocated in fairness window last], reproducible lottery). Lottery = SHA-256(seed:round:student).
Alternative **numeric** `P = 100U + 10W + 5A` (set `ranking_policy=numeric`).
Difference: lexicographic never lets a large W/A offset a missed previous round; numeric allows a student with
many historic failures to overtake one who just missed (e.g. P=135 vs 110). Lexicographic is simpler to explain
and is the HLD's primary policy, so it is the default.

Interpretation choices (flagged because the HLD is ambiguous): "already received an allocation" is evaluated
over the configurable `fairness_window_rounds` (0 = all history); first-time = no allocation in that window;
quota = ceil(quota x free capacity); only unsuccessful requests carry forward automatically. The HLD's waiting-time
aging factor is an OPTIONAL protection tier (`aging_threshold_rounds`, default 0 = off so the default stays the HLD's pure lexicographic order):
students with >= N consecutive failures rank above everyone else (numeric policy: +50). Arrival order only feeds the FCFS baseline.
Fairness is updated only for students who participated, so skipping a round neither penalises nor rewards.

## 4. Allocation algorithm
1. Constraint filter per (student, slot): duration, equipment subset, interval overlap with timetable and existing bookings - O(log n) each via `IntervalIndex`.
2. Rank candidates (O(n log n)).
3. Admit in rank order: first-time quota phase, then general phase. A candidate is admitted iff the admitted set stays
   matchable to slot capacities (capacity-aware Kuhn augmenting path, O(V.E) per insertion). Admissible sets form a
   transversal matroid, so greedy-by-priority is optimal and **a lower-ranked student can never displace a higher-ranked one**.
4. Among admitted students, Min-Cost Max-Flow (SPFA successive shortest paths, cost = -preference score) picks the
   assignment with maximum total preference satisfaction. Preferences therefore only choose *which* slot, never *who* wins.
Score for k-th choice = max(10, 100 - 10(k-1)); `accept_any` slots score 1.

## 5. Reliability
- Round claim: `UPDATE ... WHERE status='open' OR (processing AND lease expired)`; one winner. Results, history,
  fairness, bookings, notifications and `status='completed'` commit in ONE transaction => crash = nothing happened; lease expiry lets another worker retry.
- Cancellation: CAS `UPDATE bookings ... WHERE status='confirmed'` (double cancel impossible), outbox `events` row with unique key, handler claims with CAS and is replay-safe.
- Notifications are rows written with the state change; delivery retried by worker with exponential backoff, failure never touches bookings.
- SSE reads `notifications` ordered by id; `Last-Event-ID` resumes on any replica; heartbeat every ~10 s; nginx buffering disabled.
- Redis (optional, fail-open, `cache.py`): a commit hook publishes new notification ids to `notif:<student>`; SSE connections wait on that channel instead of sleeping, giving ~11 ms delivery vs ~1.3 s median when polling (measured). Auth endpoints are rate limited with a Redis counter. A dead Redis is retried every 5 s and never raises; PostgreSQL remains the only source of truth.
- Schema is managed by Alembic (`migrations/`); compose runs a one-shot `migrate` service before replicas start.

## 6. FlexiSlot
Direct swap = 2-cycle, circular exchange = k-cycle. Listings form a directed graph (edge i->j: owner i accepts the slot of j).
`find_cycles` = bounded DFS, each simple cycle reported once (O(V.d^(L-1))). Execution (single transaction):
lock bookings in id order, re-validate (confirmed, version snapshot unchanged, deadline, frequency limit, per-participant
timetable/equipment/duration, no duplicates), CAS-update versions, rotate slot ids, write history. Any failed check marks the
exchange `failed` and changes no booking. Exchanges write no `allocation_history`, so they are not extra allocation opportunities.

## 7. TeamSync, offers and confirmation (implemented)
**Team fairness policy (anti-bypass).** A team request is ONE entity ranked in the same order as individuals.
Its priority = that of its **best-served member** (lowest priority), so joining a team can never improve anyone's priority;
the first-time quota applies only if **all** members are first-timers; on success every member is credited an allocation, on failure every
member is charged a failure (individual histories stay complete); membership is frozen while a request waits; a member cannot also queue individually
in the same round. Admission: a block (k adjacent slots in one lab, one seat per member in each) is accepted only if all earlier-admitted individuals stay
matchable (matroid argument as in section 4), otherwise the request stays waiting, never partial.
**Offers.** With `offer_window_minutes>0` a released seat goes to the top-ranked eligible waiting student as a time-boxed offer; a pending offer
holds the seat (capacity = total - confirmed - pending offers). Decline/expiry emits a new release event excluding students already offered in that chain.
`auto_accept` students are granted immediately.
**Attendance confirmation.** Time-driven state machine none -> requested -> at_risk -> released. Release happens only if `release_unconfirmed` is on and the
grace period passed; notification failure never changes booking state. Released seats flow to the waitlist through the same event path.
**Partial teams (admin opt-in).** With `allow_partial_team_allocation` the largest seat count that fits is granted, to the highest-priority members first; the others are charged a failure like any unsuccessful participant and stay eligible individually. Default remains strictly all-or-nothing.

## 8. Simulation results (real run, `python -m scripts.simulate 1`)
80 students, 10 rounds, 10 slots x 2 seats/round, 60% participation, 3 preferences, quota 0.2, seed 1.
```
policy              success  avg_wait  avg_unsucc  first_time_succ  pref_sat  util   jain
fcfs                 0.309    1.265     5.588        0.323          0.947   1.000  0.767
priority_only        0.316    1.745     5.412        0.500          0.949   1.000  0.933
first_time_quota     0.312    1.755     5.500        0.513          0.948   1.000  0.940
preference_only      0.309    1.205     5.588        0.333          0.995   1.000  0.746
combined             0.315    1.745     5.425        0.516          0.942   1.000  0.933
```
Reading: fairness-aware policies raise Jain's index from ~0.77 to ~0.93 and first-time success from ~0.32 to ~0.5 at essentially
equal utilisation; preference-only maximises satisfaction but is the least fair. The synthetic model is simplistic (static slot popularity,
fixed participation); treat it as a demonstration, not an institutional forecast. Average wait for allocated requests rises under
fairness policies because long-waiting students are eventually served rather than starved.

## 9. Load test (real run; read the caveat)
Environment: Linux sandbox, **1 vCPU**, 4 GB RAM; PostgreSQL 16, Nginx (round-robin), uvicorn (1 worker per replica), Locust 2.47, all on the same machine.
Workload (`loadtest/locustfile.py`): 40 concurrent users, ramp 10/s, 30 s; each registers (PBKDF2, CPU heavy), browses slots, submits idempotent requests, lists its requests. 40 slots x 5 seats.
| replicas | requests | failures | req/s | avg ms | p50 ms | p95 ms | p99 ms |
|---|---|---|---|---|---|---|---|
| 1 | 580 | 0 | 19.2 | 908 | 880 | 2200 | 2600 |
| 3 | 563 | 0 | 18.8 | 973 | 930 | 2100 | 3000 |
Measured on the build before Redis/aging/React were added. Interpretation: zero errors with both topologies and requests were correctly spread through Nginx, but throughput did **not** improve because all processes share one CPU core
(the work is CPU-bound). This run proves the multi-instance deployment works functionally; it does **not** show horizontal speed-up. Repeat `loadtest/run_local.sh 1|3 <users> <secs>`
on a multi-core host. Not measured: DB lock contention, per-process resource use, exchange/SSE load.
