"""TeamSync variant 1 - CONSECUTIVE TIME SLOTS, booked instantly and atomically.

A team leader picks a lab and either an explicit ordered list of slots or a start slot + count. Every member gets a
seat in EVERY slot of the block, or nothing is written at all.

Validation (all inside one transaction, slots row-locked in ascending id order => no deadlocks, no lost updates):
  * 1..6 slots, same lab, each open and in the future, back-to-back with no gap (slot[i].end == slot[i+1].start);
  * every member: no timetable/booking overlap with any slot, not already in any slot, within booking limits;
  * every slot: remaining capacity >= team size (minus seats protected for the fairness queue).
Seats: if the lab has a physical layout, the algorithm first looks for seats free in ALL slots of the block so each
member keeps the same seat for the whole session (intersection of per-slot free sets); otherwise it assigns per slot.
The round-based team request (teams.submit_team_request) is the queued alternative of this same variant.
"""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from .common import DomainError, audit, get_policy, notify
from .models import Booking, LabSlot, TeamBooking, utcnow
from .seats import (active_seat_count, check_booking_limits, free_seats, lock_slots, queue_reserved,
                    validate_student_slot)
from .teams import _leader, active_members

MAX_BLOCK = 6


def resolve_block(db, slot_ids=None, start_slot_id=None, count=None) -> list[LabSlot]:
    """Returns the ordered slots of the block or raises with the precise reason."""
    if slot_ids:
        if len(set(slot_ids)) != len(slot_ids):
            raise DomainError("a slot appears twice")
        rows = {s.id: s for s in db.scalars(select(LabSlot).where(LabSlot.id.in_(slot_ids)))}
        if len(rows) != len(slot_ids):
            raise DomainError("unknown slot", 404)
        block = sorted(rows.values(), key=lambda s: s.start_time)
    else:
        if not start_slot_id or not count:
            raise DomainError("give slot_ids, or start_slot_id and count")
        first = db.get(LabSlot, start_slot_id)
        if not first:
            raise DomainError("unknown slot", 404)
        block = [first]
        while len(block) < count:
            nxt = db.scalar(select(LabSlot).where(LabSlot.lab_id == first.lab_id,
                                                  LabSlot.start_time == block[-1].end_time))
            if nxt is None:
                raise DomainError(f"no slot starts right after {block[-1].end_time:%d %b %H:%M} in this lab "
                                  f"(only {len(block)} consecutive slot(s) available)", 409)
            block.append(nxt)
    if not 1 <= len(block) <= MAX_BLOCK:
        raise DomainError(f"a block has 1..{MAX_BLOCK} slots")
    if len({s.lab_id for s in block}) != 1:
        raise DomainError("all slots of a block must be in the same lab")
    for a, b in zip(block, block[1:]):
        if a.end_time != b.start_time:
            raise DomainError(f"gap between {a.end_time:%H:%M} and {b.start_time:%H:%M}: slots must be consecutive")
    return block


def plan_seats(db, block, n_members):
    """Returns ({slot_id: [seat ids for member 0..n-1]}, continuity flag). Assumes slots are locked."""
    if active_seat_count(db, block[0].lab_id) == 0:
        return {s.id: [None] * n_members for s in block}, True
    per_slot = {s.id: free_seats(db, s) for s in block}
    common = None
    for s in block:
        ids = [x.id for x in per_slot[s.id]]
        common = ids if common is None else [i for i in common if i in set(ids)]
    if len(common) >= n_members:
        return {s.id: common[:n_members] for s in block}, True
    out = {}
    for s in block:
        ids = [x.id for x in per_slot[s.id]]
        if len(ids) < n_members:
            raise DomainError(f"not enough free seats in the {s.start_time:%H:%M} slot", 409)
        out[s.id] = ids[:n_members]
    return out, False


def book_consecutive(db, leader, team_id, slot_ids=None, start_slot_id=None, count=None, idem_key=None,
                     now=None) -> tuple[TeamBooking, bool]:
    now = now or utcnow()
    _leader(db, leader, team_id)
    if idem_key:
        prev = db.scalar(select(TeamBooking).where(TeamBooking.team_id == team_id,
                                                   TeamBooking.idempotency_key == idem_key))
        if prev:
            return prev, False
    pol = get_policy(db)
    if not pol["direct_booking_enabled"]:
        raise DomainError("direct booking is disabled; use the allocation-round team request", 409)
    members = active_members(db, team_id)
    block = resolve_block(db, slot_ids, start_slot_id, count)
    locked = lock_slots(db, [s.id for s in block])           # serialize every booking touching these slots
    block = [locked[s.id] for s in block]
    from .scheduling import remaining_capacity
    rem = remaining_capacity(db, [s.id for s in block])
    for s in block:
        free = rem[s.id] - (queue_reserved(db, s.id) if pol["direct_booking_respect_queue"] else 0)
        if free < len(members):
            raise DomainError(f"the {s.start_time:%d %b %H:%M} slot has {max(free, 0)} bookable seat(s), "
                              f"the team needs {len(members)}", 409)
    for m in members:
        for s in block:
            try:
                validate_student_slot(db, m, s, now)
            except DomainError as e:
                raise DomainError(f"member #{m}: {e.message} ({s.start_time:%d %b %H:%M})", 409)
        check_booking_limits(db, m, block, now)
    seats, continuity = plan_seats(db, block, len(members))
    tb = TeamBooking(team_id=team_id, kind="consecutive", lab_id=block[0].lab_id, slot_ids=[s.id for s in block],
                     created_by=leader.id, idempotency_key=idem_key,
                     detail={"members": members, "seat_continuity": continuity,
                             "seats": {str(k): v for k, v in seats.items()}})
    db.add(tb)
    try:
        with db.begin_nested():
            db.flush()
            for s in block:
                for i, m in enumerate(members):
                    db.add(Booking(student_id=m, slot_id=s.id, seat_id=seats[s.id][i], source="team_consecutive",
                                   team_booking_id=tb.id))
            db.flush()
    except IntegrityError:
        raise DomainError("a seat or slot was taken concurrently; nothing was booked, please retry", 409)
    for m in members:
        notify(db, m, "team_booking_confirmed",
               f"Team booking confirmed: {len(block)} consecutive slot(s) from {block[0].start_time:%d %b %H:%M} UTC.",
               team_booking_id=tb.id)
    audit(db, leader.id, "teamsync.consecutive", "team_booking", tb.id, slots=tb.slot_ids, members=members)
    return tb, True
