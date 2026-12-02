"""DB-backed scheduling: requests, allocation rounds, cancellation reallocation,
recommendations and timetable. Business rules only; HTTP lives in api.py."""
from datetime import timedelta
from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError
from .common import DomainError, audit, get_policy, notify
from .config import settings
from .intervals import IntervalIndex
from .models import (Offer, TeamBookingRequest, AllocationExplanation, AllocationHistory, AllocationRound, Booking, BookingPreference,
                     BookingRequest, Event, LabSlot, Student, StudentAvailability, StudentFairness, utcnow)
from .scheduler_core import Candidate, allocate, allocate_with_teams, rank, weights_from_policy

WORKER_ID = f"proc-{__import__('os').getpid()}"


# ------------------------------------------------------------------ helpers
def pref_score(rank_idx: int) -> int:
    return max(10, 100 - 10 * rank_idx)


def get_fairness(db, student_id) -> StudentFairness:
    f = db.get(StudentFairness, student_id)
    if not f:
        f = StudentFairness(student_id=student_id, missed_previous=False, consecutive_failures=0,
                            total_failures=0, total_allocations=0)
        db.add(f)
        db.flush()
    return f


def remaining_capacity(db, slot_ids) -> dict:
    if not slot_ids:
        return {}
    used = dict(db.execute(select(Booking.slot_id, func.count()).where(
        Booking.slot_id.in_(slot_ids), Booking.status == "confirmed").group_by(Booking.slot_id)).all())
    held = dict(db.execute(select(Offer.slot_id, func.count()).where(
        Offer.slot_id.in_(slot_ids), Offer.status == "pending", Offer.expires_at > utcnow())
        .group_by(Offer.slot_id)).all())
    caps = dict(db.execute(select(LabSlot.id, LabSlot.capacity).where(LabSlot.id.in_(slot_ids))).all())
    return {s: caps[s] - used.get(s, 0) - held.get(s, 0) for s in caps}


def student_busy_index(db, student_id, exclude_booking_ids=()):
    iv = [(a.start_time, a.end_time) for a in db.scalars(
        select(StudentAvailability).where(StudentAvailability.student_id == student_id))]
    rows = db.execute(select(LabSlot.start_time, LabSlot.end_time, Booking.id).join(
        Booking, Booking.slot_id == LabSlot.id).where(
        Booking.student_id == student_id, Booking.status == "confirmed")).all()
    iv += [(s, e) for s, e, bid in rows if bid not in exclude_booking_ids]
    return IntervalIndex(iv)


def slot_feasible(slot: LabSlot, req: BookingRequest, busy: IntervalIndex) -> str | None:
    """Returns None if feasible else a reason code (constraint filtering)."""
    mins = (slot.end_time - slot.start_time).total_seconds() / 60
    if mins < req.min_duration_minutes:
        return "duration"
    need = {t.strip().lower() for t in req.required_equipment.split(",") if t.strip()}
    have = {t.strip().lower() for t in slot.lab.equipment.split(",") if t.strip()}
    if not need <= have:
        return "equipment"
    if busy.overlaps(slot.start_time, slot.end_time):
        return "timetable_conflict"
    return None


def explain(db, req, round_id, code, text_):
    ex = db.scalar(select(AllocationExplanation).where(AllocationExplanation.request_id == req.id))
    if ex:
        ex.code, ex.text, ex.round_id = code, text_, round_id
    else:
        db.add(AllocationExplanation(request_id=req.id, round_id=round_id, student_id=req.student_id,
                                     code=code, text=text_))


def apply_outcome_to_fairness(f: StudentFairness, allocated: bool):
    if allocated:
        f.missed_previous, f.consecutive_failures = False, 0
        f.total_allocations += 1
    else:
        f.missed_previous = True
        f.consecutive_failures += 1
        f.total_failures += 1


def window_allocations(db, student_ids, round_number, window) -> dict:
    q = select(AllocationHistory.student_id, func.count()).where(
        AllocationHistory.student_id.in_(student_ids), AllocationHistory.outcome == "allocated")
    if window > 0:
        q = q.join(AllocationRound, AllocationRound.id == AllocationHistory.round_id).where(
            AllocationRound.number > round_number - window)
    return dict(db.execute(q.group_by(AllocationHistory.student_id)).all())


