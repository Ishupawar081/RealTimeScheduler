from datetime import timedelta
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.db import Base
from app.models import Booking, Lab, LabSlot, Student, utcnow
from app import scheduling as sch


import os

PG_URL = os.getenv("TEST_DATABASE_URL")   # e.g. postgresql+psycopg2://user@host:5432/rts_test


@pytest.fixture()
def db():
    """SQLite in-memory by default; set TEST_DATABASE_URL to run the same suite on PostgreSQL."""
    if PG_URL:
        eng = create_engine(PG_URL)
        Base.metadata.drop_all(eng)
    else:
        eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    s = sessionmaker(eng, expire_on_commit=False)()
    yield s
    s.close()
    eng.dispose()


def mk_student(db, n, role="student"):
    s = Student(email=f"s{n}@x.edu", name=f"S{n}", password_hash="x", role=role)
    db.add(s)
    db.flush()
    return s


def mk_lab(db, name="Lab1", equipment=""):
    lab = Lab(name=name, equipment=equipment)
    db.add(lab)
    db.flush()
    return lab


def mk_slot(db, lab, hours_from_now=24, cap=1, length=1):
    start = (utcnow() + timedelta(hours=hours_from_now)).replace(minute=0, second=0, microsecond=0)
    s = LabSlot(lab_id=lab.id, start_time=start, end_time=start + timedelta(hours=length), capacity=cap)
    db.add(s)
    db.flush()
    return s


def open_round(db, minutes=-1):
    r = sch.create_round(db, utcnow() + timedelta(minutes=minutes))
    db.commit()
    return r
