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
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))  # admin can deactivate
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Lab(Base):
    __tablename__ = "labs"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    location: Mapped[str] = mapped_column(String(120), default="")
    equipment: Mapped[str] = mapped_column(Text, default="")  # csv tags
    seats: Mapped[int] = mapped_column(Integer, default=1)  # legacy headcount; physical layout lives in `seats`
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")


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
    seat_id: Mapped[int | None] = mapped_column(ForeignKey("seats.id"), nullable=True)
    team_booking_id: Mapped[int | None] = mapped_column(ForeignKey("team_bookings.id"), nullable=True)
    presence: Mapped[str | None] = mapped_column(String(12), nullable=True)   # present|no_show (attendance)
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    slot: Mapped[LabSlot] = relationship()
    seat: Mapped["Seat | None"] = relationship()
    __table_args__ = (
        # a student can hold a given slot at most once while confirmed
        Index("uq_active_booking", "student_id", "slot_id", unique=True,
              postgresql_where=text("status = 'confirmed'"),
              sqlite_where=text("status = 'confirmed'")),
        # a physical seat can be held by at most one confirmed booking per time slot
        Index("uq_slot_seat_active", "slot_id", "seat_id", unique=True,
              postgresql_where=text("status = 'confirmed' AND seat_id IS NOT NULL"),
              sqlite_where=text("status = 'confirmed' AND seat_id IS NOT NULL")),
        # one request can produce at most one live booking (repeated allocation runs cannot duplicate)
        Index("uq_request_active_booking", "request_id", unique=True,
              postgresql_where=text("status = 'confirmed' AND request_id IS NOT NULL"),
              sqlite_where=text("status = 'confirmed' AND request_id IS NOT NULL")),
        Index("ix_bookings_slot_status", "slot_id", "status"),
        Index("ix_bookings_student_status", "student_id", "status"),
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
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|executed|rejected|failed|cancelled|expired
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("students.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (Index("ix_exchange_status", "status"),)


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
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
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


# ===================================================================== physical seats & equipment
class Seat(Base):
    """A physical seat in a lab, placed on a (row, col) grid. Adjacency for TeamSync is derived from coordinates."""
    __tablename__ = "seats"
    id: Mapped[int] = mapped_column(primary_key=True)
    lab_id: Mapped[int] = mapped_column(ForeignKey("labs.id"))
    label: Mapped[str] = mapped_column(String(16))
    row: Mapped[int] = mapped_column(Integer)
    col: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="active")   # active|disabled
    has_gpu: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (UniqueConstraint("lab_id", "label", name="uq_seat_label"),
                      UniqueConstraint("lab_id", "row", "col", name="uq_seat_pos"))


class Equipment(Base):
    __tablename__ = "equipment"
    id: Mapped[int] = mapped_column(primary_key=True)
    lab_id: Mapped[int] = mapped_column(ForeignKey("labs.id"))
    name: Mapped[str] = mapped_column(String(80))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(12), default="available")  # available|maintenance
    __table_args__ = (UniqueConstraint("lab_id", "name", name="uq_equipment_lab_name"),)


# ===================================================================== TeamSync direct bookings
class TeamBooking(Base):
    """A group booking created atomically: kind=consecutive (k back-to-back slots, every member in every slot)
    or kind=nearby (one slot, adjacent/nearby seats for every member)."""
    __tablename__ = "team_bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    kind: Mapped[str] = mapped_column(String(12))
    lab_id: Mapped[int] = mapped_column(ForeignKey("labs.id"))
    slot_ids: Mapped[list] = mapped_column(JSON, default=list)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="confirmed")  # confirmed|cancelled
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("students.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (UniqueConstraint("team_id", "idempotency_key", name="uq_teambooking_idem"),)


# ===================================================================== GPU training
class GpuDevice(Base):
    """An execution device owned by one runner node. kind=cuda is a real GPU detected via nvidia-smi;
    kind=cpu is an explicitly configured CPU execution slot (used when the node has no GPU)."""
    __tablename__ = "gpu_devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    node: Mapped[str] = mapped_column(String(120))
    device_index: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(8), default="cuda")
    memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    lab_id: Mapped[int | None] = mapped_column(ForeignKey("labs.id"), nullable=True)
    pool: Mapped[str] = mapped_column(String(12), default="batch")        # batch|interactive
    status: Mapped[str] = mapped_column(String(12), default="online")     # online|offline|maintenance
    utilization: Mapped[float] = mapped_column(Float, default=0.0)        # percent, reported by runner
    memory_used_mb: Mapped[int] = mapped_column(Integer, default=0)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (UniqueConstraint("node", "kind", "device_index", name="uq_gpu_node_index"),)


