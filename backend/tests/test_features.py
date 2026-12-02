from datetime import timedelta
import pytest
from sqlalchemy import select, func
from app import availability as av, scheduling as sch, teams as tm
from app.common import DomainError, set_policy
from app.models import (AllocationHistory, Booking, BookingRequest, Offer, StudentFairness, TeamBookingRequest,
                        utcnow)
from .conftest import mk_lab, mk_slot, mk_student, open_round


def mk_team(db, leader, others, name="T"):
    t = tm.create_team(db, leader, name)
    for o in others:
        tm.invite(db, leader, t.id, o.email)
        tm.respond_invite(db, o, t.id, True)
    db.commit()
    return t


def n_bookings(db, **kw):
    q = select(func.count()).select_from(Booking).where(Booking.status == "confirmed")
    for k, v in kw.items():
        q = q.where(getattr(Booking, k) == v)
    return db.scalar(q)


# ----------------------------------------------------------------- TeamSync
def test_team_all_or_nothing_and_fairness_accounting(db):
    set_policy(db, {"first_time_quota": 0.0})
    lab = mk_lab(db); slot = mk_slot(db, lab, cap=2)           # only 2 seats for a 3-person team
    a, b, c = (mk_student(db, i) for i in (1, 2, 3))
    team = mk_team(db, a, [b, c])
    r = open_round(db)
    tr, _ = tm.submit_team_request(db, a, team.id, [slot.id]); db.commit()
    out = sch.run_round(db, r.id)
    assert out["team_unsuccessful"] == 1 and n_bookings(db) == 0           # never partially allocated
    for s in (a, b, c):                                                    # every member charged
        f = db.get(StudentFairness, s.id)
        assert f.consecutive_failures == 1 and f.total_failures == 1
    assert db.scalar(select(func.count()).select_from(TeamBookingRequest)) == 2   # carried forward
    # now capacity exists
    slot.capacity = 3; db.commit()
    r2 = sch.current_round(db)
    out = sch.run_round(db, r2.id, now=utcnow())
    assert out["team_allocated"] == 1 and n_bookings(db, slot_id=slot.id) == 3
    for s in (a, b, c):
        assert db.get(StudentFairness, s.id).total_allocations == 1
    assert db.scalar(select(func.count()).select_from(AllocationHistory).where(
        AllocationHistory.outcome == "allocated")) == 3


def test_consecutive_block_atomic(db):
    set_policy(db, {"first_time_quota": 0.0})
    lab = mk_lab(db)
    s1, s2 = mk_slot(db, lab, 24), mk_slot(db, lab, 25)         # adjacent
    s3 = mk_slot(db, lab, 40)                                    # no neighbour
    a = mk_student(db, 1)
    team = mk_team(db, a, [])
    r = open_round(db)
    tm.submit_team_request(db, a, team.id, [s3.id, s1.id], consecutive_slots=2); db.commit()
    sch.run_round(db, r.id)
    assert sorted(b.slot_id for b in db.scalars(select(Booking))) == [s1.id, s2.id]
    # block with a full second slot -> whole request fails
    b_ = mk_student(db, 2); lab2 = mk_lab(db, "L2")
    t1, t2 = mk_slot(db, lab2, 50), mk_slot(db, lab2, 51, cap=1)
    db.add(Booking(student_id=mk_student(db, 9).id, slot_id=t2.id)); db.commit()
    team2 = mk_team(db, b_, [], "T2")
    r2 = sch.current_round(db) or open_round(db)
    tm.submit_team_request(db, b_, team2.id, [t1.id], consecutive_slots=2); db.commit()
    sch.run_round(db, r2.id, now=utcnow())
    assert n_bookings(db, student_id=b_.id) == 0


def test_team_priority_uses_best_served_member_and_blocks_quota_bypass(db):
    a, b = mk_student(db, 1), mk_student(db, 2)
    fa = sch.get_fairness(db, a.id); fa.missed_previous, fa.consecutive_failures = True, 5
    fb = sch.get_fairness(db, b.id); fb.total_allocations = 0
    lab = mk_lab(db); slot = mk_slot(db, lab)
    team = mk_team(db, a, [b])
    r = open_round(db)
    tr, _ = tm.submit_team_request(db, a, team.id, [slot.id]); db.commit()
    cands, _, _ = tm.build_team_candidates(db, [tr], {slot.id: slot}, 1, 0, "lexicographic")
    # b is the best-served member (no failures): team does NOT inherit a's high priority
    assert cands[0].missed_prev is False and cands[0].consecutive == 0
    assert cands[0].seats == 2 and cands[0].blocks == [(slot.id,)]


