"""Physical seats, TeamSync (both variants) and the repaired FlexiSlot, against a real database."""
from datetime import timedelta
import pytest
from sqlalchemy import select, func
from app import exchange as fx, scheduling as sch, seats as st, teams as tm
from app import teamsync_consecutive as tsc, teamsync_nearby as tsn
from app.common import DomainError, set_policy
from app.models import Booking, Exchange, ExchangeHistory, Seat, TeamBooking, utcnow
from app.seat_groups import build_graph, components, find_group, validate_group
from .conftest import mk_lab, mk_slot, mk_student, open_round


def confirmed(db, **kw):
    q = select(func.count()).select_from(Booking).where(Booking.status == "confirmed")
    for k, v in kw.items():
        q = q.where(getattr(Booking, k) == v)
    return db.scalar(q)


def seat_lab(db, rows=2, cols=4, name="SeatLab", aisle_after=()):
    lab = mk_lab(db, name)
    st.generate_grid(db, lab.id, rows, cols, list(aisle_after))
    db.commit()
    return lab


def seat_id(db, lab, label):
    return db.scalar(select(Seat.id).where(Seat.lab_id == lab.id, Seat.label == label))


def mk_team(db, leader, others, name="T"):
    t = tm.create_team(db, leader, name)
    for o in others:
        tm.invite(db, leader, t.id, o.email)
        tm.respond_invite(db, o, t.id, True)
    db.commit()
    return t


# ============================================================== pure spatial algorithm
def grid(rows, cols, taken=(), gap_after_col=None):
    out, i = [], 0
    for r in range(rows):
        for c in range(cols):
            x = c + (1 if gap_after_col is not None and c > gap_after_col else 0)
            i += 1
            if (r, c) not in taken:
                out.append((i, r, x))
    return out


def test_find_group_prefers_compact_block():
    free = grid(3, 4)
    res = find_group(free, 4)
    pos = {s[0]: (s[1], s[2]) for s in free}
    pts = [pos[i] for i in res["ids"]]
    assert res["mode"] == "adjacent"
    assert max(p[0] for p in pts) - min(p[0] for p in pts) == 1      # a 2x2 square, not a 1x4 line
    assert max(p[1] for p in pts) - min(p[1] for p in pts) == 1


def test_find_group_respects_occupied_seats_and_aisles():
    # row 0 fully taken except two seats separated by the aisle: no adjacent pair
    free = grid(1, 4, taken={(0, 1), (0, 2)}, gap_after_col=1)
    assert find_group(free, 2)["ids"] is None
    assert find_group(free, 2)["largest_component"] == 1
    near = find_group(free, 2, max_distance=4.0)
    assert near["mode"] == "nearby" and len(near["ids"]) == 2


def test_four_vs_eight_adjacency():
    free = [(1, 0, 0), (2, 1, 1)]                     # diagonal neighbours only
    assert find_group(free, 2, adjacency=8)["ids"] is not None
    assert find_group(free, 2, adjacency=4)["ids"] is None


def test_components_bfs_and_validate_group():
    free = grid(2, 3)
    g = build_graph(free, 4)
    assert len(set(components(g).values())) == 1
    assert validate_group([1, 2], free) == "adjacent"
    with pytest.raises(ValueError):
        validate_group([1, 6], free, adjacency=4)          # (0,0) and (1,2) are not connected among themselves
    with pytest.raises(ValueError):
        validate_group([1, 99], free)


def test_group_is_always_connected_when_adjacent_mode():
    import random
    rng = random.Random(7)
    for _ in range(200):
        full = grid(5, 6)
        free = [s for s in full if rng.random() > 0.35]
        k = rng.randint(2, 5)
        res = find_group(free, k)
        if res["ids"]:
            sub = [s for s in free if s[0] in set(res["ids"])]
            assert len(res["ids"]) == k == len(set(res["ids"]))
            assert len(set(components(build_graph(sub)).values())) == 1