class TrainingJob(Base):
    __tablename__ = "training_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    name: Mapped[str] = mapped_column(String(120))
    template: Mapped[str] = mapped_column(String(40))
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    command: Mapped[str | None] = mapped_column(Text, nullable=True)      # only if policy allows custom commands
    gpus_requested: Mapped[int] = mapped_column(Integer, default=1)
    memory_mb: Mapped[int] = mapped_column(Integer, default=1024)
    max_runtime_minutes: Mapped[int] = mapped_column(Integer, default=60)
    status: Mapped[str] = mapped_column(String(12), default="queued")  # queued|running|succeeded|failed|cancelled|timeout
    node: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    device_ids: Mapped[list] = mapped_column(JSON, default=list)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    log_tail: Mapped[str] = mapped_column(Text, default="")
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (UniqueConstraint("student_id", "idempotency_key", name="uq_job_idem"),
                      Index("ix_jobs_status", "status", "submitted_at"))


class GpuAllocation(Base):
    """Which device a running job holds. The partial unique index makes double-allocation of a device impossible."""
    __tablename__ = "gpu_allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("training_jobs.id"))
    device_id: Mapped[int] = mapped_column(ForeignKey("gpu_devices.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (Index("uq_gpu_device_active", "device_id", unique=True,
                            postgresql_where=text("active"), sqlite_where=text("active = 1")),)


# ===================================================================== automatic allocation scheduler
class SchedulerState(Base):
    """Persisted configuration + distributed lease for the automatic allocation scheduler (one row per job name)."""
    __tablename__ = "scheduler_state"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=5)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lock_owner: Mapped[str | None] = mapped_column(String(80), nullable=True)
    lock_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AllocationRun(Base):
    __tablename__ = "allocation_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    trigger: Mapped[str] = mapped_column(String(12))       # auto|manual|deadline
    status: Mapped[str] = mapped_column(String(12))        # success|empty|failed|skipped
    owner: Mapped[str] = mapped_column(String(80), default="")
    round_id: Mapped[int | None] = mapped_column(ForeignKey("allocation_rounds.id"), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    pending_requests: Mapped[int] = mapped_column(Integer, default=0)
    allocated: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    team_allocated: Mapped[int] = mapped_column(Integer, default=0)
    team_rejected: Mapped[int] = mapped_column(Integer, default=0)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    available_capacity: Mapped[int] = mapped_column(Integer, default=0)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    __table_args__ = (Index("ix_runs_started", "started_at"),)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    severity: Mapped[str] = mapped_column(String(10))      # info|warning|critical
    kind: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    dedupe_key: Mapped[str | None] = mapped_column(String(120), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    acknowledged_by: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ExceptionRequest(Base):
    """A student asks for something the normal rules refuse (over the booking limit, a closed slot, a specific seat);
    an administrator approves (a booking is created atomically) or rejects it."""
    __tablename__ = "exception_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    slot_id: Mapped[int] = mapped_column(ForeignKey("lab_slots.id"))
    seat_id: Mapped[int | None] = mapped_column(ForeignKey("seats.id"), nullable=True)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="pending")   # pending|approved|rejected|cancelled
    admin_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    admin_note: Mapped[str] = mapped_column(Text, default="")
    booking_id: Mapped[int | None] = mapped_column(ForeignKey("bookings.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (Index("ix_exception_status", "status"),)
