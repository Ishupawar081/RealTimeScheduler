from datetime import datetime, timezone
from sqlalchemy import (Integer, String, DateTime, Boolean, ForeignKey, Text, JSON,
                        UniqueConstraint, Index, Float, text)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Student(Base):
    __tablename__ = "students"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    dept: Mapped[str] = mapped_column(String(80), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="student")  # student|admin
    auto_accept: Mapped[bool] = mapped_column(Boolean, default=False)  # auto-accept waitlist offers
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Lab(Base):
    __tablename__ = "labs"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    location: Mapped[str] = mapped_column(String(120), default="")
    equipment: Mapped[str] = mapped_column(Text, default="")  # csv tags
    seats: Mapped[int] = mapped_column(Integer, default=1)


class LabSlot(Base):
    __tablename__ = "lab_slots"
    id: Mapped[int] = mapped_column(primary_key=True)
    lab_id: Mapped[int] = mapped_column(ForeignKey("labs.id"))
    start_time: Mapped[datetime] = mapped_column(DateTime)
    end_time: Mapped[datetime] = mapped_column(DateTime)
    capacity: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(12), default="open")
    lab: Mapped[Lab] = relationship()
    __table_args__ = (Index("ix_slots_start", "start_time"),
                      UniqueConstraint("lab_id", "start_time", name="uq_slot_lab_start"))


class AllocationRound(Base):
    __tablename__ = "allocation_rounds"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[int] = mapped_column(Integer, unique=True)
    deadline: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open|processing|completed
    policy: Mapped[str] = mapped_column(String(20), default="lexicographic")
    first_time_quota: Mapped[float] = mapped_column(Float, default=0.2)
    seed: Mapped[int] = mapped_column(Integer, default=42)
    claimed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (Index("ix_rounds_status_deadline", "status", "deadline"),)


class BookingRequest(Base):
    __tablename__ = "booking_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    round_id: Mapped[int] = mapped_column(ForeignKey("allocation_rounds.id"))
    status: Mapped[str] = mapped_column(String(12), default="waiting")  # waiting|allocated|unsuccessful|withdrawn
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    min_duration_minutes: Mapped[int] = mapped_column(Integer, default=0)
    required_equipment: Mapped[str] = mapped_column(Text, default="")
    accept_any: Mapped[bool] = mapped_column(Boolean, default=False)
    carried_from_id: Mapped[int | None] = mapped_column(ForeignKey("booking_requests.id"), nullable=True)
    preferences: Mapped[list["BookingPreference"]] = relationship(
        order_by="BookingPreference.rank", cascade="all, delete-orphan")
    __table_args__ = (UniqueConstraint("student_id", "round_id", name="uq_request_student_round"),
                      UniqueConstraint("student_id", "idempotency_key", name="uq_request_idem"),
                      Index("ix_requests_round_status", "round_id", "status"))


class BookingPreference(Base):
    __tablename__ = "booking_preferences"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("booking_requests.id"))
    slot_id: Mapped[int] = mapped_column(ForeignKey("lab_slots.id"))
    rank: Mapped[int] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint("request_id", "slot_id"), UniqueConstraint("request_id", "rank"))