def build_candidates(db, requests, slots_by_id, round_number, window, only_slot=None):
    win = window_allocations(db, [r.student_id for r in requests], round_number, window)
    aging = get_policy(db)["aging_threshold_rounds"]
    cands, infeasible = [], {}
    for seq, r in enumerate(sorted(requests, key=lambda r: (r.submitted_at, r.id))):
        f = get_fairness(db, r.student_id)
        busy = student_busy_index(db, r.student_id)
        edges, why = {}, set()
        for p in r.preferences:
            s = slots_by_id.get(p.slot_id)
            if s is None or (only_slot is not None and s.id != only_slot):
                continue
            reason = slot_feasible(s, r, busy)
            if reason:
                why.add(reason)
            else:
                edges[s.id] = pref_score(p.rank - 1)
        if r.accept_any:
            for s in slots_by_id.values():
                if s.id not in edges and (only_slot is None or s.id == only_slot) \
                        and slot_feasible(s, r, busy) is None:
                    edges[s.id] = 1
        cands.append(Candidate(r.student_id, f.missed_previous, f.consecutive_failures, f.total_failures,
                               win.get(r.student_id, 0), seq, edges,
                               aged=aging > 0 and f.consecutive_failures >= aging))
        infeasible[r.student_id] = why
    return cands, infeasible


# ------------------------------------------------------------------ requests
def current_round(db) -> AllocationRound | None:
    return db.scalar(select(AllocationRound).where(AllocationRound.status == "open")
                     .order_by(AllocationRound.number).limit(1))


def create_round(db, deadline, number=None, actor=None) -> AllocationRound:
    pol = get_policy(db)
    number = number or ((db.scalar(select(func.max(AllocationRound.number))) or 0) + 1)
    r = AllocationRound(number=number, deadline=deadline, policy=pol["ranking_policy"],
                        first_time_quota=pol["first_time_quota"], seed=pol["lottery_seed"])
    db.add(r)
    db.flush()
    audit(db, actor, "round.create", "round", r.id, number=number)
    return r


def submit_request(db, student: Student, prefs: list[int], idem_key=None, min_duration=0,
                   required_equipment="", accept_any=False) -> tuple[BookingRequest, bool]:
    """Returns (request, created). Idempotent on (student, key) and on (student, round)."""
    rnd = current_round(db)
    if not rnd:
        raise DomainError("no open allocation round", 409)
    from .teams import member_in_waiting_team_request
    if member_in_waiting_team_request(db, student.id, rnd.id):
        raise DomainError("you are part of a waiting team request in this round", 409)
    if len(set(prefs)) != len(prefs):
        raise DomainError("duplicate slots in preferences")
    if not prefs and not accept_any:
        raise DomainError("provide at least one preferred slot or accept_any")
    pol = get_policy(db)
    active = db.scalar(select(func.count()).select_from(Booking).join(LabSlot, LabSlot.id == Booking.slot_id).where(
        Booking.student_id == student.id, Booking.status == "confirmed", LabSlot.end_time > utcnow()))
    if active >= pol["max_active_bookings_per_student"]:
        raise DomainError(f"booking limit reached: at most {pol['max_active_bookings_per_student']} active bookings", 409)
    existing = db.scalar(select(BookingRequest).where(
        BookingRequest.student_id == student.id,
        (BookingRequest.idempotency_key == idem_key) if idem_key else (BookingRequest.round_id == rnd.id)))
    if existing is None:
        existing = db.scalar(select(BookingRequest).where(
            BookingRequest.student_id == student.id, BookingRequest.round_id == rnd.id))
    if existing:
        return existing, False
    found = {s for s in db.scalars(select(LabSlot.id).where(LabSlot.id.in_(prefs), LabSlot.status == "open"))}
    if found != set(prefs):
        raise DomainError("unknown or closed slot in preferences", 404)
    req = BookingRequest(student_id=student.id, round_id=rnd.id, idempotency_key=idem_key,
                         min_duration_minutes=min_duration, required_equipment=required_equipment,
                         accept_any=accept_any)
    req.preferences = [BookingPreference(slot_id=s, rank=i + 1) for i, s in enumerate(prefs)]
    db.add(req)
    try:
        db.flush()
    except IntegrityError:  # concurrent duplicate: the unique constraints decide
        db.rollback()
        again = db.scalar(select(BookingRequest).where(
            BookingRequest.student_id == student.id, BookingRequest.round_id == rnd.id))
        if again:
            return again, False
        raise
    get_fairness(db, student.id)
    audit(db, student.id, "request.submit", "request", req.id)
    return req, True


