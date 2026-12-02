"""True lock-level races. Only meaningful on PostgreSQL:  TEST_DATABASE_URL=postgresql+psycopg2://... pytest"""
import os, threading
from datetime import timedelta
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from app import exchange as fx, scheduling as sch
from app.common import DomainError, set_policy
from app.db import Base
from app.models import Booking, Exchange, Lab, LabSlot, Student, utcnow

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="needs PostgreSQL")


@pytest.fixture()
def S():
    eng = create_engine(URL, pool_size=20)
    Base.metadata.drop_all(eng); Base.metadata.create_all(eng)
    yield sessionmaker(eng, expire_on_commit=False)
    eng.dispose()


def race(n, fn):
    out, lock = [], threading.Lock()
    def go(i):
        try:
            r = fn(i)
        except Exception as e:  # noqa
            r = e
        with lock:
            out.append(r)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    [t.start() for t in ts]; [t.join() for t in ts]
    return out


def seed(S, n_students, n_slots=1, cap=1):
    with S() as db:
        lab = Lab(name="L"); db.add(lab); db.flush()
        base = (utcnow() + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
        for i in range(n_slots):
            st = base + timedelta(hours=3 * i)
            db.add(LabSlot(lab_id=lab.id, start_time=st, end_time=st + timedelta(hours=1), capacity=cap))
        for i in range(n_students):
            db.add(Student(email=f"s{i}@x", name=f"S{i}", password_hash="x"))
        db.commit()
        set_policy(db, {"first_time_quota": 0.0}); db.commit()


def test_many_workers_one_round_no_double_booking(S):
    seed(S, 30, n_slots=3, cap=2)                                    # 30 students, 6 seats
    with S() as db:
        r = sch.create_round(db, utcnow() - timedelta(minutes=1)); db.commit()
        for i in range(30):
            sch.submit_request(db, db.get(Student, i + 1), [1, 2, 3]); db.commit()
    res = race(10, lambda i: sch.run_round(S(), r.id, f"w{i}"))
    assert sum(1 for x in res if isinstance(x, dict)) == 1          # exactly one worker ran it
    with S() as db:
        assert db.scalar(select(func.count()).select_from(Booking).where(Booking.status == "confirmed")) == 6
        per_slot = db.execute(select(Booking.slot_id, func.count()).group_by(Booking.slot_id)).all()
        assert all(c <= 2 for _, c in per_slot)


def test_last_slot_race_via_event_replay(S):
    seed(S, 6)
    with S() as db:
        r = sch.create_round(db, utcnow() - timedelta(minutes=1)); db.commit()
        for i in range(6):
            sch.submit_request(db, db.get(Student, i + 1), [1]); db.commit()
        sch.run_round(db, r.id)
        won = db.scalar(select(Booking))
        ev = sch.cancel_booking(db, db.get(Student, won.student_id), won.id); db.commit()
        eid = ev.id
    res = race(12, lambda i: sch.handle_event(S(), eid))
    assert sum(1 for x in res if isinstance(x, dict) and x["reallocated_to"]) == 1
    with S() as db:
        assert db.scalar(select(func.count()).select_from(Booking).where(
            Booking.status == "confirmed", Booking.slot_id == 1)) == 1


def test_two_exchanges_on_same_booking_only_one_wins(S):
    seed(S, 3, n_slots=3)
    with S() as db:
        ids = []
        for i in range(3):
            b = Booking(student_id=i + 1, slot_id=i + 1); db.add(b); db.flush(); ids.append(b.id)
        db.commit()
        a, b_, c = (db.get(Student, i) for i in (1, 2, 3))
        fx.create_listing(db, a, ids[0])
        e1 = fx.request_direct(db, b_, ids[1], ids[0]); e2 = fx.request_direct(db, c, ids[2], ids[0]); db.commit()
        e1id, e2id = e1.id, e2.id
    def consent(i):
        with S() as db:
            ex = fx.consent(db, db.get(Student, 1), (e1id, e2id)[i % 2]); db.commit()
            return ex.status
    res = race(6, consent)
    with S() as db:
        statuses = sorted(db.scalars(select(Exchange.status)))
        assert statuses.count("executed") == 1                       # the booking moved exactly once
        assert db.get(Booking, ids[0]).version == 2
