"""TeamSync: teams, invitations and all-or-nothing group requests (consecutive slots, one seat per member).

Fairness policy (anti-bypass):
  * a team request is ONE entity in the same priority order as individuals;
  * its priority = that of the BEST-SERVED member (lowest priority), so joining a team can never raise
    anyone's priority; first-time quota applies only if EVERY member is a first-timer;
  * on success every member is credited one allocation, on failure every member is charged one failure
    (individual histories stay complete);
  * membership is frozen while a request is waiting (no last-minute swaps to game priority).
"""
from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError
from .common import DomainError, audit, get_policy, notify
from .models import (AllocationExplanation, AllocationHistory, Booking, BookingRequest, Event, LabSlot, Student,
                     Team, TeamBooking, TeamBookingRequest, TeamMember, utcnow)
from .scheduler_core import Candidate, TeamCandidate, rank


def active_members(db, team_id) -> list[int]:
    return list(db.scalars(select(TeamMember.student_id).where(
        TeamMember.team_id == team_id, TeamMember.status == "member").order_by(TeamMember.student_id)))


def _team(db, team_id) -> Team:
    t = db.get(Team, team_id)
    if not t:
        raise DomainError("team not found", 404)
    return t


def _leader(db, student, team_id) -> Team:
    t = _team(db, team_id)
    if t.leader_id != student.id:
        raise DomainError("only the team leader can do this", 403)
    return t


def waiting_team_request(db, team_id):
    return db.scalar(select(TeamBookingRequest).where(TeamBookingRequest.team_id == team_id,
                                                      TeamBookingRequest.status == "waiting"))


def member_in_waiting_team_request(db, student_id, round_id) -> bool:
    return db.scalar(select(TeamBookingRequest.id).join(TeamMember, TeamMember.team_id == TeamBookingRequest.team_id)
                     .where(TeamBookingRequest.round_id == round_id, TeamBookingRequest.status == "waiting",
                            TeamMember.student_id == student_id, TeamMember.status == "member")) is not None


def create_team(db, leader, name) -> Team:
    t = Team(name=name, leader_id=leader.id)
    db.add(t)
    db.flush()
    db.add(TeamMember(team_id=t.id, student_id=leader.id, status="member"))
    audit(db, leader.id, "team.create", "team", t.id)
    db.flush()
    return t


def _size_ok(db, team_id):
    n = db.scalar(select(func.count()).select_from(TeamMember).where(
        TeamMember.team_id == team_id, TeamMember.status.in_(("member", "invited"))))
    if n >= get_policy(db)["team_max_size"]:
        raise DomainError("team is at its maximum size")


def invite(db, leader, team_id, email):
    _leader(db, leader, team_id)
    stu = db.scalar(select(Student).where(Student.email == email.lower()))
    if not stu:
        raise DomainError("student not found", 404)
    row = db.scalar(select(TeamMember).where(TeamMember.team_id == team_id, TeamMember.student_id == stu.id))
    if row and row.status in ("member", "invited"):
        raise DomainError("already a member or invited")
    _size_ok(db, team_id)
    if row:
        row.status = "invited"
    else:
        db.add(TeamMember(team_id=team_id, student_id=stu.id, status="invited"))
    notify(db, stu.id, "team_invite", "You were invited to join a team.", team_id=team_id)
    audit(db, leader.id, "team.invite", "team", team_id, student=stu.id)
    db.flush()


def respond_invite(db, student, team_id, accept: bool):
    if accept and waiting_team_request(db, team_id):
        raise DomainError("membership is frozen while the team has a waiting request", 409)
    res = db.execute(update(TeamMember).where(
        TeamMember.team_id == team_id, TeamMember.student_id == student.id, TeamMember.status == "invited")
        .values(status="member" if accept else "declined"))
    if res.rowcount == 0:
        raise DomainError("no pending invitation", 404)
    audit(db, student.id, "team.accept" if accept else "team.decline", "team", team_id)


