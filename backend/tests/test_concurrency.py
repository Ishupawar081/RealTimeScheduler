import threading
from datetime import timedelta
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from app.db import Base
from app import scheduling as sch
from app.models import Booking, BookingRequest, Event, Lab, LabSlot, Student, utcnow


def make_file_db(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path}/c.db", connect_args={"check_same_thread": False, "timeout": 30})
    Base.metadata.create_all(eng)
    return sessionmaker(eng, expire_on_commit=False)


def test_only_one_worker_claims_an_event(tmp_path):
    S = make_file_db(tmp_path)
    with S() as db:
        db.add(Event(key="k1", type="slot_released", payload={"slot_id": 1}))
        db.commit()
    wins, lock = [], threading.Lock()

    def go():
        with S() as db:
            ok = sch.claim_event(db, 1)
            with lock:
                wins.append(ok)
    ts = [threading.Thread(target=go) for _ in range(12)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert wins.count(True) == 1


def test_duplicate_concurrent_submissions_create_one_request(tmp_path):
    S = make_file_db(tmp_path)
    with S() as db:
        lab = Lab(name="L"); db.add(lab); db.flush()
        st = utcnow() + timedelta(days=1)
        db.add(LabSlot(lab_id=lab.id, start_time=st, end_time=st + timedelta(hours=1), capacity=1))
        db.add(Student(email="a@x", name="A", password_hash="x")); db.commit()
        sch.create_round(db, utcnow() + timedelta(days=1)); db.commit()
    ids, lock = [], threading.Lock()

    def go():
        with S() as db:
            stu = db.get(Student, 1)
            try:
                r, _ = sch.submit_request(db, stu, [1], "same-key"); db.commit()
                with lock: ids.append(r.id)
            except Exception:
                db.rollback()
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    with S() as db:
        assert db.scalar(select(func.count()).select_from(BookingRequest)) == 1
    assert set(ids) <= {1}


def test_concurrent_cancel_of_same_booking_only_once(tmp_path):
    S = make_file_db(tmp_path)
    with S() as db:
        lab = Lab(name="L"); db.add(lab); db.flush()
        st = utcnow() + timedelta(days=1)
        db.add(LabSlot(lab_id=lab.id, start_time=st, end_time=st + timedelta(hours=1), capacity=1))
        db.add(Student(email="a@x", name="A", password_hash="x")); db.flush()
        db.add(Booking(student_id=1, slot_id=1)); db.commit()
    results, lock = [], threading.Lock()

    def go():
        with S() as db:
            try:
                sch.cancel_booking(db, db.get(Student, 1), 1); db.commit()
                ok = True
            except Exception:
                db.rollback(); ok = False
            with lock: results.append(ok)
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert results.count(True) == 1
    with S() as db:
        assert db.scalar(select(func.count()).select_from(Event)) == 1
