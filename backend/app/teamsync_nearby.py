"""TeamSync variant 2 - NEARBY PHYSICAL SEATS in one lab at one time slot, booked instantly and atomically.

The leader picks a slot; the system finds a connected group of free seats (one per member) with
seat_groups.find_group (adjacency graph over seat coordinates + BFS components + compact best-first growth),
or validates seats the leader hand-picked on the seat map. Optional fallback mode "nearby" accepts seats that are
close (max pairwise distance <= policy team_nearby_max_distance) but not touching.

The free-seat set is computed AFTER the slot row is locked, so the group is chosen against the committed state and
cannot be stolen half-way; the partial unique index on (slot_id, seat_id) is the final guard. All-or-nothing.
"""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from .common import DomainError, audit, get_policy, notify
from .models import Booking, Seat, TeamBooking, utcnow
from .seat_groups import find_group, validate_group
from .seats import (active_seat_count, check_booking_limits, free_seats, lock_slots, queue_reserved,
                    validate_student_slot)
from .teams import _leader, active_members


def suggest(db, slot, n, allow_nearby=False):
    pol = get_policy(db)
    free = [(s.id, s.row, s.col) for s in free_seats(db, slot)]
    return find_group(free, n, pol["team_seat_adjacency"],
                      pol["team_nearby_max_distance"] if allow_nearby else None)


def preview(db, leader, team_id, slot_id, allow_nearby=False):
    """Read-only: what the algorithm would pick right now (used by the UI to highlight seats)."""
    _leader(db, leader, team_id)
    from .models import LabSlot
    slot = db.get(LabSlot, slot_id)
    if not slot:
        raise DomainError("slot not found", 404)
    members = active_members(db, team_id)
    res = suggest(db, slot, len(members), allow_nearby)
    labels = dict(db.execute(select(Seat.id, Seat.label).where(Seat.lab_id == slot.lab_id)).all())
    return {"team_size": len(members), "seat_ids": res["ids"], "labels": [labels[i] for i in res["ids"] or []],
            "mode": res["mode"], "largest_free_group": res["largest_component"]}


def book_nearby(db, leader, team_id, slot_id, seat_ids=None, allow_nearby=False, idem_key=None, now=None):
    now = now or utcnow()
    _leader(db, leader, team_id)
    if idem_key:
        prev = db.scalar(select(TeamBooking).where(TeamBooking.team_id == team_id,
                                                   TeamBooking.idempotency_key == idem_key))
        if prev:
            return prev, False
    pol = get_policy(db)
    if not pol["direct_booking_enabled"]:
        raise DomainError("direct booking is disabled by the administrator", 409)
    slot = lock_slots(db, [slot_id]).get(slot_id)
    if not slot:
        raise DomainError("slot not found", 404)
    if active_seat_count(db, slot.lab_id) == 0:
        raise DomainError("this lab has no physical seat layout; ask the administrator to add one", 409)
    members = active_members(db, team_id)
    for m in members:
        try:
            validate_student_slot(db, m, slot, now)
        except DomainError as e:
            raise DomainError(f"member #{m}: {e.message}", 409)
        check_booking_limits(db, m, [slot], now)
    from .scheduling import remaining_capacity
    bookable = remaining_capacity(db, [slot.id])[slot.id] - (
        queue_reserved(db, slot.id) if pol["direct_booking_respect_queue"] else 0)
    if bookable < len(members):
        raise DomainError(f"only {max(bookable, 0)} bookable seat(s) left; the team needs {len(members)}", 409)
    free = [(s.id, s.row, s.col) for s in free_seats(db, slot)]
    max_d = pol["team_nearby_max_distance"] if allow_nearby else None
    if seat_ids:
        if len(seat_ids) != len(members):
            raise DomainError(f"pick exactly {len(members)} seats (one per member)")
        try:
            mode = validate_group(list(seat_ids), free, pol["team_seat_adjacency"], max_d)
        except ValueError as e:
            raise DomainError(str(e), 409)
        chosen = list(seat_ids)
    else:
        res = find_group(free, len(members), pol["team_seat_adjacency"], max_d)
        if not res["ids"]:
            raise DomainError(f"no group of {len(members)} adjacent free seats; the largest free group has "
                              f"{res['largest_component']} seat(s)"
                              + ("" if allow_nearby else " (enable 'nearby' to accept seats that are close but not touching)"),
                              409)
        chosen, mode = res["ids"], res["mode"]
    labels = dict(db.execute(select(Seat.id, Seat.label).where(Seat.id.in_(chosen))).all())
    tb = TeamBooking(team_id=team_id, kind="nearby", lab_id=slot.lab_id, slot_ids=[slot.id], created_by=leader.id,
                     idempotency_key=idem_key,
                     detail={"members": members, "mode": mode,
                             "assignment": {str(m): {"seat_id": s, "label": labels[s]} for m, s in zip(members, chosen)}})
    db.add(tb)
    try:
        with db.begin_nested():
            db.flush()
            for m, s in zip(members, chosen):
                db.add(Booking(student_id=m, slot_id=slot.id, seat_id=s, source="team_nearby", team_booking_id=tb.id))
            db.flush()
    except IntegrityError:
        raise DomainError("one of the seats was taken concurrently; nothing was booked, please retry", 409)
    for m, s in zip(members, chosen):
        notify(db, m, "team_booking_confirmed",
               f"Team seats confirmed for {slot.start_time:%d %b %H:%M} UTC: you are in seat {labels[s]} "
               f"({', '.join(labels[x] for x in chosen)}).", team_booking_id=tb.id)
    audit(db, leader.id, "teamsync.nearby", "team_booking", tb.id, slot=slot.id, seats=chosen, mode=mode)
    return tb, True