def remove_member(db, leader, team_id, student_id) -> list[int]:
    """Returns ids of release events to process after commit."""
    t = _leader(db, leader, team_id)
    if student_id == t.leader_id:
        raise DomainError("the leader cannot be removed")
    if waiting_team_request(db, team_id):
        raise DomainError("membership is frozen while the team has a waiting request", 409)
    res = db.execute(update(TeamMember).where(
        TeamMember.team_id == team_id, TeamMember.student_id == student_id,
        TeamMember.status.in_(("member", "invited"))).values(status="removed"))
    if res.rowcount == 0:
        raise DomainError("not a member", 404)
    # a removed member's seats return to the pool; replacements join as new members WITHOUT inheriting seats
    ids = _release_bookings(db, db.scalars(select(Booking).where(
        Booking.student_id == student_id, Booking.status == "confirmed",
        Booking.team_request_id.in_(select(TeamBookingRequest.id).where(TeamBookingRequest.team_id == team_id)))))
    ids += _release_bookings(db, db.scalars(select(Booking).where(
        Booking.student_id == student_id, Booking.status == "confirmed",
        Booking.team_booking_id.in_(select(TeamBooking.id).where(TeamBooking.team_id == team_id)))))
    audit(db, leader.id, "team.remove", "team", team_id, student=student_id)
    return ids


def _release_bookings(db, bookings) -> list[int]:
    now, ev_ids = utcnow(), []
    for b in list(bookings):
        res = db.execute(update(Booking).where(Booking.id == b.id, Booking.status == "confirmed").values(
            status="cancelled", cancelled_at=now, version=Booking.version + 1))
        if res.rowcount:
            ev = Event(key=f"slot_released:{b.id}", type="slot_released",
                       payload={"slot_id": b.slot_id, "booking_id": b.id})
            db.add(ev)
            db.flush()
            ev_ids.append(ev.id)
            notify(db, b.student_id, "booking_cancelled", "A team booking seat was released.", booking_id=b.id)
    return ev_ids


def submit_team_request(db, leader, team_id, start_slot_ids, consecutive_slots=1, required_equipment="",
                        idem_key=None):
    from .scheduling import current_round
    _leader(db, leader, team_id)
    rnd = current_round(db)
    if not rnd:
        raise DomainError("no open allocation round", 409)
    if not start_slot_ids or len(set(start_slot_ids)) != len(start_slot_ids):
        raise DomainError("provide distinct preferred start slots")
    if not 1 <= consecutive_slots <= 6:
        raise DomainError("consecutive_slots must be 1..6")
    members = active_members(db, team_id)
    if len(members) > get_policy(db)["team_max_size"]:
        raise DomainError("team exceeds maximum size")
    existing = db.scalar(select(TeamBookingRequest).where(TeamBookingRequest.team_id == team_id,
                         TeamBookingRequest.round_id == rnd.id))
    if existing:
        return existing, False
    busy = db.scalar(select(BookingRequest.id).where(BookingRequest.round_id == rnd.id,
                     BookingRequest.status == "waiting", BookingRequest.student_id.in_(members)))
    if busy:
        raise DomainError("a member already has an individual request in this round", 409)
    found = set(db.scalars(select(LabSlot.id).where(LabSlot.id.in_(start_slot_ids), LabSlot.status == "open")))
    if found != set(start_slot_ids):
        raise DomainError("unknown or closed slot", 404)
    tr = TeamBookingRequest(team_id=team_id, round_id=rnd.id, idempotency_key=idem_key,
                            consecutive_slots=consecutive_slots, start_slot_ids=list(start_slot_ids),
                            required_equipment=required_equipment)
    db.add(tr)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        again = db.scalar(select(TeamBookingRequest).where(TeamBookingRequest.team_id == team_id,
                          TeamBookingRequest.round_id == rnd.id))
        if again:
            return again, False
        raise
    audit(db, leader.id, "team.request", "team_request", tr.id)
    return tr, True


def withdraw_team_request(db, leader, team_request_id):
    tr = db.get(TeamBookingRequest, team_request_id)
    if not tr:
        raise DomainError("not found", 404)
    _leader(db, leader, tr.team_id)
    res = db.execute(update(TeamBookingRequest).where(TeamBookingRequest.id == tr.id,
                     TeamBookingRequest.status == "waiting").values(status="withdrawn"))
    if res.rowcount == 0:
        raise DomainError("request is not waiting", 409)