def withdraw_request(db, student, request_id):
    res = db.execute(update(BookingRequest).where(
        BookingRequest.id == request_id, BookingRequest.student_id == student.id,
        BookingRequest.status == "waiting").values(status="withdrawn"))
    if res.rowcount == 0:
        raise DomainError("request not found or not waiting", 404)
    audit(db, student.id, "request.withdraw", "request", request_id)


# ------------------------------------------------------------------ allocation round
def claim_round(db, round_id, worker_id, now) -> bool:
    res = db.execute(update(AllocationRound).where(
        AllocationRound.id == round_id,
        (AllocationRound.status == "open") |
        ((AllocationRound.status == "processing") & (AllocationRound.lease_until < now)))
        .values(status="processing", claimed_by=worker_id,
                lease_until=now + timedelta(seconds=settings.round_lease_seconds)))
    db.commit()
    return res.rowcount == 1


def due_rounds(db, now):
    return list(db.scalars(select(AllocationRound.id).where(
        ((AllocationRound.status == "open") & (AllocationRound.deadline <= now)) |
        ((AllocationRound.status == "processing") & (AllocationRound.lease_until < now)))))


def run_round(db, round_id, worker_id=WORKER_ID, now=None, next_interval_minutes=None) -> dict | None:
    """Closes a round and allocates. All writes + completion commit atomically, so a crash
    mid-way leaves nothing behind and the expired lease lets another worker retry safely."""
    now = now or utcnow()
    if not claim_round(db, round_id, worker_id, now):
        return None
    try:
        summary = _execute_round(db, round_id, now, next_interval_minutes)
        db.commit()
        return summary
    except Exception:
        db.rollback()
        db.execute(update(AllocationRound).where(AllocationRound.id == round_id,
                                                 AllocationRound.status == "processing")
                   .values(status="open", lease_until=None, claimed_by=None))
        db.commit()
        raise