# ============================================================== seat layout & direct booking
def test_grid_and_direct_seat_booking_prevents_double_booking(db):
    lab = seat_lab(db)
    slot = mk_slot(db, lab, cap=8)
    a, b = mk_student(db, 1), mk_student(db, 2)
    s_a1 = seat_id(db, lab, "A1")
    bk = st.book_seat(db, a, slot.id, s_a1); db.commit()
    assert bk.seat_id == s_a1
    with pytest.raises(DomainError, match="already booked"):
        st.book_seat(db, b, slot.id, s_a1)
    db.rollback()
    with pytest.raises(DomainError, match="already hold"):
        st.book_seat(db, a, slot.id, seat_id(db, lab, "A2"))
    db.rollback()
    auto = st.book_seat(db, b, slot.id, None); db.commit()
    assert auto.seat_id and auto.seat_id != s_a1
    m = st.seat_map(db, slot, a.id)
    states = {x["label"]: x["state"] for x in m["seats"]}
    assert states["A1"] == "mine" and list(states.values()).count("taken") == 1 and m["remaining"] == 6


def test_capacity_cannot_exceed_seats_and_aisle_layout(db):
    lab = seat_lab(db, 1, 4, aisle_after=[2])
    cols = [s.col for s in db.scalars(select(Seat).where(Seat.lab_id == lab.id).order_by(Seat.col))]
    assert cols == [0, 1, 3, 4]                                 # physical gap after the 2nd seat
    from app.admin_ops import check_capacity_vs_seats
    with pytest.raises(DomainError, match="exceeds"):
        check_capacity_vs_seats(db, lab.id, 5)


def test_booking_limits_and_queue_protection(db):
    set_policy(db, {"max_active_bookings_per_student": 2, "max_booking_hours_per_week": 100})
    lab = seat_lab(db)
    slots = [mk_slot(db, lab, 24 + 2 * i, cap=8) for i in range(3)]
    a = mk_student(db, 1)
    st.book_seat(db, a, slots[0].id, None); st.book_seat(db, a, slots[1].id, None); db.commit()
    with pytest.raises(DomainError, match="booking limit"):
        st.book_seat(db, a, slots[2].id, None)
    db.rollback()
    set_policy(db, {"max_active_bookings_per_student": 10, "max_booking_hours_per_week": 2}); db.commit()
    with pytest.raises(DomainError, match="weekly limit"):
        st.book_seat(db, a, slots[2].id, None)
    db.rollback()
    # queue protection: one free seat left and one waiting request ranks the slot -> reserved
    set_policy(db, {"max_booking_hours_per_week": 100}); db.commit()
    small = mk_slot(db, lab, 60, cap=1)
    w, c = mk_student(db, 2), mk_student(db, 3)
    open_round(db, minutes=600)
    sch.submit_request(db, w, [small.id]); db.commit()
    with pytest.raises(DomainError, match="fairness queue"):
        st.book_seat(db, c, small.id, None)
    db.rollback()
    set_policy(db, {"direct_booking_respect_queue": False}); db.commit()
    st.book_seat(db, c, small.id, None); db.commit()
    assert confirmed(db, slot_id=small.id) == 1


def test_timetable_conflict_blocks_direct_booking(db):
    lab = seat_lab(db)
    slot = mk_slot(db, lab, cap=4)
    a = mk_student(db, 1)
    sch.add_unavailable(db, a, slot.start_time, slot.end_time, "Exam"); db.commit()
    with pytest.raises(DomainError, match="time conflict"):
        st.book_seat(db, a, slot.id, None)


def test_cancellation_deadline(db):
    set_policy(db, {"cancellation_deadline_hours": 48})
    lab = seat_lab(db)
    slot = mk_slot(db, lab, 24, cap=4)
    a = mk_student(db, 1)
    b = st.book_seat(db, a, slot.id, None); db.commit()
    with pytest.raises(DomainError, match="cannot be cancelled"):
        sch.cancel_booking(db, a, b.id)
    admin = mk_student(db, 99, role="admin")
    sch.cancel_booking(db, admin, b.id, by_admin=True); db.commit()     # admins may override
    assert db.get(Booking, b.id).status == "cancelled"


def test_round_allocation_assigns_distinct_seats(db):
    set_policy(db, {"first_time_quota": 0.0})
    lab = seat_lab(db, 1, 3)
    slot = mk_slot(db, lab, cap=3)
    studs = [mk_student(db, i) for i in range(4)]
    r = open_round(db)
    for s in studs:
        sch.submit_request(db, s, [slot.id])
    db.commit()
    out = sch.run_round(db, r.id)
    assert out["allocated"] == 3 and out["unsuccessful"] == 1
    seats_ = [b.seat_id for b in db.scalars(select(Booking).where(Booking.status == "confirmed"))]
    assert len(seats_) == 3 and None not in seats_ and len(set(seats_)) == 3