def cancel_team_booking(db, leader, team_request_id) -> list[int]:
    tr = db.get(TeamBookingRequest, team_request_id)
    if not tr:
        raise DomainError("not found", 404)
    _leader(db, leader, tr.team_id)
    res = db.execute(update(TeamBookingRequest).where(TeamBookingRequest.id == tr.id,
                     TeamBookingRequest.status == "allocated").values(status="cancelled"))
    if res.rowcount == 0:
        raise DomainError("team booking is not active", 409)
    ids = _release_bookings(db, db.scalars(select(Booking).where(Booking.team_request_id == tr.id,
                                                                  Booking.status == "confirmed")))
    audit(db, leader.id, "team.cancel_booking", "team_request", tr.id)
    return ids


# ------------------------------------------------------------ used by the allocation round
def blocks_for(start_slot_id, k, by_lab_start):
    """k adjacent slots in the same lab (each starts when the previous ends)."""
    first = by_lab_start.get("id", {}).get(start_slot_id)
    if first is None:
        return None
    block, cur = [first.id], first
    for _ in range(k - 1):
        nxt = by_lab_start["start"].get((cur.lab_id, cur.end_time))
        if nxt is None:
            return None
        block.append(nxt.id)
        cur = nxt
    return tuple(block)


def build_team_candidates(db, treqs, slots_by_id, round_number, window, policy):
    from .scheduling import get_fairness, slot_feasible, student_busy_index, window_allocations
    pol = get_policy(db)
    aging = pol["aging_threshold_rounds"]
    lookup = {"id": slots_by_id, "start": {(s.lab_id, s.start_time): s for s in slots_by_id.values()}}
    out, members_of, why = [], {}, {}
    for seq, tr in enumerate(sorted(treqs, key=lambda t: (t.submitted_at, t.id))):
        members = active_members(db, tr.team_id)
        members_of[tr.id] = members
        win = window_allocations(db, members, round_number, window)
        mc = []
        for m in members:
            f = get_fairness(db, m)
            mc.append(Candidate(m, f.missed_previous, f.consecutive_failures, f.total_failures, win.get(m, 0),
                                aged=aging > 0 and f.consecutive_failures >= aging))
        best_served = rank(mc, policy, 0, 0)[-1] if mc else Candidate(0)
        probe = BookingRequest(min_duration_minutes=0, required_equipment=tr.required_equipment)
        busy = {m: student_busy_index(db, m) for m in members}
        blocks, reasons = [], set()
        for sid in tr.start_slot_ids:
            blk = blocks_for(sid, tr.consecutive_slots, lookup)
            if blk is None:
                reasons.add("no_consecutive_block")
                continue
            bad = None
            for slot_id in blk:
                for m in members:
                    bad = slot_feasible(slots_by_id[slot_id], probe, busy[m])
                    if bad:
                        break
                if bad:
                    break
            if bad:
                reasons.add(bad)
            else:
                blocks.append(blk)
        order = [x.student_id for x in rank(mc, policy, 0, tr.id)]
        out.append(TeamCandidate(-tr.id, best_served.missed_prev, best_served.consecutive,
                                 best_served.total_failures, max((c.received_in_window for c in mc), default=0),
                                 seq, {}, aged=best_served.aged, seats=len(members), blocks=blocks,
                                 allow_partial=pol["allow_partial_team_allocation"], member_order=order))
        why[tr.id] = reasons
    return out, members_of, why


