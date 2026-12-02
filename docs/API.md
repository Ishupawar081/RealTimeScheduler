# API reference

Generated from the running service's OpenAPI spec (`docs/openapi.json`; interactive docs at `/docs`).
All routes except `/api/auth/register` and `/api/auth/login` require `Authorization: Bearer <token>`; `/api/admin/*` requires the admin role.
Errors are JSON `{"detail": "..."}` with 400 (invalid), 403 (forbidden), 404 (not found), 409 (conflict: full, taken, limit, locked) or 422 (validation).
`Idempotency-Key` header is honoured by request, team-request, TeamSync booking and GPU job submission.

## admin: alerts

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/alerts |  | include_acknowledged |  |
| POST | /api/admin/alerts/{aid}/ack |  |  |  |
| POST | /api/admin/alerts/ack-all |  |  |  |

## admin: analytics

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/analytics |  | days |  |

## admin: attendance

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/attendance |  | day |  |

## admin: audit

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/audit |  | limit |  |

## admin: bookings

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/bookings |  | status |  |
| POST | /api/admin/bookings/{bid}/cancel |  |  |  |
| POST | /api/admin/bookings/{bid}/presence | presence |  |  |

## admin: equipment

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| PUT | /api/admin/equipment/{eid} | name, quantity, status |  |  |
| DELETE | /api/admin/equipment/{eid} |  |  |  |

## admin: exceptions

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/exceptions |  | status |  |
| POST | /api/admin/exceptions/{xid}/decide | approve, note |  |  |

## admin: exchanges

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/exchanges |  |  |  |

## admin: gpu

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/gpu/devices |  |  |  |
| PATCH | /api/admin/gpu/devices/{did} | pool, status, lab_id, name |  |  |
| GET | /api/admin/gpu/jobs |  | status |  |

## admin: labs

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| POST | /api/admin/labs | name, location, equipment, seats |  |  |
| PATCH | /api/admin/labs/{lab_id} | name, location, description, active, equipment |  |  |
| DELETE | /api/admin/labs/{lab_id} |  |  |  |
| POST | /api/admin/labs/{lab_id}/seats/grid | rows, cols, aisle_after, gpu_cols |  |  |
| GET | /api/admin/labs/{lab_id}/seats |  |  |  |
| GET | /api/admin/labs/{lab_id}/equipment |  |  |  |
| POST | /api/admin/labs/{lab_id}/equipment | name, quantity, status |  |  |

## admin: policy

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/policy |  |  |  |
| PUT | /api/admin/policy | ranking_policy, first_time_quota, fairness_window_rounds, round_interval_minutes, lottery_seed, exchange_deadline_hours, exchange_max_per_student, exchange_max_cycle_len, team_max_size, allow_partial_team_allocation, aging_threshold_rounds, offer_window_minutes, confirmation_enabled, confirmation_lead_hours, confirmation_window_hours, grace_minutes, release_unconfirmed |  |  |

## admin: requests

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/requests |  | status |  |

## admin: rounds

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| POST | /api/admin/rounds | deadline |  |  |
| GET | /api/admin/rounds |  |  |  |
| POST | /api/admin/rounds/{round_id}/run |  |  | 'Run now' goes through the same locked, logged path as the automatic scheduler. |

## admin: scheduler

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/scheduler |  |  |  |
| PUT | /api/admin/scheduler | enabled, paused, interval_minutes |  |  |
| POST | /api/admin/scheduler/run |  |  |  |
| GET | /api/admin/scheduler/runs |  | limit |  |

## admin: seats

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| PATCH | /api/admin/seats/{seat_id} | status, label, has_gpu |  |  |

## admin: simulations

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| POST | /api/admin/simulations | n_students, n_rounds, slots_per_round, cap_per_slot, participation, prefs_k, seed, quota, ranking, aging |  |  |
| GET | /api/admin/simulations |  |  |  |

## admin: slots

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| POST | /api/admin/slots | lab_id, start, end, capacity |  |  |
| GET | /api/admin/slots |  |  |  |
| POST | /api/admin/slots/{slot_id}/close |  |  |  |
| POST | /api/admin/slots/bulk | lab_id, date_from, date_to, day_start, day_end, duration_minutes, capacity, weekdays |  |  |
| PATCH | /api/admin/slots/{slot_id} | capacity, status |  |  |

## admin: stats

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/stats |  |  |  |

## admin: students

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/students |  |  |  |
| PATCH | /api/admin/students/{sid} | active, role |  |  |
| GET | /api/admin/students/{sid}/bookings |  |  |  |

## admin: team-bookings

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| POST | /api/admin/team-bookings/{tbid}/cancel |  |  |  |
| GET | /api/admin/team-bookings |  |  |  |

## admin: team-requests

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/team-requests |  |  |  |

## admin: teams

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/teams |  |  |  |

## admin: waitlist

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/admin/waitlist |  |  | The live fairness queue of the open round, in the exact order allocation would use, plus held offers. |

