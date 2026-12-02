"""Automatic allocation scheduler.

The configuration (on/off, paused, interval, next run) lives in the scheduler_state row, so every backend replica and
worker sees the same settings and a restart loses nothing. Execution happens in the background worker loop, never in
the browser.

Mutual exclusion across N workers / backend replicas: a lease stored in the same row is acquired with ONE conditional
UPDATE (compare-and-set: "set owner=me, until=now+lease WHERE until IS NULL OR until < now"). Exactly one process
wins; a crashed holder's lease simply expires. Inside a cycle the round itself is claimed with its own CAS
(scheduling.claim_round) and all booking writes are protected by unique indexes, so even a lost lease can never
produce duplicate bookings.

Modes
  enabled & not paused : every `interval_minutes` the current open round is allocated (if it has pending requests);
                         rounds whose admin deadline passed are allocated too.
  paused               : nothing runs automatically; "Run now" still works.
  disabled (OFF)       : no periodic runs; only rounds whose admin-set deadline passes are allocated (legacy mode).
"""
import logging, os, time, traceback
from datetime import timedelta
from sqlalchemy import select, update, func
from .common import DomainError, audit, raise_alert
from .config import settings
from .models import (AllocationRound, AllocationRun, BookingRequest, SchedulerState, TeamBookingRequest, utcnow)
from . import scheduling as sch

log = logging.getLogger("autoalloc")
NAME = "auto_allocation"
OWNER = f"{__import__('socket').gethostname()}-{os.getpid()}"
DEFAULT_INTERVAL = 5


def get_state(db) -> SchedulerState:
    st = db.get(SchedulerState, NAME)
    if st is None:
        st = SchedulerState(name=NAME, enabled=True, paused=False, interval_minutes=DEFAULT_INTERVAL,
                            next_run_at=utcnow() + timedelta(minutes=DEFAULT_INTERVAL))
        db.add(st)
        try:
            db.flush()
        except Exception:            # another process created it first
            db.rollback()
            st = db.get(SchedulerState, NAME)
    return st


def state_dict(st: SchedulerState, now=None) -> dict:
    now = now or utcnow()
    return {"enabled": st.enabled, "paused": st.paused, "interval_minutes": st.interval_minutes,
            "next_run_at": st.next_run_at, "last_run_at": st.last_run_at,
            "running": bool(st.lock_until and st.lock_until > now), "lock_owner": st.lock_owner
            if st.lock_until and st.lock_until > now else None,
            "mode": ("paused" if st.paused else "automatic") if st.enabled else "deadline-only"}


def configure(db, admin_id, enabled=None, paused=None, interval_minutes=None) -> SchedulerState:
    st = get_state(db)
    if interval_minutes is not None:
        if not 1 <= int(interval_minutes) <= 1440:
            raise DomainError("interval must be between 1 and 1440 minutes")
        st.interval_minutes = int(interval_minutes)
    if enabled is not None:
        st.enabled = bool(enabled)
    if paused is not None:
        st.paused = bool(paused)
    if st.enabled and not st.paused and (interval_minutes is not None or enabled or paused is False):
        st.next_run_at = utcnow() + timedelta(minutes=st.interval_minutes)
    st.updated_by, st.updated_at = admin_id, utcnow()
    audit(db, admin_id, "scheduler.configure", "scheduler", None, enabled=st.enabled, paused=st.paused,
          interval_minutes=st.interval_minutes)
    return st


# ------------------------------------------------------------------ distributed lease
def acquire(db, owner, now) -> bool:
    get_state(db)
    db.commit()
    res = db.execute(update(SchedulerState).where(
        SchedulerState.name == NAME,
        (SchedulerState.lock_until.is_(None)) | (SchedulerState.lock_until < now))
        .values(lock_owner=owner, lock_until=now + timedelta(seconds=settings.scheduler_lease_seconds)))
    db.commit()
    return res.rowcount == 1


def release(db, owner):
    db.execute(update(SchedulerState).where(SchedulerState.name == NAME, SchedulerState.lock_owner == owner)
               .values(lock_owner=None, lock_until=None))
    db.commit()


def pending_counts(db, round_id) -> tuple[int, int]:
    ind = db.scalar(select(func.count()).select_from(BookingRequest).where(
        BookingRequest.round_id == round_id, BookingRequest.status == "waiting")) or 0
    team = db.scalar(select(func.count()).select_from(TeamBookingRequest).where(
        TeamBookingRequest.round_id == round_id, TeamBookingRequest.status == "waiting")) or 0
    return ind, team