class Booking(Base):
    __tablename__ = "bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    slot_id: Mapped[int] = mapped_column(ForeignKey("lab_slots.id"))
    request_id: Mapped[int | None] = mapped_column(ForeignKey("booking_requests.id"), nullable=True)
    team_request_id: Mapped[int | None] = mapped_column(ForeignKey("team_booking_requests.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="confirmed")  # confirmed|cancelled
    source: Mapped[str] = mapped_column(String(20), default="round")     # round|cancellation|offer|team
    attendance_state: Mapped[str] = mapped_column(String(12), default="none")  # none|requested|confirmed|at_risk
    confirm_by: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    at_risk_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    event_key: Mapped[str | None] = mapped_column(String(80), nullable=True, unique=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    slot: Mapped[LabSlot] = relationship()
    __table_args__ = (
        # a student can hold a given slot at most once while confirmed
        Index("uq_active_booking", "student_id", "slot_id", unique=True,
              postgresql_where=text("status = 'confirmed'"),
              sqlite_where=text("status = 'confirmed'")),
        Index("ix_bookings_slot_status", "slot_id", "status"),
    )


class AllocationHistory(Base):
    __tablename__ = "allocation_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    round_id: Mapped[int] = mapped_column(ForeignKey("allocation_rounds.id"))
    request_id: Mapped[int | None] = mapped_column(ForeignKey("booking_requests.id"), nullable=True)
    team_request_id: Mapped[int | None] = mapped_column(ForeignKey("team_booking_requests.id"), nullable=True)
    outcome: Mapped[str] = mapped_column(String(12))  # allocated|unsuccessful
    slot_id: Mapped[int | None] = mapped_column(ForeignKey("lab_slots.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("round_id", "request_id", name="uq_history_round_request"),
                      UniqueConstraint("team_request_id", "student_id", name="uq_history_team_student"),
                      Index("ix_history_student", "student_id"))


class StudentFairness(Base):
    __tablename__ = "student_fairness"
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), primary_key=True)
    missed_previous: Mapped[bool] = mapped_column(Boolean, default=False)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    total_failures: Mapped[int] = mapped_column(Integer, default=0)
    total_allocations: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AllocationExplanation(Base):
    __tablename__ = "allocation_explanations"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("booking_requests.id"), unique=True, nullable=True)
    team_request_id: Mapped[int | None] = mapped_column(ForeignKey("team_booking_requests.id"), nullable=True)
    round_id: Mapped[int | None] = mapped_column(ForeignKey("allocation_rounds.id"), nullable=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    code: Mapped[str] = mapped_column(String(40))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class StudentAvailability(Base):
    """Unavailable periods (lectures, exams...)."""
    __tablename__ = "student_availability"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    title: Mapped[str] = mapped_column(String(120), default="")
    start_time: Mapped[datetime] = mapped_column(DateTime)
    end_time: Mapped[datetime] = mapped_column(DateTime)
    __table_args__ = (Index("ix_avail_student", "student_id", "start_time"),)


class ExchangeListing(Base):
    __tablename__ = "exchange_listings"
    id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), unique=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    wanted_slot_ids: Mapped[list] = mapped_column(JSON, default=list)  # empty = any compatible
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Exchange(Base):
    """A direct swap is a cycle of length 2; a circular exchange has length >= 3."""
    __tablename__ = "slot_exchange_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # direct|cycle
    booking_ids: Mapped[list] = mapped_column(JSON)   # ordered; booking i receives slot of i+1
    snapshot: Mapped[dict] = mapped_column(JSON)      # booking_id -> version at proposal time
    consents: Mapped[list] = mapped_column(JSON, default=list)  # student ids
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|executed|rejected|failed
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("students.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ExchangeHistory(Base):
    __tablename__ = "exchange_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    exchange_id: Mapped[int] = mapped_column(ForeignKey("slot_exchange_requests.id"))
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"))
    old_slot_id: Mapped[int] = mapped_column(ForeignKey("lab_slots.id"))
    new_slot_id: Mapped[int] = mapped_column(ForeignKey("lab_slots.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (Index("ix_exh_student", "student_id"),)


class Event(Base):
    """Durable event outbox (e.g. slot_released). Unique key => idempotent."""
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True)
    type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|processing|done
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)  # also the SSE event id
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    type: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    delivery_status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|sent|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (Index("ix_notif_student_id", "student_id", "id"),)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(60))
    entity: Mapped[str] = mapped_column(String(40), default="")
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SimulationRun(Base):
    __tablename__ = "simulation_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    params: Mapped[dict] = mapped_column(JSON)
    results: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SystemConfig(Base):
    __tablename__ = "system_config"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    leader_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TeamMember(Base):
    __tablename__ = "team_members"
    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    status: Mapped[str] = mapped_column(String(10), default="invited")  # invited|member|removed|declined
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("team_id", "student_id"), Index("ix_tm_student", "student_id"))


class TeamBookingRequest(Base):
    """One coordinated request: `consecutive_slots` adjacent slots in one lab, one seat per member, all-or-nothing."""
    __tablename__ = "team_booking_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    round_id: Mapped[int] = mapped_column(ForeignKey("allocation_rounds.id"))
    status: Mapped[str] = mapped_column(String(12), default="waiting")  # waiting|allocated|unsuccessful|withdrawn|cancelled
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    consecutive_slots: Mapped[int] = mapped_column(Integer, default=1)
    start_slot_ids: Mapped[list] = mapped_column(JSON, default=list)  # preferred first slots, best first
    required_equipment: Mapped[str] = mapped_column(Text, default="")
    carried_from_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("team_id", "round_id", name="uq_teamreq_team_round"),
                      UniqueConstraint("team_id", "idempotency_key", name="uq_teamreq_idem"))


class Offer(Base):
    """Waitlist offer for a released slot. A pending, unexpired offer HOLDS one seat."""
    __tablename__ = "waitlist_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    slot_id: Mapped[int] = mapped_column(ForeignKey("lab_slots.id"))
    request_id: Mapped[int] = mapped_column(ForeignKey("booking_requests.id"))
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    chain: Mapped[str] = mapped_column(String(80))  # key of the originating release event
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|accepted|declined|expired
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (Index("ix_offer_slot_status", "slot_id", "status"),
                      Index("ix_offer_student", "student_id", "status"))
