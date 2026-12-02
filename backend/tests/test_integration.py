from datetime import timedelta
import pytest
from sqlalchemy import select, func
from app import exchange as fx, scheduling as sch
from app.common import DomainError, set_policy
from app.models import (AllocationExplanation, AllocationHistory, AllocationRound, Booking, BookingRequest,
                        Event, ExchangeHistory, Notification, StudentFairness, utcnow)
from .conftest import mk_lab, mk_slot, mk_student, open_round


def confirmed(db, slot_id):
    return db.scalar(select(func.count()).select_from(Booking).where(Booking.slot_id == slot_id,
                                                                     Booking.status == "confirmed"))


def test_round_fairness_carry_forward_and_explanations(db):
    set_policy(db, {"first_time_quota": 0.0})
    lab = mk_lab(db)
    slot = mk_slot(db, lab, cap=1)
    a, b = mk_student(db, 1), mk_student(db, 2)
    r1 = open_round(db)
    sch.submit_request(db, a, [slot.id]); sch.submit_request(db, b, [slot.id]); db.commit()
    out = sch.run_round(db, r1.id)
    assert out["allocated"] == 1 and out["unsuccessful"] == 1
    loser = db.scalar(select(StudentFairness).where(StudentFairness.missed_previous.is_(True)))
    assert loser.consecutive_failures == 1
    r2 = db.scalar(select(AllocationRound).where(AllocationRound.number == 2))
    assert r2 and r2.status == "open"                     # loser auto-carried into next round
    carried = db.scalar(select(BookingRequest).where(BookingRequest.round_id == r2.id))
    assert carried.student_id == loser.student_id
    ex = db.scalar(select(AllocationExplanation).where(AllocationExplanation.student_id == loser.student_id))
    assert "capacity" in ex.text.lower()
    assert db.scalar(select(func.count()).select_from(Notification)) == 2
    hist = db.scalars(select(AllocationHistory)).all()
    assert {h.outcome for h in hist} == {"allocated", "unsuccessful"}


def test_previous_round_loser_gets_priority_next_round(db):
    set_policy(db, {"first_time_quota": 0.0})
    lab = mk_lab(db)
    s1 = mk_slot(db, lab, 24); s2 = mk_slot(db, lab, 30)
    a, b = mk_student(db, 1), mk_student(db, 2)
    r1 = open_round(db)
    sch.submit_request(db, a, [s1.id]); sch.submit_request(db, b, [s1.id]); db.commit()
    sch.run_round(db, r1.id)
    winner = db.scalar(select(Booking)).student_id
    loser_id = b.id if winner == a.id else a.id
    r2 = db.scalar(select(AllocationRound).where(AllocationRound.number == 2))
    # both want s2 in round 2 (winner submits a fresh request; loser has a carried one for s1 only)
    sch.submit_request(db, a if winner == a.id else b, [s2.id]); db.commit()
    carried = db.scalar(select(BookingRequest).where(BookingRequest.student_id == loser_id,
                                                     BookingRequest.round_id == r2.id))
    from app.models import BookingPreference
    db.add(BookingPreference(request_id=carried.id, slot_id=s2.id, rank=2)); db.commit()
    sch.run_round(db, r2.id, now=utcnow())
    b2 = db.scalar(select(Booking).where(Booking.slot_id == s2.id))
    assert b2.student_id == loser_id


def test_idempotent_submission(db):
    lab = mk_lab(db); slot = mk_slot(db, lab)
    a = mk_student(db, 1)
    open_round(db)
    r1, c1 = sch.submit_request(db, a, [slot.id], "key-1"); db.commit()
    r2, c2 = sch.submit_request(db, a, [slot.id], "key-1")
    assert r1.id == r2.id and c1 and not c2
    assert db.scalar(select(func.count()).select_from(BookingRequest)) == 1


