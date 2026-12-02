"""Automatic allocation scheduler over many cycles, GPU training queue + real runner subprocesses,
exceptional requests and analytics."""
import time
from datetime import timedelta
import pytest
from sqlalchemy import select, func
from app import admin_ops as ops, autoalloc, gpu, scheduling as sch, seats as st
from app.common import DomainError, set_policy
from app.gpu_runner import Runner
from app.models import (Alert, AllocationRound, AllocationRun, Booking, BookingRequest, GpuAllocation, GpuDevice,
                        SchedulerState, TrainingJob, utcnow)
from .conftest import mk_lab, mk_slot, mk_student, open_round


def confirmed(db):
    return db.scalar(select(func.count()).select_from(Booking).where(Booking.status == "confirmed"))


# ============================================================== automatic allocation
def test_defaults_on_with_five_minute_interval(db):
    s = autoalloc.get_state(db); db.commit()
    assert s.enabled and not s.paused and s.interval_minutes == 5
    assert autoalloc.state_dict(s)["mode"] == "automatic"


def test_multiple_cycles_empty_conflicting_and_carry_forward(db):
    set_policy(db, {"first_time_quota": 0.0})
    lab = mk_lab(db); slot = mk_slot(db, lab, cap=1); slot2 = mk_slot(db, lab, 30, cap=1)
    a, b = mk_student(db, 1), mk_student(db, 2)
    t0 = utcnow()
    # cycle 1: no round at all -> one is opened, run recorded as empty
    r1 = autoalloc.tick(db, t0 + timedelta(minutes=6))
    assert [x.status for x in r1] == ["empty"] and sch.current_round(db) is not None
    rnd = sch.current_round(db)
    # cycle 2: open round, empty queue -> empty, round stays open
    r2 = autoalloc.tick(db, t0 + timedelta(minutes=12))
    assert [x.status for x in r2] == ["empty"] and sch.current_round(db).id == rnd.id
    # two students conflict for one seat
    sch.submit_request(db, a, [slot.id]); sch.submit_request(db, b, [slot.id]); db.commit()
    r3 = autoalloc.tick(db, t0 + timedelta(minutes=18))
    assert r3[0].status == "success" and r3[0].allocated == 1 and r3[0].rejected == 1 and r3[0].pending_requests == 2
    nxt = sch.current_round(db)
    assert nxt.id != rnd.id and nxt.deadline == t0 + timedelta(minutes=18 + 5)   # next round = now + interval
    loser = db.scalar(select(BookingRequest).where(BookingRequest.round_id == nxt.id))
    assert loser is not None and loser.carried_from_id                             # carried forward
    # not yet due -> nothing runs
    assert autoalloc.tick(db, t0 + timedelta(minutes=19)) == []
    # cycle 4: the loser now wants slot2 as well -> allocated; no duplicate for the winner
    from app.models import BookingPreference
    db.add(BookingPreference(request_id=loser.id, slot_id=slot2.id, rank=2)); db.commit()
    r4 = autoalloc.tick(db, t0 + timedelta(minutes=24))
    assert r4[0].allocated == 1 and confirmed(db) == 2
    # many more cycles: nothing new, never a duplicate booking
    for k in range(5):
        autoalloc.tick(db, t0 + timedelta(minutes=30 + 6 * k))
    assert confirmed(db) == 2
    assert db.scalar(select(func.count()).select_from(AllocationRun)) >= 8
    assert all(r.finished_at and r.duration_ms >= 0 for r in db.scalars(select(AllocationRun)))


def test_failed_run_is_logged_alerted_rolled_back_and_retried(db, monkeypatch):
    set_policy(db, {"first_time_quota": 0.0})
    lab = mk_lab(db); slot = mk_slot(db, lab, cap=2)
    a = mk_student(db, 1)
    r = open_round(db, minutes=600)
    sch.submit_request(db, a, [slot.id]); db.commit()
    real = sch._execute_round

    def boom(*args, **kw):
        real(*args, **kw)                    # writes bookings ... then crashes before commit
        raise RuntimeError("database went away")
    monkeypatch.setattr(sch, "_execute_round", boom)
    t = utcnow() + timedelta(minutes=6)
    run = autoalloc.tick(db, t)[0]
    assert run.status == "failed" and "database went away" in run.error and run.failures == 1
    assert confirmed(db) == 0                                         # nothing partial survived
    assert db.get(AllocationRound, r.id).status == "open"             # round released for retry
    assert db.scalar(select(func.count()).select_from(Alert).where(Alert.kind == "allocation_failed")) == 1
    monkeypatch.setattr(sch, "_execute_round", real)
    run2 = autoalloc.tick(db, t + timedelta(minutes=6))[0]
    assert run2.status == "success" and confirmed(db) == 1


def test_lock_prevents_overlapping_runs(db):
    now = utcnow()
    assert autoalloc.acquire(db, "worker-A", now)
    assert not autoalloc.acquire(db, "worker-B", now)                 # held
    with pytest.raises(DomainError, match="already in progress"):
        autoalloc.run_cycle(db, "manual", owner="worker-B", now=now)
    assert autoalloc.run_cycle(db, "auto", owner="worker-B", now=now) is None
    assert autoalloc.acquire(db, "worker-B", now + timedelta(minutes=10))   # expired lease is taken over
    autoalloc.release(db, "worker-B")
    assert db.get(SchedulerState, "auto_allocation").lock_owner is None