def _execute_round(db, round_id, now, next_interval_minutes=None) -> dict:
    from .seats import SeatPicker
    rnd = db.scalar(select(AllocationRound).where(AllocationRound.id == round_id).with_for_update())
    pol = get_policy(db)
    reqs = list(db.scalars(select(BookingRequest).where(
        BookingRequest.round_id == rnd.id, BookingRequest.status == "waiting")))
    slots = list(db.scalars(select(LabSlot).where(LabSlot.status == "open", LabSlot.start_time > now)
                            .order_by(LabSlot.id).with_for_update()))
    rem = remaining_capacity(db, [s.id for s in slots])
    slots_by_id = {s.id: s for s in slots if rem.get(s.id, 0) > 0}
    caps = {sid: rem[sid] for sid in slots_by_id}
    cands, infeasible = build_candidates(db, reqs, slots_by_id, rnd.number,
                                         pol["fairness_window_rounds"])
    from . import teams as tm
    treqs = list(db.scalars(select(TeamBookingRequest).where(
        TeamBookingRequest.round_id == rnd.id, TeamBookingRequest.status == "waiting")))
    tcands, members_of, team_why = tm.build_team_candidates(db, treqs, slots_by_id, rnd.number,
                                                            pol["fairness_window_rounds"], rnd.policy)
    assignment, team_assign, reasons, _ = allocate_with_teams(cands, tcands, caps, rnd.policy,
                                                              rnd.first_time_quota, rnd.seed, rnd.id,
                                                              weights=weights_from_policy(pol))
    picker = SeatPicker(db)
    interval = next_interval_minutes or pol["round_interval_minutes"]
    nxt_holder = []

    def next_round():
        if not nxt_holder:
            nx = db.scalar(select(AllocationRound).where(AllocationRound.number > rnd.number,
                           AllocationRound.status == "open").order_by(AllocationRound.number).limit(1))
            nxt_holder.append(nx or create_round(db, now + timedelta(minutes=interval), actor=None))
        return nxt_holder[0]

    t_ok, t_fail = tm.apply_team_results(db, rnd, now, treqs, members_of, team_assign, reasons, team_why,
                                         next_round, tcands, picker)
    by_student = {r.student_id: r for r in reqs}
    cand_by = {c.student_id: c for c in cands}
    n_alloc = n_fail = 0
    for sid, req in by_student.items():
        f = get_fairness(db, sid)
        c = cand_by[sid]
        slot_id = assignment.get(sid)
        if slot_id is not None:
            req.status = "allocated"
            db.add(Booking(student_id=sid, slot_id=slot_id, request_id=req.id, source="round",
                           seat_id=picker.take(slot_id)))
            ranks = {p.slot_id: p.rank for p in req.preferences}
            code = reasons[sid]
            text_ = {"first_time_quota": "Allocated through the reserved first-time student quota.",
                     "previous_round_failure": "Prioritised because you missed out in the previous round.",
                     "consecutive_failures": f"Prioritised: you had {c.consecutive} consecutive unsuccessful rounds.",
                     "general_priority": "Allocated through the general priority pool."}.get(code, code)
            if ranks.get(slot_id, 1) > 1:
                text_ += f" Your preferred slot was unavailable; you received choice #{ranks.get(slot_id)}."
            elif slot_id not in ranks:
                text_ += " You received an alternative slot because you accepted any compatible slot."
            n_alloc += 1
            msg = "Your lab slot has been allocated."
        else:
            req.status = "unsuccessful"
            code = reasons.get(sid, "deferred_capacity")
            why = infeasible.get(sid) or set()
            if code == "no_feasible_slot" and "timetable_conflict" in why:
                text_ = "Request conflicted with your availability (timetable)."
            elif code == "no_feasible_slot":
                text_ = ("None of your preferred slots were compatible with your equipment or duration "
                         "needs, or no longer had capacity.")
            else:
                text_ = "Deferred because of capacity constraints. Your priority carries into the next round."
            n_fail += 1
            msg = "No slot could be allocated this round; your priority carries forward."
        apply_outcome_to_fairness(f, slot_id is not None)
        db.add(AllocationHistory(student_id=sid, round_id=rnd.id, request_id=req.id,
                                 outcome=req.status, slot_id=slot_id))
        explain(db, req, rnd.id, code, text_)
        notify(db, sid, "allocation_result", msg, request_id=req.id, status=req.status, slot_id=slot_id)
        if slot_id is None:  # unsuccessful requests stay eligible: carry into next round
            nxt = next_round()
            carry = BookingRequest(student_id=sid, round_id=nxt.id, idempotency_key=f"carry-{req.id}",
                                   min_duration_minutes=req.min_duration_minutes,
                                   required_equipment=req.required_equipment, accept_any=req.accept_any,
                                   carried_from_id=req.id)
            carry.preferences = [BookingPreference(slot_id=p.slot_id, rank=p.rank) for p in req.preferences]
            db.add(carry)
    next_round()   # rolling rounds: the next round always exists so students can keep queueing
    rnd.status, rnd.completed_at, rnd.lease_until = "completed", now, None
    audit(db, None, "round.complete", "round", rnd.id, allocated=n_alloc, unsuccessful=n_fail,
          team_allocated=t_ok, team_unsuccessful=t_fail)
    return {"round_id": rnd.id, "allocated": n_alloc, "unsuccessful": n_fail,
            "team_allocated": t_ok, "team_unsuccessful": t_fail, "pending": len(reqs) + len(treqs),
            "capacity": sum(caps.values()), "next_round_id": nxt_holder[0].id if nxt_holder else None}