# ============================================================== TeamSync variant 1: consecutive slots
def test_consecutive_block_books_every_member_every_slot_same_seat(db):
    lab = seat_lab(db, 2, 3)
    s1, s2, s3 = (mk_slot(db, lab, 24 + i, cap=6) for i in range(3))
    a, b, c = (mk_student(db, i) for i in (1, 2, 3))
    team = mk_team(db, a, [b, c])
    tb, created = tsc.book_consecutive(db, a, team.id, start_slot_id=s1.id, count=3, idem_key="k1"); db.commit()
    assert created and tb.kind == "consecutive" and tb.slot_ids == [s1.id, s2.id, s3.id]
    assert confirmed(db, team_booking_id=tb.id) == 9
    assert tb.detail["seat_continuity"] is True
    for m in (a, b, c):                                          # same seat in all three slots
        assert len({x.seat_id for x in db.scalars(select(Booking).where(Booking.student_id == m.id))}) == 1
    again, created2 = tsc.book_consecutive(db, a, team.id, start_slot_id=s1.id, count=3, idem_key="k1")
    assert again.id == tb.id and created2 is False               # idempotent retry


def test_consecutive_rejects_gaps_and_is_atomic_on_partial_capacity(db):
    lab = seat_lab(db, 1, 4)
    s1 = mk_slot(db, lab, 24, cap=4)
    s2 = mk_slot(db, lab, 25, cap=4)
    s_gap = mk_slot(db, lab, 27, cap=4)
    a, b, c = (mk_student(db, i) for i in (1, 2, 3))
    team = mk_team(db, a, [b])
    with pytest.raises(DomainError, match="gap"):
        tsc.book_consecutive(db, a, team.id, slot_ids=[s1.id, s_gap.id])
    db.rollback()
    with pytest.raises(DomainError, match="only 2 consecutive"):
        tsc.book_consecutive(db, a, team.id, start_slot_id=s1.id, count=3)
    db.rollback()
    # fill s2 so that only one seat is left: a 2-person block must write NOTHING
    for i in range(3):
        st.book_seat(db, mk_student(db, 10 + i), s2.id, None)
    db.commit()
    with pytest.raises(DomainError, match="needs 2"):
        tsc.book_consecutive(db, a, team.id, start_slot_id=s1.id, count=2)
    db.rollback()
    assert confirmed(db, slot_id=s1.id) == 0 and db.scalar(select(func.count()).select_from(TeamBooking)) == 0
    # a member conflict also aborts everything
    sch.add_unavailable(db, b, s1.start_time, s1.end_time, "Lecture"); db.commit()
    with pytest.raises(DomainError, match="member"):
        tsc.book_consecutive(db, a, team.id, slot_ids=[s1.id])
    db.rollback()
    assert confirmed(db, slot_id=s1.id) == 0


def test_only_leader_books_and_cancel_releases_to_waitlist(db):
    set_policy(db, {"first_time_quota": 0.0, "direct_booking_respect_queue": False})
    lab = seat_lab(db, 1, 2)
    s1 = mk_slot(db, lab, 30, cap=2)
    a, b, w = (mk_student(db, i) for i in (1, 2, 3))
    team = mk_team(db, a, [b])
    with pytest.raises(DomainError, match="leader"):
        tsc.book_consecutive(db, b, team.id, slot_ids=[s1.id])
    db.rollback()
    tb, _ = tsc.book_consecutive(db, a, team.id, slot_ids=[s1.id]); db.commit()
    open_round(db, minutes=600)
    sch.submit_request(db, w, [s1.id]); db.commit()
    with pytest.raises(DomainError, match="team booking"):
        sch.cancel_booking(db, b, db.scalar(select(Booking.id).where(Booking.student_id == b.id)))
    db.rollback()
    ids = tm.cancel_group_booking(db, a, tb.id); db.commit()
    assert len(ids) == 2 and confirmed(db, team_booking_id=tb.id) == 0
    res = [sch.handle_event(db, e) for e in ids]
    assert any(x["reallocated_to"] == w.id for x in res)
    assert db.scalar(select(Booking.seat_id).where(Booking.student_id == w.id)) is not None