def test_timetable_conflict_blocks_allocation_and_explains(db):
    lab = mk_lab(db); slot = mk_slot(db, lab)
    a = mk_student(db, 1)
    sch.add_unavailable(db, a, slot.start_time - timedelta(minutes=30), slot.start_time + timedelta(minutes=30), "Lecture")
    r = open_round(db)
    req, _ = sch.submit_request(db, a, [slot.id]); db.commit()
    sch.run_round(db, r.id)
    assert confirmed(db, slot.id) == 0
    ex = db.scalar(select(AllocationExplanation).where(AllocationExplanation.request_id == req.id))
    assert "availability" in ex.text.lower()
    assert sch.recommend_alternatives(db, a, slot.id) == []


def test_equipment_and_duration_constraints(db):
    gpu = mk_lab(db, "GPU", "gpu,python"); plain = mk_lab(db, "Plain", "")
    sg, sp = mk_slot(db, gpu, 24), mk_slot(db, plain, 25)
    a = mk_student(db, 1)
    r = open_round(db)
    sch.submit_request(db, a, [sp.id, sg.id], required_equipment="gpu"); db.commit()
    sch.run_round(db, r.id)
    assert db.scalar(select(Booking)).slot_id == sg.id
    ex = db.scalar(select(AllocationExplanation))
    assert "choice #2" in ex.text


def test_csv_timetable_import(db):
    a = mk_student(db, 1)
    n = sch.import_timetable_csv(db, a, "title,start,end\nMath,2030-01-01T10:00,2030-01-01T11:00\n")
    assert n == 1
    with pytest.raises(DomainError):
        sch.import_timetable_csv(db, a, "title,start,end\nBad,nope,nope\n")


def test_cancellation_reallocates_to_highest_priority_waiting(db):
    set_policy(db, {"first_time_quota": 0.0})
    lab = mk_lab(db); slot = mk_slot(db, lab, cap=1)
    a, b, c = mk_student(db, 1), mk_student(db, 2), mk_student(db, 3)
    r1 = open_round(db)
    for s in (a, b, c):
        sch.submit_request(db, s, [slot.id])
    db.commit()
    sch.run_round(db, r1.id)
    winner_b = db.scalar(select(Booking))
    winner = next(s for s in (a, b, c) if s.id == winner_b.student_id)
    # carried requests now wait in round 2. Give one a worse record to prove ranking is used.
    losers = [s for s in (a, b, c) if s.id != winner.id]
    f = db.get(StudentFairness, losers[0].id); f.consecutive_failures = 5; db.commit()
    ev = sch.cancel_booking(db, winner, winner_b.id); db.commit()
    res = sch.handle_event(db, ev.id)
    assert res["reallocated_to"] == losers[0].id
    assert confirmed(db, slot.id) == 1
    assert db.get(Booking, winner_b.id).status == "cancelled"
    # idempotent: replaying the event creates nothing
    assert sch.handle_event(db, ev.id) is None
    assert confirmed(db, slot.id) == 1
    with pytest.raises(DomainError):
        sch.cancel_booking(db, winner, winner_b.id)


def test_worker_recovery_after_crash_mid_round(db, monkeypatch):
    lab = mk_lab(db); slot = mk_slot(db, lab)
    a = mk_student(db, 1)
    r = open_round(db)
    sch.submit_request(db, a, [slot.id]); db.commit()
    # worker A claims then "dies" (lease left in the past, status=processing)
    now = utcnow()
    assert sch.claim_round(db, r.id, "dead-worker", now - timedelta(hours=1))
    assert sch.run_round(db, r.id, "w2", now - timedelta(hours=2)) is None  # live lease would block
    assert r.id in sch.due_rounds(db, now)                                   # expired lease -> recoverable
    assert sch.run_round(db, r.id, "w2", now)["allocated"] == 1
    assert sch.run_round(db, r.id, "w3", now) is None                        # no duplicate allocation
    assert confirmed(db, slot.id) == 1