# ------------------------------------------------------------------ cancellation + event handling
def cancel_booking(db, student: Student, booking_id: int, by_admin=False) -> Event | None:
    now = utcnow()
    pre = db.get(Booking, booking_id)
    if not by_admin and pre and pre.student_id == student.id and (pre.team_request_id or pre.team_booking_id):
        raise DomainError("this is a team booking: the team leader cancels it (or the leader removes you)", 409)
    if not by_admin and pre and pre.student_id == student.id and pre.status == "confirmed":
        hrs = get_policy(db)["cancellation_deadline_hours"]
        if pre.slot.start_time - now < timedelta(hours=hrs):
            raise DomainError(f"bookings cannot be cancelled less than {hrs} h before the start", 409)
    owner_id = pre.student_id if (by_admin and pre) else student.id
    res = db.execute(update(Booking).where(
        Booking.id == booking_id, Booking.student_id == owner_id, Booking.status == "confirmed")
        .values(status="cancelled", cancelled_at=now, version=Booking.version + 1))
    if res.rowcount == 0:
        raise DomainError("booking not found or already cancelled", 404)
    b = db.get(Booking, booking_id)
    db.refresh(b)
    invalidate_exchanges(db, [booking_id], "a booking in this exchange was cancelled")
    ev = Event(key=f"slot_released:{booking_id}", type="slot_released",
               payload={"slot_id": b.slot_id, "booking_id": booking_id})
    db.add(ev)
    notify(db, owner_id, "booking_cancelled",
           "Your booking was cancelled by an administrator." if by_admin else "Your booking was cancelled.",
           booking_id=booking_id)
    audit(db, student.id, "booking.admin_cancel" if by_admin else "booking.cancel", "booking", booking_id)
    db.flush()
    return ev


def claim_event(db, event_id, now=None) -> bool:
    now = now or utcnow()
    res = db.execute(update(Event).where(
        Event.id == event_id,
        (Event.status == "pending") | ((Event.status == "processing") & (Event.locked_until < now)))
        .values(status="processing", locked_until=now + timedelta(seconds=settings.round_lease_seconds)))
    db.commit()
    return res.rowcount == 1


def invalidate_exchanges(db, booking_ids, reason):
    """Pending exchange proposals touching these bookings can never execute any more: fail them now."""
    from .models import Exchange
    ids = set(booking_ids)
    for ex in db.scalars(select(Exchange).where(Exchange.status == "pending")):
        if ids & set(ex.booking_ids):
            ex.status, ex.failure_reason, ex.decided_at = "failed", reason, utcnow()


def grant_seat(db, req, slot_id, source, event_key, explanation_code, explanation_text):
    """Confirm a seat for a waiting request (used by cancellation reallocation and offer acceptance)."""
    from .seats import SeatPicker
    db.add(Booking(student_id=req.student_id, slot_id=slot_id, request_id=req.id, source=source,
                   event_key=event_key, seat_id=SeatPicker(db).take(slot_id)))
    req.status = "allocated"
    apply_outcome_to_fairness(get_fairness(db, req.student_id), True)
    db.add(AllocationHistory(student_id=req.student_id, round_id=req.round_id, request_id=req.id,
                             outcome="allocated", slot_id=slot_id))
    explain(db, req, req.round_id, explanation_code, explanation_text)
    notify(db, req.student_id, "allocation_result", "A released slot was allocated to you.",
           request_id=req.id, status="allocated", slot_id=slot_id)