def test_pause_resume_interval_and_off_mode(db):
    admin = mk_student(db, 99, role="admin")
    lab = mk_lab(db); slot = mk_slot(db, lab, cap=1)
    a = mk_student(db, 1)
    autoalloc.configure(db, admin.id, paused=True); db.commit()
    open_round(db, minutes=-1)                                        # deadline already passed
    sch.submit_request(db, a, [slot.id]); db.commit()
    assert autoalloc.tick(db, utcnow() + timedelta(hours=1)) == []   # paused: nothing, not even deadlines
    autoalloc.configure(db, admin.id, paused=False, interval_minutes=15); db.commit()
    st_ = db.get(SchedulerState, "auto_allocation")
    assert st_.interval_minutes == 15 and st_.next_run_at > utcnow() + timedelta(minutes=14)
    autoalloc.configure(db, admin.id, enabled=False); db.commit()
    runs = autoalloc.tick(db, utcnow())                              # OFF: only the overdue deadline round runs
    assert [r.trigger for r in runs] == ["deadline"] and confirmed(db) == 1
    with pytest.raises(DomainError):
        autoalloc.configure(db, admin.id, interval_minutes=0)


def test_manual_trigger_and_concurrent_requests_same_cycle(db):
    set_policy(db, {"first_time_quota": 0.0})
    lab = mk_lab(db); slots = [mk_slot(db, lab, 24 + i, cap=2) for i in range(3)]
    studs = [mk_student(db, i) for i in range(10)]
    open_round(db, minutes=600)
    for i, s in enumerate(studs):
        sch.submit_request(db, s, [slots[i % 3].id, slots[(i + 1) % 3].id])
    db.commit()
    run = autoalloc.run_cycle(db, "manual")
    assert run.status == "success" and run.allocated == 6 and run.rejected == 4 and run.available_capacity == 6
    again = autoalloc.run_cycle(db, "manual")
    assert again.allocated == 0 and confirmed(db) == 6                # repeated runs never duplicate


# ============================================================== GPU training
@pytest.fixture()
def runner(db, tmp_path, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "runner_cpu_slots", 2)
    monkeypatch.setattr(settings, "job_data_dir", str(tmp_path))
    from app import gpu_runner
    monkeypatch.setattr(gpu_runner, "detect_gpus", lambda: [])         # this sandbox really has no GPU
    r = Runner(node="test-node")
    gpu_runner.register_devices(db, r.node)
    yield r
    for job_id, (p, jd, logf) in list(r.procs.items()):
        r._kill(p)


