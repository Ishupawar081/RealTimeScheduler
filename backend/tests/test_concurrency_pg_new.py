"""Lock-level races for seat booking, TeamSync, the allocation scheduler lease and GPU claims.
PostgreSQL only (real row locks, real parallel transactions):  TEST_DATABASE_URL=postgresql+psycopg2://... pytest"""
import os, threading
from datetime import timedelta
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from app import autoalloc, gpu, scheduling as sch, seats as st, teams as tm
from app import teamsync_consecutive as tsc, teamsync_nearby as tsn
from app.common import set_policy
from app.db import Base
from app.models import (AllocationRun, Booking, GpuAllocation, GpuDevice, Lab, LabSlot, Seat, Student,
                        TrainingJob, utcnow)

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="needs PostgreSQL")


@pytest.fixture()
def S():
    eng = create_engine(URL, pool_size=40, max_overflow=10)
    Base.metadata.drop_all(eng); Base.metadata.create_all(eng)
    yield sessionmaker(eng, expire_on_commit=False)
    eng.dispose()


def race(n, fn):
    out, lock, gate = [], threading.Lock(), threading.Barrier(n)

    def go(i):
        gate.wait()                                   # release all threads at the same instant
        try:
            r = fn(i)
        except Exception as e:  # noqa
            r = e
        with lock:
            out.append(r)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    [t.start() for t in ts]; [t.join() for t in ts]
    return out