def handle_event(db, event_id, now=None) -> dict | None:
    """slot_released: give the freed seat to the highest-ranked eligible waiting student using the SAME
    ranking as rounds. With offer_window_minutes>0 the student receives a time-boxed offer (the seat is held)
    unless they enabled auto-accept. Idempotent: claim is a CAS, Booking.event_key is unique."""
    now = now or utcnow()
    if not claim_event(db, event_id, now):
        return None
    try:
        ev = db.get(Event, event_id)
        slot_id = ev.payload["slot_id"]
        chain = ev.payload.get("chain", ev.key)
        pol = get_policy(db)
        slot = db.scalar(select(LabSlot).where(LabSlot.id == slot_id).with_for_update())
        result = {"event_id": event_id, "reallocated_to": None, "offered_to": None}
        rem = remaining_capacity(db, [slot_id]).get(slot_id, 0)
        if slot.status == "open" and slot.start_time > now and rem > 0 \
                and not db.scalar(select(Booking.id).where(Booking.event_key == ev.key)):
            rnd = current_round(db)
            waiting = list(db.scalars(select(BookingRequest).where(
                BookingRequest.status == "waiting", BookingRequest.round_id == rnd.id))) if rnd else []
            skip = set(db.scalars(select(Offer.request_id).where(
                ((Offer.chain == chain) & (Offer.slot_id == slot_id)) | (Offer.status == "pending"))))
            waiting = [r for r in waiting if r.id not in skip]
            cands, _ = build_candidates(db, waiting, {slot_id: slot}, rnd.number if rnd else 0,
                                        pol["fairness_window_rounds"], only_slot=slot_id)
            eligible = [c for c in cands if slot_id in c.edges]
            if eligible:
                top = rank(eligible, rnd.policy, rnd.seed, rnd.id, weights_from_policy(pol))[0]
                req = next(r for r in waiting if r.student_id == top.student_id)
                stu = db.get(Student, req.student_id)
                window = pol["offer_window_minutes"]
                if window <= 0 or stu.auto_accept:
                    grant_seat(db, req, slot_id, "cancellation", ev.key, "cancellation_reallocation",
                               "A slot was released and you were the highest-priority eligible waiting student "
                               "(same fairness ranking as allocation rounds)"
                               + (" - accepted automatically as you enabled auto-accept." if stu.auto_accept else "."))
                    audit(db, None, "event.reallocate", "booking", None, student=req.student_id, slot=slot_id)
                    result["reallocated_to"] = req.student_id
                else:
                    off = Offer(slot_id=slot_id, request_id=req.id, student_id=req.student_id, chain=chain,
                                expires_at=now + timedelta(minutes=window))
                    db.add(off)
                    db.flush()
                    notify(db, req.student_id, "waitlist_offer",
                           f"A slot is available for you. Accept within {window} minutes.",
                           offer_id=off.id, slot_id=slot_id, expires_at=off.expires_at.isoformat())
                    audit(db, None, "offer.create", "offer", off.id, student=req.student_id)
                    result["offered_to"] = req.student_id
        ev.status = "done"
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def pending_events(db, now):
    return list(db.scalars(select(Event.id).where(
        (Event.status == "pending") | ((Event.status == "processing") & (Event.locked_until < now)))))


# ------------------------------------------------------------------ timetable + recommendations
def add_unavailable(db, student, start, end, title=""):
    if end <= start:
        raise DomainError("end must be after start")
    a = StudentAvailability(student_id=student.id, title=title, start_time=start, end_time=end)
    db.add(a)
    db.flush()
    return a


def import_timetable_csv(db, student, text_: str) -> int:
    import csv, io
    from datetime import datetime
    n = 0
    for row in csv.DictReader(io.StringIO(text_)):
        try:
            add_unavailable(db, student, datetime.fromisoformat(row["start"].strip()),
                            datetime.fromisoformat(row["end"].strip()), (row.get("title") or "").strip())
        except (KeyError, ValueError) as e:
            raise DomainError(f"bad timetable row {row}: {e}")
        n += 1
    return n


def recommend_alternatives(db, student, slot_id, limit=5, now=None):
    """Deterministic: feasible + has capacity, ranked by (different lab, |time distance|, id)."""
    now = now or utcnow()
    target = db.get(LabSlot, slot_id)
    if not target:
        raise DomainError("slot not found", 404)
    req = BookingRequest(min_duration_minutes=int((target.end_time - target.start_time).total_seconds() / 60),
                         required_equipment="")
    busy = student_busy_index(db, student.id)
    slots = list(db.scalars(select(LabSlot).where(LabSlot.status == "open", LabSlot.start_time > now,
                                                  LabSlot.id != slot_id)))
    rem = remaining_capacity(db, [s.id for s in slots])
    out = [s for s in slots if rem.get(s.id, 0) > 0 and slot_feasible(s, req, busy) is None]
    out.sort(key=lambda s: (s.lab_id != target.lab_id,
                            abs((s.start_time - target.start_time).total_seconds()), s.id))
    return out[:limit]