def test_team_rules_leader_size_freeze_conflicts(db):
    set_policy(db, {"team_max_size": 2})
    lab = mk_lab(db); slot = mk_slot(db, lab, cap=5)
    a, b, c = (mk_student(db, i) for i in (1, 2, 3))
    team = mk_team(db, a, [b])
    with pytest.raises(DomainError, match="maximum"):
        tm.invite(db, a, team.id, c.email)
    with pytest.raises(DomainError, match="leader"):
        tm.invite(db, b, team.id, c.email)
    open_round(db)
    tm.submit_team_request(db, a, team.id, [slot.id]); db.commit()
    with pytest.raises(DomainError, match="frozen"):
        tm.remove_member(db, a, team.id, b.id)
    with pytest.raises(DomainError, match="part of a waiting team"):
        sch.submit_request(db, b, [slot.id])                  # cannot also queue individually


def test_team_cancel_releases_every_seat_to_waitlist(db):
    set_policy(db, {"first_time_quota": 0.0})
    lab = mk_lab(db); slot = mk_slot(db, lab, cap=2)
    a, b, w = (mk_student(db, i) for i in (1, 2, 3))
    team = mk_team(db, a, [b])
    r = open_round(db)
    tr, _ = tm.submit_team_request(db, a, team.id, [slot.id]); db.commit()
    sch.run_round(db, r.id)
    w_req, _ = sch.submit_request(db, w, [slot.id]); db.commit()            # waits in round 2
    with pytest.raises(DomainError, match="team booking"):
        sch.cancel_booking(db, a, db.scalar(select(Booking.id).where(Booking.student_id == a.id)))
    ids = tm.cancel_team_booking(db, a, tr.id); db.commit()
    assert n_bookings(db) == 0 and len(ids) == 2
    res = [sch.handle_event(db, e) for e in ids]
    assert any(x["reallocated_to"] == w.id for x in res) and n_bookings(db, student_id=w.id) == 1


# ----------------------------------------------------------------- waitlist offers
def _offer_setup(db, window=15):
    set_policy(db, {"first_time_quota": 0.0, "offer_window_minutes": window})
    lab = mk_lab(db); slot = mk_slot(db, lab, cap=1)
    winner, w1, w2 = (mk_student(db, i) for i in (1, 2, 3))
    r = open_round(db)
    for s in (winner, w1, w2):
        sch.submit_request(db, s, [slot.id])
    db.commit()
    sch.run_round(db, r.id)
    won = db.scalar(select(Booking))
    stu = next(s for s in (winner, w1, w2) if s.id == won.student_id)
    waiting = [s for s in (winner, w1, w2) if s.id != stu.id]
    f = db.get(StudentFairness, waiting[0].id); f.consecutive_failures = 9; db.commit()  # waiting[0] ranks first
    return slot, stu, waiting, won


def test_offer_hold_decline_cascade_and_accept(db):
    slot, stu, (first, second), won = _offer_setup(db)
    ev = sch.cancel_booking(db, stu, won.id); db.commit()
    res = sch.handle_event(db, ev.id)
    assert res["offered_to"] == first.id and res["reallocated_to"] is None
    assert sch.remaining_capacity(db, [slot.id])[slot.id] == 0               # seat is HELD, not bookable
    off = db.scalar(select(Offer))
    nxt = av.decline_offer(db, first, off.id); db.commit()
    res2 = sch.handle_event(db, nxt)
    assert res2["offered_to"] == second.id                                   # next eligible, not the decliner
    off2 = db.scalars(select(Offer).where(Offer.student_id == second.id)).one()
    with pytest.raises(DomainError):
        av.accept_offer(db, first, off2.id)                                  # someone else's offer
    av.accept_offer(db, second, off2.id); db.commit()
    assert n_bookings(db, student_id=second.id, slot_id=slot.id) == 1
    with pytest.raises(DomainError):
        av.accept_offer(db, second, off2.id)                                 # no double acceptance
    assert n_bookings(db, slot_id=slot.id) == 1


def test_offer_expiry_cascades(db):
    slot, stu, (first, second), won = _offer_setup(db, window=10)
    ev = sch.cancel_booking(db, stu, won.id); db.commit()
    sch.handle_event(db, ev.id)
    later = utcnow() + timedelta(minutes=11)
    evs = av.expire_offers(db, later); db.commit()
    assert len(evs) == 1 and db.scalar(select(Offer.status).where(Offer.student_id == first.id)) == "expired"
    with pytest.raises(DomainError):
        av.accept_offer(db, first, db.scalar(select(Offer.id).where(Offer.student_id == first.id)), later)
    res = sch.handle_event(db, evs[0], later)
    assert res["offered_to"] == second.id


def test_auto_accept_skips_offer_window(db):
    slot, stu, (first, second), won = _offer_setup(db)
    av.set_auto_accept(db, first, True); db.commit()
    ev = sch.cancel_booking(db, stu, won.id); db.commit()
    res = sch.handle_event(db, ev.id)
    assert res["reallocated_to"] == first.id and n_bookings(db, student_id=first.id) == 1
    assert db.scalar(select(func.count()).select_from(Offer)) == 0