## auth

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| POST | /api/auth/register | email, name, password, dept |  |  |
| POST | /api/auth/login | email, password |  |  |
| POST | /api/auth/logout |  |  |  |
| GET | /api/auth/me |  |  |  |

## bookings

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/bookings/mine |  |  |  |
| POST | /api/bookings/{bid}/cancel |  |  |  |
| POST | /api/bookings/{bid}/confirm |  |  |  |
| POST | /api/bookings/seat | slot_id, seat_id |  |  |
| POST | /api/bookings/{bid}/checkin |  |  |  |

## events

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/events/stream |  | last-event-id | SSE backed by PostgreSQL (notifications.id = event id), so ANY replica can serve ANY client and |

## exceptions

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| POST | /api/exceptions | slot_id, seat_id, reason |  |  |
| GET | /api/exceptions/mine |  |  |  |
| POST | /api/exceptions/{xid}/cancel |  |  |  |

## exchange

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| POST | /api/exchange/listings | booking_id, wanted_slot_ids |  |  |
| GET | /api/exchange/listings |  |  |  |
| DELETE | /api/exchange/listings/{booking_id} |  |  |  |
| GET | /api/exchange/listings/mine |  |  |  |
| POST | /api/exchange/request | my_booking_id, target_booking_id |  |  |
| GET | /api/exchange/cycles |  |  |  |
| POST | /api/exchange/cycles/propose | booking_ids |  |  |
| POST | /api/exchange/{eid}/consent |  |  |  |
| POST | /api/exchange/{eid}/reject |  |  |  |
| POST | /api/exchange/{eid}/cancel |  |  |  |
| GET | /api/exchange/mine |  |  | Every exchange (any status) that involves one of my bookings: the full proposal history. |
| GET | /api/exchange/pending |  |  | Pending proposals that involve one of MY bookings (so the UI can offer consent / reject). |
| GET | /api/exchange/history |  |  |  |

## fairness

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/fairness/me |  |  |  |

## gpu

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/gpu/templates |  |  |  |
| POST | /api/gpu/jobs | name, template, params, gpus, memory_mb, max_runtime_minutes, command | idempotency-key |  |
| GET | /api/gpu/jobs/mine |  |  |  |
| GET | /api/gpu/jobs/{jid} |  |  |  |
| POST | /api/gpu/jobs/{jid}/cancel |  |  |  |
| GET | /api/gpu/cluster |  |  |  |

## labs

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/labs |  |  |  |
| GET | /api/labs/{lab_id} |  |  |  |

## me

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| PUT | /api/me/auto-accept | enabled |  |  |

## notifications

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/notifications |  | after_id |  |
| GET | /api/notifications/unread |  |  |  |
| POST | /api/notifications/read-all |  |  |  |

## offers

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/offers |  |  |  |
| POST | /api/offers/{oid}/accept |  |  |  |
| POST | /api/offers/{oid}/decline |  |  |  |

## requests

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| POST | /api/requests | preferences, min_duration_minutes, required_equipment, accept_any | idempotency-key |  |
| GET | /api/requests/mine |  |  |  |
| POST | /api/requests/{rid}/withdraw |  |  |  |
| GET | /api/requests/{rid}/explanation |  |  |  |

## rounds

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/rounds/current |  |  |  |

## slots

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/slots |  | lab_id |  |
| GET | /api/slots/{slot_id}/alternatives |  |  |  |
| GET | /api/slots/{slot_id}/seats |  |  |  |

## system

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /health |  |  |  |

## teams

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| POST | /api/teams | name |  |  |
| GET | /api/teams/mine |  |  |  |
| POST | /api/teams/{tid}/invite | email |  |  |
| POST | /api/teams/{tid}/accept |  |  |  |
| POST | /api/teams/{tid}/decline |  |  |  |
| POST | /api/teams/{tid}/remove | student_id |  |  |
| POST | /api/teams/{tid}/requests | start_slot_ids, consecutive_slots, required_equipment | idempotency-key |  |
| POST | /api/teams/requests/{trid}/withdraw |  |  |  |
| POST | /api/teams/requests/{trid}/cancel |  |  |  |
| GET | /api/teams/requests/mine |  |  |  |
| POST | /api/teams/{tid}/book/consecutive | slot_ids, start_slot_id, count | idempotency-key |  |
| GET | /api/teams/{tid}/nearby/preview |  | slot_id, allow_nearby |  |
| POST | /api/teams/{tid}/book/nearby | slot_id, seat_ids, allow_nearby | idempotency-key |  |
| GET | /api/teams/bookings/mine |  |  |  |
| POST | /api/teams/bookings/{tbid}/cancel |  |  |  |
| GET | /api/teams/{tid}/members |  |  |  |

## timetable

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/timetable |  |  |  |
| POST | /api/timetable | start, end, title |  |  |
| POST | /api/timetable/csv | csv |  |  |
| DELETE | /api/timetable/{aid} |  |  |  |

## waitlist

| Method | Path | JSON body fields | Query / header | Notes |
|---|---|---|---|---|
| GET | /api/waitlist/position |  |  |  |