# ============================================================== TeamSync variant 2: nearby seats
def test_nearby_books_connected_group(db):
    lab = seat_lab(db, 2, 4)
    slot = mk_slot(db, lab, cap=8)
    a, b, c, d = (mk_student(db, i) for i in (1, 2, 3, 4))
    team = mk_team(db, a, [b, c, d])
    pv = tsn.preview(db, a, team.id, slot.id)
    assert pv["mode"] == "adjacent" and len(pv["seat_ids"]) == 4
    tb, _ = tsn.book_nearby(db, a, team.id, slot.id); db.commit()
    seats_ = list(db.scalars(select(Seat).join(Booking, Booking.seat_id == Seat.id)
                             .where(Booking.team_booking_id == tb.id)))
    assert len(seats_) == 4 and tb.detail["mode"] == "adjacent"
    sub = [(s.id, s.row, s.col) for s in seats_]
    assert len(set(components(build_graph(sub)).values())) == 1


def test_nearby_fails_on_fragmented_layout_unless_nearby_mode(db):
    lab = seat_lab(db, 1, 5)
    slot = mk_slot(db, lab, cap=5)
    for lbl, n in (("A2", 10), ("A4", 11)):                   # free: A1 A3 A5 (no two adjacent)
        st.book_seat(db, mk_student(db, n), slot.id, seat_id(db, lab, lbl))
    db.commit()
    a, b = mk_student(db, 1), mk_student(db, 2)
    team = mk_team(db, a, [b])
    with pytest.raises(DomainError, match="largest free group has 1"):
        tsn.book_nearby(db, a, team.id, slot.id)
    db.rollback()
    tb, _ = tsn.book_nearby(db, a, team.id, slot.id, allow_nearby=True); db.commit()
    assert tb.detail["mode"] == "nearby" and confirmed(db, team_booking_id=tb.id) == 2


def test_nearby_validates_hand_picked_seats(db):
    lab = seat_lab(db, 2, 4)
    slot = mk_slot(db, lab, cap=8)
    a, b = mk_student(db, 1), mk_student(db, 2)
    team = mk_team(db, a, [b])
    with pytest.raises(DomainError, match="not next to each other"):
        tsn.book_nearby(db, a, team.id, slot.id, [seat_id(db, lab, "A1"), seat_id(db, lab, "A4")])
    db.rollback()
    with pytest.raises(DomainError, match="exactly 2"):
        tsn.book_nearby(db, a, team.id, slot.id, [seat_id(db, lab, "A1")])
    db.rollback()
    tb, _ = tsn.book_nearby(db, a, team.id, slot.id, [seat_id(db, lab, "A1"), seat_id(db, lab, "B2")]); db.commit()
    labels = {v["label"] for v in tb.detail["assignment"].values()}
    assert labels == {"A1", "B2"}                              # diagonal neighbours (8-adjacency)


def test_variants_are_independent_records(db):
    lab = seat_lab(db, 2, 4)
    s1, s2 = mk_slot(db, lab, 24, cap=8), mk_slot(db, lab, 25, cap=8)
    s3 = mk_slot(db, lab, 40, cap=8)
    a, b = mk_student(db, 1), mk_student(db, 2)
    team = mk_team(db, a, [b])
    t1, _ = tsc.book_consecutive(db, a, team.id, slot_ids=[s1.id, s2.id])
    t2, _ = tsn.book_nearby(db, a, team.id, s3.id)
    db.commit()
    assert (t1.kind, t2.kind) == ("consecutive", "nearby")
    assert {x.source for x in db.scalars(select(Booking))} == {"team_consecutive", "team_nearby"}


# ============================================================== FlexiSlot (repaired)
def _booked(db, lab, n):
    slots = [mk_slot(db, lab, 30 + 3 * i, cap=4) for i in range(n)]
    studs = [mk_student(db, 100 + i) for i in range(n)]
    bks = [st.book_seat(db, studs[i], slots[i].id, None) for i in range(n)]
    db.commit()
    return studs, slots, bks


def test_direct_exchange_moves_slot_and_seat(db):
    lab = seat_lab(db, 1, 4)
    (a, b), (sa, sb), (ba, bb) = _booked(db, lab, 2)
    seat_a, seat_b = ba.seat_id, bb.seat_id
    fx.create_listing(db, a, ba.id, [sb.id])
    ex = fx.request_direct(db, b, bb.id, ba.id); db.commit()
    assert ex.expires_at is not None
    ex = fx.consent(db, a, ex.id); db.commit()
    assert ex.status == "executed"
    db.refresh(ba); db.refresh(bb)
    assert (ba.slot_id, ba.seat_id) == (sb.id, seat_b) and (bb.slot_id, bb.seat_id) == (sa.id, seat_a)