# ------------------------------------------------------------------ one cycle
def run_cycle(db, trigger="auto", owner=OWNER, now=None, round_id=None, interval=None) -> AllocationRun:
    """Fetch pending requests -> check capacity -> fairness ranking -> allocate -> statuses + notifications.
    Always records an AllocationRun row. Raises DomainError(409) only for a MANUAL trigger while locked."""
    now = now or utcnow()
    st = get_state(db)
    interval = interval or st.interval_minutes
    if not acquire(db, owner, now):
        if trigger == "manual":
            raise DomainError("an allocation run is already in progress", 409)
        return None
    t0 = time.perf_counter()
    run = AllocationRun(trigger=trigger, status="running", owner=owner, started_at=now)
    try:
        rnd = db.get(AllocationRound, round_id) if round_id else sch.current_round(db)
        if rnd is None:
            rnd = sch.create_round(db, now + timedelta(minutes=interval))
            run.status, run.details = "empty", {"note": "no open round existed; a new round was opened"}
            run.round_id = rnd.id
        elif rnd.status == "completed":
            run.status, run.round_id, run.details = "skipped", rnd.id, {"note": "round already completed"}
        else:
            run.round_id = rnd.id
            ind, team = pending_counts(db, rnd.id)
            run.pending_requests = ind + team
            if ind + team == 0 and trigger == "auto" and rnd.status == "open":
                rnd.deadline = now + timedelta(minutes=interval)      # shown to students as "next allocation"
                run.status, run.details = "empty", {"note": "no pending requests; round kept open"}
            else:
                out = sch.run_round(db, rnd.id, worker_id=owner, now=now, next_interval_minutes=interval)
                if out is None:
                    run.status, run.details = "skipped", {"note": "round claimed by another worker"}
                else:
                    run.status = "success" if out["pending"] else "empty"
                    run.allocated, run.rejected = out["allocated"], out["unsuccessful"]
                    run.team_allocated, run.team_rejected = out["team_allocated"], out["team_unsuccessful"]
                    run.available_capacity = out["capacity"]
                    run.details = {"next_round_id": out["next_round_id"], "round_number": rnd.number}
        run.finished_at = utcnow()
        run.duration_ms = int((time.perf_counter() - t0) * 1000)
        db.add(run)
        st = get_state(db)
        st.last_run_at = now
        if trigger == "auto":
            st.next_run_at = now + timedelta(minutes=st.interval_minutes)
        db.commit()
        return run
    except Exception as e:
        db.rollback()
        log.exception("allocation run failed")
        run = AllocationRun(trigger=trigger, status="failed", owner=owner, started_at=now, finished_at=utcnow(),
                            duration_ms=int((time.perf_counter() - t0) * 1000), round_id=round_id,
                            error=f"{type(e).__name__}: {e}", details={"trace": traceback.format_exc()[-2000:]})
        try:
            run.round_id = run.round_id or (sch.current_round(db).id if sch.current_round(db) else None)
            run.pending_requests = sum(pending_counts(db, run.round_id)) if run.round_id else 0
            run.failures = run.pending_requests
        except Exception:
            db.rollback()
        db.add(run)
        st = get_state(db)
        st.last_run_at = now
        if trigger == "auto":            # retry on the next interval, not in a hot loop
            st.next_run_at = now + timedelta(minutes=st.interval_minutes)
        db.flush()
        raise_alert(db, "critical", "allocation_failed", f"Allocation run #{run.id} failed: {run.error}",
                    dedupe_key=f"alloc_failed:{run.round_id}:{now:%Y%m%d%H}", run_id=run.id, trigger=trigger)
        db.commit()
        return run
    finally:
        release(db, owner)


def tick(db, now=None) -> list:
    """Called by the worker loop. Returns the runs it executed."""
    now = now or utcnow()
    st = get_state(db)
    db.commit()
    runs = []
    if st.paused:
        return runs
    due = sch.due_rounds(db, now)                    # admin deadlines + crashed (lease-expired) rounds
    backoff = now - timedelta(minutes=max(1, st.interval_minutes))
    for rid in due:
        if st.enabled and db.get(AllocationRound, rid).status == "open":
            continue                                  # automatic mode: the periodic cycle owns open rounds
        if db.scalar(select(AllocationRun.id).where(AllocationRun.round_id == rid, AllocationRun.status == "failed",
                                                     AllocationRun.started_at > backoff)):
            continue                                  # failed recently: retry after one interval, not every tick
        r = run_cycle(db, "deadline", now=now, round_id=rid)
        if r:
            runs.append(r)
    st = get_state(db)
    if st.enabled and (st.next_run_at is None or st.next_run_at <= now):
        r = run_cycle(db, "auto", now=now)
        if r:
            runs.append(r)
    return runs


def run_dict(r: AllocationRun) -> dict:
    return {"id": r.id, "trigger": r.trigger, "status": r.status, "owner": r.owner, "round_id": r.round_id,
            "started_at": r.started_at, "finished_at": r.finished_at, "duration_ms": r.duration_ms,
            "pending_requests": r.pending_requests, "allocated": r.allocated, "rejected": r.rejected,
            "team_allocated": r.team_allocated, "team_rejected": r.team_rejected, "failures": r.failures,
            "available_capacity": r.available_capacity, "details": r.details, "error": r.error}