def test_round_failure_rolls_back_and_is_retryable(db, monkeypatch):
    lab = mk_lab(db); slot = mk_slot(db, lab)
    a = mk_student(db, 1)
    r = open_round(db)
    sch.submit_request(db, a, [slot.id]); db.commit()
    monkeypatch.setattr(sch, "explain", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        sch.run_round(db, r.id)
    assert confirmed(db, slot.id) == 0 and db.get(AllocationRound, r.id).status == "open"
    monkeypatch.undo()
    assert sch.run_round(db, r.id)["allocated"] == 1


def _two_bookings(db, n=2):
    lab = mk_lab(db)
    slots = [mk_slot(db, lab, 24 + i * 3) for i in range(n)]
    studs = [mk_student(db, i + 1) for i in range(n)]
    bks = []
    for s, sl in zip(studs, slots):
        b = Booking(student_id=s.id, slot_id=sl.id); db.add(b); db.flush(); bks.append(b)
    db.commit()
    return studs, slots, bks


def test_direct_exchange_atomic_swap(db):
    (a, b), (sa, sb), (ba, bb) = _two_bookings(db)
    fx.create_listing(db, a, ba.id); db.commit()
    ex = fx.request_direct(db, b, bb.id, ba.id); db.commit()
    assert ex.status == "pending"
    with pytest.raises(DomainError):
        fx.consent(db, mk_student(db, 99), ex.id)           # outsider cannot consent
    ex = fx.consent(db, a, ex.id); db.commit()
    assert ex.status == "executed"
    assert db.get(Booking, ba.id).slot_id == sb.id and db.get(Booking, bb.id).slot_id == sa.id
    assert db.scalar(select(func.count()).select_from(ExchangeHistory)) == 2
    assert db.scalar(select(func.count()).select_from(AllocationHistory)) == 0  # no extra allocation


def test_exchange_fails_whole_if_booking_changed(db):
    (a, b), (sa, sb), (ba, bb) = _two_bookings(db)
    fx.create_listing(db, a, ba.id)
    ex = fx.request_direct(db, b, bb.id, ba.id); db.commit()
    sch.cancel_booking(db, b, bb.id); db.commit()            # B's booking disappears
    ex = fx.consent(db, a, ex.id); db.commit()
    assert ex.status == "failed"
    assert db.get(Booking, ba.id).slot_id == sa.id           # A untouched
    assert db.scalar(select(func.count()).select_from(ExchangeHistory)) == 0


def test_exchange_blocked_by_timetable_and_deadline(db):
    (a, b), (sa, sb), (ba, bb) = _two_bookings(db)
    sch.add_unavailable(db, a, sb.start_time, sb.end_time, "Exam")
    fx.create_listing(db, a, ba.id)
    with pytest.raises(DomainError, match="timetable"):
        fx.request_direct(db, b, bb.id, ba.id)
    set_policy(db, {"exchange_deadline_hours": 1000})
    with pytest.raises(DomainError, match="deadline"):
        fx.validate_cycle(db, [ba.id, bb.id])


def test_exchange_frequency_limit(db):
    set_policy(db, {"exchange_max_per_student": 1})
    (a, b), _, (ba, bb) = _two_bookings(db)
    fx.create_listing(db, a, ba.id)
    ex = fx.request_direct(db, b, bb.id, ba.id); fx.consent(db, a, ex.id); db.commit()
    assert ex.status == "executed"
    with pytest.raises(DomainError, match="frequency"):
        fx.validate_cycle(db, [ba.id, bb.id])


def test_circular_exchange_three_way(db):
    (a, b, c), (sa, sb, sc), (ba, bb, bc) = _two_bookings(db, 3)
    # A wants B's slot, B wants C's slot, C wants A's slot
    fx.create_listing(db, a, ba.id, [sb.id]); fx.create_listing(db, b, bb.id, [sc.id])
    fx.create_listing(db, c, bc.id, [sa.id]); db.commit()
    cycles = fx.discover_cycles(db)
    assert cycles == [[ba.id, bb.id, bc.id]]
    ex = fx.propose_cycle(db, a, cycles[0]); db.commit()
    fx.consent(db, b, ex.id); db.commit()
    assert db.get(Booking, ba.id).slot_id == sa.id           # not yet: C has not consented
    ex = fx.consent(db, c, ex.id); db.commit()
    assert ex.status == "executed"
    assert (db.get(Booking, ba.id).slot_id, db.get(Booking, bb.id).slot_id, db.get(Booking, bc.id).slot_id) \
        == (sb.id, sc.id, sa.id)