# ----------------------------------------------------------------- attendance confirmation
def test_confirmation_flow_and_policy_gated_release(db):
    set_policy(db, {"confirmation_enabled": True, "confirmation_lead_hours": 24, "confirmation_window_hours": 4,
                    "grace_minutes": 60, "release_unconfirmed": False, "first_time_quota": 0.0})
    lab = mk_lab(db); slot = mk_slot(db, lab, hours_from_now=30)
    a, w = mk_student(db, 1), mk_student(db, 2)
    b = Booking(student_id=a.id, slot_id=slot.id); db.add(b); db.commit()
    now = utcnow()
    assert av.process_confirmations(db, now)["requested"] == 0                # not yet within lead time
    t1 = now + timedelta(hours=7)
    assert av.process_confirmations(db, t1)["requested"] == 1
    t2 = t1 + timedelta(hours=5)
    assert av.process_confirmations(db, t2)["at_risk"] == 1
    assert db.get(Booking, b.id).attendance_state == "at_risk"
    t3 = t2 + timedelta(hours=3)                                              # grace over, policy forbids release
    assert av.process_confirmations(db, t3)["released"] == 0 and db.get(Booking, b.id).status == "confirmed"
    set_policy(db, {"release_unconfirmed": True}); db.commit()
    open_round(db, minutes=500); sch.submit_request(db, w, [slot.id]); db.commit()
    out = av.process_confirmations(db, t3); db.commit()
    assert out["released"] == 1 and db.get(Booking, b.id).status == "cancelled"
    res = sch.handle_event(db, out["events"][0], t3)
    assert res["reallocated_to"] == w.id                                      # waitlist gets the capacity


def test_confirming_attendance_stops_the_clock(db):
    set_policy(db, {"confirmation_enabled": True, "release_unconfirmed": True, "grace_minutes": 0,
                    "confirmation_window_hours": 0})
    lab = mk_lab(db); slot = mk_slot(db, lab, hours_from_now=10)
    a = mk_student(db, 1)
    b = Booking(student_id=a.id, slot_id=slot.id); db.add(b); db.commit()
    now = utcnow()
    av.process_confirmations(db, now); db.commit()
    av.confirm_attendance(db, a, b.id); db.commit()
    out = av.process_confirmations(db, now + timedelta(hours=2))
    assert out["released"] == 0 and db.get(Booking, b.id).attendance_state == "confirmed"
    with pytest.raises(DomainError):
        av.confirm_attendance(db, a, b.id)


# ----------------------------------------------------------------- aging + partial team allocation
def test_aging_protection_tier_outranks_missed_previous():
    from app.scheduler_core import Candidate, rank
    veteran = Candidate(1, missed_prev=False, consecutive=4)      # long wait but did not miss the previous round
    fresh = Candidate(2, missed_prev=True, consecutive=1)
    assert rank([fresh, veteran], seed=1)[0].student_id == 2      # default lexicographic: missed-previous first
    veteran.aged = True                                           # optional aging tier switched on by policy
    assert rank([fresh, veteran], seed=1)[0].student_id == 1


def test_aging_policy_flows_from_fairness_state(db):
    set_policy(db, {"aging_threshold_rounds": 3, "first_time_quota": 0.0})
    lab = mk_lab(db); slot = mk_slot(db, lab)
    a, b = mk_student(db, 1), mk_student(db, 2)
    fa = sch.get_fairness(db, a.id); fa.consecutive_failures = 3        # aged, not missed previous
    fb = sch.get_fairness(db, b.id); fb.missed_previous, fb.consecutive_failures = True, 1
    r = open_round(db)
    sch.submit_request(db, a, [slot.id]); sch.submit_request(db, b, [slot.id]); db.commit()
    sch.run_round(db, r.id)
    assert db.scalar(select(Booking)).student_id == a.id                # protection tier wins


def test_partial_team_allocation_is_opt_in(db):
    set_policy(db, {"first_time_quota": 0.0, "allow_partial_team_allocation": True})
    lab = mk_lab(db); slot = mk_slot(db, lab, cap=2)
    a, b, c = (mk_student(db, i) for i in (1, 2, 3))
    fc = sch.get_fairness(db, c.id); fc.missed_previous, fc.consecutive_failures = True, 3   # c outranks within team
    team = mk_team(db, a, [b, c])
    r = open_round(db)
    tm.submit_team_request(db, a, team.id, [slot.id]); db.commit()
    out = sch.run_round(db, r.id)
    assert out["team_allocated"] == 1
    seated = {x.student_id for x in db.scalars(select(Booking))}
    assert len(seated) == 2 and c.id in seated                          # highest-priority members get the seats
    left_out = ({a.id, b.id, c.id} - seated).pop()
    assert db.get(StudentFairness, left_out).consecutive_failures >= 1   # charged a failure, history intact
    assert db.scalar(select(func.count()).select_from(AllocationHistory).where(
        AllocationHistory.student_id == left_out, AllocationHistory.outcome == "unsuccessful")) == 1