def test_circular_exchange_three_students_with_seats(db):
    lab = seat_lab(db, 1, 4)
    studs, slots, bks = _booked(db, lab, 3)
    before = [(b.slot_id, b.seat_id) for b in bks]
    for i in range(3):
        fx.create_listing(db, studs[i], bks[i].id, [slots[(i + 1) % 3].id])
    db.commit()
    cyc = fx.discover_cycles(db, studs[0])
    assert cyc == [[bks[0].id, bks[1].id, bks[2].id]]
    ex = fx.propose_cycle(db, studs[0], cyc[0]); db.commit()
    assert ex.kind == "cycle"
    fx.consent(db, studs[1], ex.id); db.commit()
    assert db.get(Exchange, ex.id).status == "pending"           # not until EVERY participant consents
    fx.consent(db, studs[2], ex.id); db.commit()
    for i, b in enumerate(bks):
        db.refresh(b)
        assert (b.slot_id, b.seat_id) == before[(i + 1) % 3]
    assert db.scalar(select(func.count()).select_from(ExchangeHistory)) == 3


def test_proposer_cancel_reject_and_expiry(db):
    lab = seat_lab(db, 1, 4)
    (a, b), (sa, sb), (ba, bb) = _booked(db, lab, 2)
    fx.create_listing(db, a, ba.id)
    ex = fx.request_direct(db, b, bb.id, ba.id); db.commit()
    with pytest.raises(DomainError, match="identical"):
        fx.request_direct(db, b, bb.id, ba.id)
    db.rollback()
    with pytest.raises(DomainError, match="only the proposer"):
        fx.cancel(db, a, ex.id)
    db.rollback()
    fx.cancel(db, b, ex.id); db.commit()
    assert db.get(Exchange, ex.id).status == "cancelled"
    ex2 = fx.request_direct(db, b, bb.id, ba.id); db.commit()
    fx.reject(db, a, ex2.id); db.commit()
    assert db.get(Exchange, ex2.id).status == "rejected"
    ex3 = fx.request_direct(db, b, bb.id, ba.id); db.commit()
    assert fx.expire_exchanges(db, utcnow() + timedelta(days=2)) == 1; db.commit()
    assert db.get(Exchange, ex3.id).status == "expired"
    assert fx.consent(db, a, ex3.id).status == "expired"
    db.refresh(ba)
    assert ba.slot_id == sa.id                                    # nothing moved


def test_executed_exchange_invalidates_competing_proposals(db):
    lab = seat_lab(db, 1, 4)
    (a, b, c), slots, (ba, bb, bc) = _booked(db, lab, 3)
    fx.create_listing(db, a, ba.id); db.commit()
    e1 = fx.request_direct(db, b, bb.id, ba.id)
    e2 = fx.request_direct(db, c, bc.id, ba.id); db.commit()
    fx.consent(db, a, e1.id); db.commit()
    assert db.get(Exchange, e1.id).status == "executed"
    assert db.get(Exchange, e2.id).status == "failed"


def test_exchange_frequency_limit_uses_rolling_window(db):
    set_policy(db, {"exchange_max_per_student": 1, "exchange_window_days": 7})
    lab = seat_lab(db, 1, 4)
    (a, b), (sa, sb), (ba, bb) = _booked(db, lab, 2)
    fx.create_listing(db, a, ba.id)
    fx.consent(db, a, fx.request_direct(db, b, bb.id, ba.id).id); db.commit()
    fx.create_listing(db, a, ba.id); db.commit()
    with pytest.raises(DomainError, match="frequency"):
        fx.request_direct(db, b, bb.id, ba.id)
    db.rollback()
    for h in db.scalars(select(ExchangeHistory)):
        h.created_at = utcnow() - timedelta(days=8)               # outside the window
    db.commit()
    assert fx.request_direct(db, b, bb.id, ba.id).status == "pending"


def test_cancel_fails_pending_exchange_immediately(db):
    set_policy(db, {"cancellation_deadline_hours": 0})
    lab = seat_lab(db, 1, 4)
    (a, b), _, (ba, bb) = _booked(db, lab, 2)
    fx.create_listing(db, a, ba.id)
    ex = fx.request_direct(db, b, bb.id, ba.id); db.commit()
    sch.cancel_booking(db, b, bb.id); db.commit()
    assert db.get(Exchange, ex.id).status == "failed"