def seed(S, n_students, rows=2, cols=4, n_slots=1, cap=None):
    with S() as db:
        set_policy(db, {"first_time_quota": 0.0, "direct_booking_respect_queue": False,
                        "max_active_bookings_per_student": 50, "max_booking_hours_per_week": 100})
        lab = Lab(name="L"); db.add(lab); db.flush()
        st.generate_grid(db, lab.id, rows, cols)
        base = (utcnow() + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
        for i in range(n_slots):
            s = base + timedelta(hours=i)
            db.add(LabSlot(lab_id=lab.id, start_time=s, end_time=s + timedelta(hours=1), capacity=cap or rows * cols))
        for i in range(n_students):
            db.add(Student(email=f"s{i}@x", name=f"S{i}", password_hash="x"))
        db.commit()
        return lab.id


def book(S, i, slot_id, seat_id):
    with S() as db:
        try:
            b = st.book_seat(db, db.get(Student, i + 1), slot_id, seat_id)
            db.commit()
            return b.id
        except Exception:
            db.rollback()
            raise


def test_thirty_students_one_seat(S):
    seed(S, 30)
    with S() as db:
        slot_id = db.scalar(select(LabSlot.id)); seat = db.scalar(select(Seat.id).where(Seat.label == "A1"))
    res = race(30, lambda i: book(S, i, slot_id, seat))
    assert sum(isinstance(r, int) for r in res) == 1
    with S() as db:
        assert db.scalar(select(func.count()).select_from(Booking).where(Booking.seat_id == seat,
                                                                         Booking.status == "confirmed")) == 1


def test_any_seat_rush_never_exceeds_capacity_or_duplicates_seats(S):
    seed(S, 40, rows=2, cols=4, cap=6)                     # 8 physical seats, capacity 6
    with S() as db:
        slot_id = db.scalar(select(LabSlot.id))
    res = race(40, lambda i: book(S, i, slot_id, None))
    ok = [r for r in res if isinstance(r, int)]
    assert len(ok) == 6
    with S() as db:
        seats = list(db.scalars(select(Booking.seat_id).where(Booking.status == "confirmed")))
        assert len(seats) == 6 and len(set(seats)) == 6


def test_teams_and_individuals_race_for_the_same_block(S):
    seed(S, 12, rows=1, cols=4, n_slots=2)
    with S() as db:
        slots = list(db.scalars(select(LabSlot.id).order_by(LabSlot.start_time)))
        teams = []
        for t in range(3):                                # three 3-person teams want both slots (capacity 4)
            lead = db.get(Student, 3 * t + 1)
            team = tm.create_team(db, lead, f"T{t}")
            for k in (2, 3):
                o = db.get(Student, 3 * t + k)
                tm.invite(db, lead, team.id, o.email); tm.respond_invite(db, o, team.id, True)
            teams.append((lead.id, team.id))
        db.commit()

    def go(i):
        with S() as db:
            try:
                if i < 3:
                    lead, tid = teams[i]
                    tb, _ = tsc.book_consecutive(db, db.get(Student, lead), tid, slot_ids=slots)
                    db.commit()
                    return ("team", tb.id)
                b = st.book_seat(db, db.get(Student, 10 + i - 3), slots[1], None)
                db.commit()
                return ("solo", b.id)
            except Exception:
                db.rollback()
                raise
    res = race(6, go)
    with S() as db:
        for s in slots:
            n = db.scalar(select(func.count()).select_from(Booking).where(Booking.slot_id == s,
                                                                        Booking.status == "confirmed"))
            assert n <= 4
        teams_ok = [r for r in res if isinstance(r, tuple) and r[0] == "team"]
        assert len(teams_ok) <= 1                         # 3+3 > 4: at most one team fits
        for _, tbid in teams_ok:                          # and a successful team is complete in BOTH slots
            assert db.scalar(select(func.count()).select_from(Booking).where(Booking.team_booking_id == tbid)) == 6
        seats0 = list(db.scalars(select(Booking.seat_id).where(Booking.slot_id == slots[1], Booking.status == "confirmed")))
        assert len(seats0) == len(set(seats0))


def test_two_teams_race_for_adjacent_seats(S):
    seed(S, 8, rows=1, cols=5)
    with S() as db:
        slot = db.scalar(select(LabSlot.id))
        tids = []
        for t in range(2):
            lead = db.get(Student, 4 * t + 1)
            team = tm.create_team(db, lead, f"N{t}")
            for k in (2, 3):
                o = db.get(Student, 4 * t + k)
                tm.invite(db, lead, team.id, o.email); tm.respond_invite(db, o, team.id, True)
            tids.append((lead.id, team.id))
        db.commit()

    def go(i):
        with S() as db:
            try:
                tb, _ = tsn.book_nearby(db, db.get(Student, tids[i][0]), tids[i][1], slot)
                db.commit()
                return tb.id
            except Exception:
                db.rollback()
                raise
    res = race(2, go)
    assert sum(isinstance(r, int) for r in res) == 1       # 5 seats in a row: only one connected trio fits
    with S() as db:
        seats = list(db.scalars(select(Booking.seat_id).where(Booking.status == "confirmed")))
        assert len(seats) == 3 == len(set(seats))


def test_many_schedulers_one_run_at_a_time(S):
    seed(S, 20, rows=1, cols=2)
    with S() as db:
        slot = db.scalar(select(LabSlot.id))
        sch.create_round(db, utcnow() + timedelta(hours=5)); db.commit()
        for i in range(20):
            sch.submit_request(db, db.get(Student, i + 1), [slot])
        db.commit()

    def go(i):
        with S() as db:
            return autoalloc.run_cycle(db, "auto", owner=f"w{i}", now=utcnow() + timedelta(minutes=6))
    res = race(8, go)
    runs = [r for r in res if r is not None and not isinstance(r, Exception)]
    assert [r for r in res if isinstance(r, Exception)] == []
    assert len(runs) == 1 and runs[0].allocated == 2       # one lease winner; others skipped silently
    with S() as db:
        assert db.scalar(select(func.count()).select_from(Booking).where(Booking.status == "confirmed")) == 2
        assert db.scalar(select(func.count()).select_from(AllocationRun)) == 1


def test_gpu_claims_race(S):
    seed(S, 6, rows=1, cols=1)
    with S() as db:
        db.add_all([GpuDevice(name=f"g{i}", node="n", device_index=i, kind="cpu", status="online") for i in range(2)])
        db.commit()
        for i in range(6):
            gpu.submit_job(db, db.get(Student, i + 1), "j", "logistic_regression", {"epochs": 1})
        db.commit()
        devs = list(db.scalars(select(GpuDevice)))

    def go(i):
        with S() as db:
            job = db.get(TrainingJob, i + 1)
            return gpu.claim_job(db, job, f"runner{i}", [db.get(GpuDevice, devs[i % 2].id)], utcnow(), 30)
    res = race(6, go)
    assert sum(r is True for r in res) == 2                # one job per device, never more
    with S() as db:
        act = list(db.scalars(select(GpuAllocation.device_id).where(GpuAllocation.active.is_(True))))
        assert sorted(act) == sorted(d.id for d in devs)