def apply_team_results(db, rnd, now, treqs, members_of, team_assign, reasons, why, next_round, tcands=(), picker=None):
    """Writes bookings/history/fairness for every member. Returns (allocated, unsuccessful) counts."""
    from .scheduling import apply_outcome_to_fairness, get_fairness
    n_ok = n_fail = 0
    cand_by = {c.student_id: c for c in tcands}
    texts = {"first_time_quota": "Your team was allocated through the reserved first-time quota (all members are first-timers).",
             "previous_round_failure": "Team prioritised: its best-served member missed the previous round.",
             "consecutive_failures": "Team prioritised through consecutive unsuccessful rounds of its best-served member.",
             "general_priority": "Team allocated through the general priority pool."}
    for tr in treqs:
        key, members = -tr.id, members_of[tr.id]
        block = team_assign.get(key)
        code = reasons.get(key, "deferred_capacity")
        if block:
            tr.status = "allocated"
            text_ = texts.get(code, code)
            n_ok += 1
        else:
            tr.status = "unsuccessful"
            w = why.get(tr.id) or set()
            text_ = ("No block of consecutive slots with a seat for every member was compatible with all members' "
                     "availability and equipment needs." if code == "no_feasible_slot" else
                     "Team deferred because of capacity constraints (all-or-nothing). Its priority carries forward.")
            if "timetable_conflict" in w and code == "no_feasible_slot":
                text_ = "A member's availability conflicts with every requested block."
            n_fail += 1
        c = cand_by.get(key)
        granted = (c.granted or len(members)) if block else 0
        seated = set((c.member_order if c and c.member_order else members)[:granted]) if block else set()
        for m in members:
            got = m in seated
            if got:
                for slot_id in block:
                    db.add(Booking(student_id=m, slot_id=slot_id, team_request_id=tr.id, source="team",
                                   seat_id=picker.take(slot_id) if picker else None))
            apply_outcome_to_fairness(get_fairness(db, m), got)
            db.add(AllocationHistory(student_id=m, round_id=rnd.id, team_request_id=tr.id,
                                     outcome="allocated" if got else "unsuccessful",
                                     slot_id=block[0] if got else None))
            mtext = text_ if (got or not block) else (
                f"Partial team allocation: only {granted} of {len(members)} seats were available and went to the "
                "highest-priority members; you remain eligible individually.")
            db.add(AllocationExplanation(team_request_id=tr.id, round_id=rnd.id, student_id=m, code=code, text=mtext))
            notify(db, m, "team_allocation_result",
                   "Your team booking was confirmed." if got else "Your team booking was not allocated this round.",
                   team_request_id=tr.id, status="allocated" if got else "unsuccessful")
        if not block:
            nxt = next_round()
            db.add(TeamBookingRequest(team_id=tr.team_id, round_id=nxt.id, idempotency_key=f"carry-{tr.id}",
                                      consecutive_slots=tr.consecutive_slots, start_slot_ids=tr.start_slot_ids,
                                      required_equipment=tr.required_equipment, carried_from_id=tr.id))
    return n_ok, n_fail


def cancel_group_booking(db, leader, team_booking_id, by_admin=False) -> list[int]:
    """Cancels a TeamSync direct booking (either variant) as a whole; seats go back to the waitlist."""
    from datetime import timedelta
    from .common import get_policy
    tb = db.scalar(select(TeamBooking).where(TeamBooking.id == team_booking_id).with_for_update())
    if not tb:
        raise DomainError("team booking not found", 404)
    if not by_admin:
        _leader(db, leader, tb.team_id)
    if tb.status != "confirmed":
        raise DomainError("team booking is not active", 409)
    first = min(db.scalars(select(LabSlot.start_time).where(LabSlot.id.in_(tb.slot_ids))))
    hrs = get_policy(db)["cancellation_deadline_hours"]
    if not by_admin and first - utcnow() < timedelta(hours=hrs):
        raise DomainError(f"cannot cancel less than {hrs} h before the start", 409)
    tb.status, tb.cancelled_at = "cancelled", utcnow()
    ids = _release_bookings(db, db.scalars(select(Booking).where(Booking.team_booking_id == tb.id,
                                                                  Booking.status == "confirmed")))
    audit(db, leader.id, "teamsync.cancel", "team_booking", tb.id, by_admin=by_admin)
    return ids


def team_bookings_for(db, student_id):
    team_ids = select(TeamMember.team_id).where(TeamMember.student_id == student_id, TeamMember.status == "member")
    return list(db.scalars(select(TeamBooking).where(TeamBooking.team_id.in_(team_ids))
                           .order_by(TeamBooking.id.desc())))