def drive(db, r, until, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        r.tick(db)
        if until():
            return True
        time.sleep(0.2)
    return False


def test_submit_rejected_without_devices(db):
    a = mk_student(db, 1)
    with pytest.raises(DomainError, match="no training device"):
        gpu.submit_job(db, a, "x", "mlp_classifier", {})


def test_param_validation_and_custom_command_gate(db, runner):
    a = mk_student(db, 1)
    with pytest.raises(DomainError, match="epochs"):
        gpu.submit_job(db, a, "x", "mlp_classifier", {"epochs": 0})
    with pytest.raises(DomainError, match="unknown parameter"):
        gpu.submit_job(db, a, "x", "mlp_classifier", {"rm": 1})
    with pytest.raises(DomainError, match="disabled"):
        gpu.submit_job(db, a, "x", "custom", {}, command="echo hi")
    with pytest.raises(DomainError, match="no node has 3"):
        set_policy(db, {"gpu_max_gpus_per_job": 4}); gpu.submit_job(db, a, "x", "mlp_classifier", {}, gpus=3)


def test_job_runs_to_completion_in_background(db, runner):
    a = mk_student(db, 1)
    job, _ = gpu.submit_job(db, a, "spiral", "mlp_classifier", {"epochs": 150, "samples": 600, "hidden": 32})
    db.commit()
    assert drive(db, runner, lambda: db.get(TrainingJob, job.id).status in gpu.TERMINAL)
    db.refresh(job)
    assert job.status == "succeeded" and job.progress == 1.0 and job.exit_code == 0
    assert job.metrics["final_accuracy"] > 0.4 and "cpu" in job.metrics["device"]
    assert "[150/150]" in job.log_tail
    assert db.scalar(select(func.count()).select_from(GpuAllocation).where(GpuAllocation.active.is_(True))) == 0


def test_cancel_running_job_and_fair_share(db, runner):
    set_policy(db, {"gpu_max_running_per_student": 1})
    a, b = mk_student(db, 1), mk_student(db, 2)
    long1, _ = gpu.submit_job(db, a, "long", "mlp_classifier", {"epochs": 5000, "samples": 60000, "hidden": 512})
    long2, _ = gpu.submit_job(db, a, "long2", "mlp_classifier", {"epochs": 5000, "samples": 60000, "hidden": 512})
    other, _ = gpu.submit_job(db, b, "b", "logistic_regression", {"epochs": 3})
    db.commit()
    runner.tick(db)
    running = {j.id for j in db.scalars(select(TrainingJob).where(TrainingJob.status == "running"))}
    # 2 devices; per-student limit 1 -> a's first job and b's job run, a's second waits although submitted earlier
    assert running == {long1.id, other.id}
    gpu.cancel_job(db, a, long1.id); db.commit()
    assert drive(db, runner, lambda: db.get(TrainingJob, long1.id).status == "cancelled")
    assert drive(db, runner, lambda: db.get(TrainingJob, long2.id).status == "running")
    gpu.cancel_job(db, a, long2.id); db.commit()
    assert drive(db, runner, lambda: db.get(TrainingJob, long2.id).status == "cancelled")


def test_runtime_limit_and_stale_runner_recovery(db, runner):
    a = mk_student(db, 1)
    job, _ = gpu.submit_job(db, a, "slow", "mlp_classifier", {"epochs": 5000, "samples": 60000, "hidden": 512},
                            max_runtime_minutes=1)
    db.commit()
    runner.tick(db)
    db.refresh(job)
    assert job.status == "running"
    job.started_at = utcnow() - timedelta(minutes=2); db.commit()          # pretend it ran too long
    assert drive(db, runner, lambda: db.get(TrainingJob, job.id).status == "timeout")
    # a job on a dead node: lease expired -> requeued and devices freed
    j2, _ = gpu.submit_job(db, a, "x", "logistic_regression", {"epochs": 2}); db.commit()
    dev = db.scalar(select(GpuDevice).where(GpuDevice.node == "test-node"))
    assert gpu.claim_job(db, j2, "dead-node", [dev], utcnow(), 30)
    assert gpu.recover_stale(db, utcnow() + timedelta(minutes=5)) == 1; db.commit()
    db.refresh(j2)
    assert j2.status == "queued" and "requeued" in j2.log_tail
    assert db.scalar(select(func.count()).select_from(GpuAllocation).where(GpuAllocation.active.is_(True))) == 0


def test_device_cannot_be_double_allocated(db, runner):
    a, b = mk_student(db, 1), mk_student(db, 2)
    j1, _ = gpu.submit_job(db, a, "1", "logistic_regression", {"epochs": 2})
    j2, _ = gpu.submit_job(db, b, "2", "logistic_regression", {"epochs": 2})
    db.commit()
    dev = db.scalar(select(GpuDevice).where(GpuDevice.node == "test-node").order_by(GpuDevice.id))
    assert gpu.claim_job(db, j1, "n1", [dev], utcnow(), 30)
    assert not gpu.claim_job(db, j2, "n2", [dev], utcnow(), 30)          # unique active allocation per device
    assert db.get(TrainingJob, j2.id).status == "queued"
    assert not gpu.claim_job(db, j1, "n2", [dev], utcnow(), 30)          # CAS: already running


# ============================================================== exceptions + analytics + integrity
def test_exception_request_approval_bypasses_limits(db):
    set_policy(db, {"max_active_bookings_per_student": 0})
    lab = mk_lab(db)
    st.generate_grid(db, lab.id, 1, 2)
    slot = mk_slot(db, lab, cap=2)
    a, admin = mk_student(db, 1), mk_student(db, 99, role="admin")
    db.commit()
    with pytest.raises(DomainError, match="limit"):
        st.book_seat(db, a, slot.id, None)
    db.rollback()
    x = ops.create_exception(db, a, slot.id, "Thesis deadline, need the lab once more"); db.commit()
    ops.decide_exception(db, admin, x.id, True, "ok"); db.commit()
    assert x.status == "approved" and db.get(Booking, x.booking_id).student_id == a.id
    y = ops.create_exception(db, a, mk_slot(db, lab, 50, cap=1).id, "Another reason that is long"); db.commit()
    ops.decide_exception(db, admin, y.id, False, "no"); db.commit()
    assert y.status == "rejected" and y.booking_id is None


def test_analytics_dashboard_numbers(db):
    set_policy(db, {"first_time_quota": 0.0})
    lab = mk_lab(db); slot = mk_slot(db, lab, cap=1)
    a, b = mk_student(db, 1), mk_student(db, 2)
    r = open_round(db)
    sch.submit_request(db, a, [slot.id]); sch.submit_request(db, b, [slot.id]); db.commit()
    sch.run_round(db, r.id)
    d = ops.dashboard(db)
    assert d["allocation"]["decisions"] == 2 and d["allocation"]["success_rate"] == 0.5
    assert d["fairness"]["jain_index"] == 0.5                         # (1+0)^2 / (2*(1+0))
    assert d["utilization"]["overall"] == 1.0
    assert d["waiting"]["avg_rounds"] == 0.0


def test_integrity_check_flags_capacity_conflict(db):
    lab = mk_lab(db)
    st.generate_grid(db, lab.id, 1, 2)
    mk_slot(db, lab, cap=5)                                            # legacy slot bigger than the room
    db.commit()
    assert ops.integrity_check(db) == 1
    assert ops.integrity_check(db) == 0                                # deduplicated
