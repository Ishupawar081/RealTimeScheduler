"""Background GPU training: job queue, resource accounting and recovery (database side).

Lifecycle: queued -> running -> succeeded | failed | timeout | cancelled.
* A job is claimed by exactly one runner with a compare-and-set UPDATE (status queued -> running). In the SAME
  transaction one GpuAllocation row per device is inserted; the partial unique index uq_gpu_device_active makes it
  impossible for two running jobs to hold one device, whatever the number of runners.
* Runners renew a lease on every running job. A job whose lease expired (runner crashed / node lost) is requeued
  (at most 2 attempts) and its devices are freed.
* Ordering is fair-share: students with fewer running jobs, then fewer GPU-minutes in the last 7 days, go first;
  FIFO inside that. A job is only started when ALL requested devices are free on one node (no partial gang start).
* Only templates (vetted training programs) run by default; arbitrary commands need an explicit admin policy.
"""
import shlex
from datetime import timedelta
from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError
from .common import DomainError, audit, get_policy, notify, raise_alert
from .models import GpuAllocation, GpuDevice, Student, TrainingJob, utcnow

TEMPLATES = {
    "mlp_classifier": {
        "title": "MLP classifier (spiral dataset)",
        "params": {"epochs": (1, 5000, 300), "hidden": (4, 1024, 64), "lr": (0.0001, 5.0, 1.0),
                   "samples": (90, 60000, 3000), "seed": (0, 10_000, 0)}},
    "logistic_regression": {
        "title": "Logistic regression (mini-batch SGD)",
        "params": {"epochs": (1, 2000, 100), "lr": (0.0001, 5.0, 0.1), "samples": (100, 200000, 5000),
                   "features": (2, 500, 20), "batch": (8, 4096, 128), "seed": (0, 10_000, 0)}},
}
TERMINAL = ("succeeded", "failed", "cancelled", "timeout")


def validate_params(template, params):
    if template == "custom":
        return {}
    spec = TEMPLATES.get(template)
    if not spec:
        raise DomainError(f"unknown template; choose one of {sorted(TEMPLATES)}")
    out = {}
    for k, v in (params or {}).items():
        if k not in spec["params"]:
            raise DomainError(f"unknown parameter '{k}' for {template}")
    for k, (lo, hi, default) in spec["params"].items():
        v = (params or {}).get(k, default)
        try:
            f = float(v)
            if isinstance(default, int):
                v = int(f) if f.is_integer() else None
            else:
                v = f
        except (TypeError, ValueError):
            v = None
        if v is None or not lo <= v <= hi:
            raise DomainError(f"parameter '{k}' must be a number in [{lo}, {hi}]")
        out[k] = v
    return out


def batch_capacity(db) -> dict:
    """Largest number of batch devices on ONE online node (a job never spans nodes) and the total."""
    rows = db.execute(select(GpuDevice.node, func.count()).where(GpuDevice.pool == "batch",
                                                                GpuDevice.status == "online")
                      .group_by(GpuDevice.node)).all()
    return {"max_per_node": max((n for _, n in rows), default=0), "total": sum(n for _, n in rows)}


def submit_job(db, student, name, template, params, gpus=1, memory_mb=1024, max_runtime_minutes=60, command=None,
               idem_key=None) -> tuple[TrainingJob, bool]:
    pol = get_policy(db)
    if idem_key:
        prev = db.scalar(select(TrainingJob).where(TrainingJob.student_id == student.id,
                                                   TrainingJob.idempotency_key == idem_key))
        if prev:
            return prev, False
    if template == "custom":
        if not pol["gpu_allow_custom_commands"]:
            raise DomainError("custom commands are disabled by the administrator; choose a training template", 403)
        if not command or not shlex.split(command):
            raise DomainError("command is required for a custom job")
    params = validate_params(template, params)
    if not 1 <= gpus <= pol["gpu_max_gpus_per_job"]:
        raise DomainError(f"a job may request 1..{pol['gpu_max_gpus_per_job']} devices")
    cap = batch_capacity(db)
    if cap["max_per_node"] == 0:
        raise DomainError("no training device is online; ask the administrator to start a GPU runner", 409)
    if gpus > cap["max_per_node"]:
        raise DomainError(f"no node has {gpus} devices (largest node has {cap['max_per_node']})", 409)
    if not 64 <= memory_mb <= pol["gpu_max_memory_mb"]:
        raise DomainError(f"memory must be 64..{pol['gpu_max_memory_mb']} MB")
    if not 1 <= max_runtime_minutes <= pol["gpu_max_runtime_minutes"]:
        raise DomainError(f"runtime limit must be 1..{pol['gpu_max_runtime_minutes']} minutes")
    queued = db.scalar(select(func.count()).select_from(TrainingJob).where(
        TrainingJob.student_id == student.id, TrainingJob.status.in_(("queued", "running")))) or 0
    if queued >= pol["gpu_max_queued_per_student"]:
        raise DomainError(f"you already have {queued} queued/running jobs (limit {pol['gpu_max_queued_per_student']})", 409)
    job = TrainingJob(student_id=student.id, name=(name or template)[:120], template=template, params=params,
                      command=command if template == "custom" else None, gpus_requested=gpus, memory_mb=memory_mb,
                      max_runtime_minutes=max_runtime_minutes, idempotency_key=idem_key)
    db.add(job)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        return db.scalar(select(TrainingJob).where(TrainingJob.student_id == student.id,
                                                   TrainingJob.idempotency_key == idem_key)), False
    audit(db, student.id, "gpu.submit", "job", job.id, template=template, gpus=gpus)
    return job, True


def cancel_job(db, user, job_id, by_admin=False):
    job = db.scalar(select(TrainingJob).where(TrainingJob.id == job_id).with_for_update())
    if not job or (job.student_id != user.id and not by_admin):
        raise DomainError("job not found", 404)
    if job.status == "queued":
        res = db.execute(update(TrainingJob).where(TrainingJob.id == job.id, TrainingJob.status == "queued")
                         .values(status="cancelled", finished_at=utcnow(), error="cancelled before start"))
        if res.rowcount:
            db.refresh(job)
    elif job.status == "running":
        job.cancel_requested = True          # the owning runner kills the process group on its next tick
    else:
        raise DomainError(f"job is already {job.status}", 409)
    audit(db, user.id, "gpu.cancel", "job", job.id, by_admin=by_admin)
    return job


# ------------------------------------------------------------------ used by runners
def gpu_minutes_last_week(db, now) -> dict:
    since = now - timedelta(days=7)
    rows = db.execute(select(TrainingJob.student_id, TrainingJob.started_at, TrainingJob.finished_at,
                             TrainingJob.gpus_requested).where(TrainingJob.started_at.is_not(None),
                                                               TrainingJob.started_at >= since)).all()
    out = {}
    for sid, st, fin, g in rows:
        out[sid] = out.get(sid, 0) + ((fin or now) - st).total_seconds() / 60 * g
    return out


def fair_queue(db, now) -> list[TrainingJob]:
    queued = list(db.scalars(select(TrainingJob).where(TrainingJob.status == "queued")
                             .order_by(TrainingJob.submitted_at, TrainingJob.id)))
    running = dict(db.execute(select(TrainingJob.student_id, func.count()).where(TrainingJob.status == "running")
                              .group_by(TrainingJob.student_id)).all())
    used = gpu_minutes_last_week(db, now)
    return sorted(queued, key=lambda j: (running.get(j.student_id, 0), used.get(j.student_id, 0.0),
                                         j.submitted_at, j.id))


def free_devices(db, node) -> list[GpuDevice]:
    busy = select(GpuAllocation.device_id).where(GpuAllocation.active.is_(True))
    return list(db.scalars(select(GpuDevice).where(GpuDevice.node == node, GpuDevice.status == "online",
                                                   GpuDevice.pool == "batch", GpuDevice.id.not_in(busy))
                           .order_by(GpuDevice.device_index)))


def claim_job(db, job: TrainingJob, node, devices, now, lease_seconds) -> bool:
    """CAS queued->running + device allocations, atomically. False if someone else won."""
    try:
        res = db.execute(update(TrainingJob).where(TrainingJob.id == job.id, TrainingJob.status == "queued")
                         .values(status="running", node=node, device_ids=[d.id for d in devices],
                                 started_at=now, heartbeat_at=now, attempts=TrainingJob.attempts + 1,
                                 lease_until=now + timedelta(seconds=lease_seconds), progress=0.0))
        if res.rowcount != 1:
            db.rollback()
            return False
        for d in devices:
            db.add(GpuAllocation(job_id=job.id, device_id=d.id))
        db.commit()
        db.refresh(job)
        return True
    except IntegrityError:
        db.rollback()
        return False


def release_devices(db, job_id, now=None):
    db.execute(update(GpuAllocation).where(GpuAllocation.job_id == job_id, GpuAllocation.active.is_(True))
               .values(active=False, released_at=now or utcnow()))


def finish_job(db, job: TrainingJob, status, exit_code=None, error=None, now=None):
    now = now or utcnow()
    job.status, job.exit_code, job.error, job.finished_at, job.lease_until = status, exit_code, error, now, None
    if status == "succeeded":
        job.progress = 1.0
    release_devices(db, job.id, now)
    msg = {"succeeded": "finished successfully", "failed": "failed", "timeout": "hit its runtime limit and was stopped",
           "cancelled": "was cancelled"}[status]
    notify(db, job.student_id, "gpu_job_" + status, f"Training job #{job.id} '{job.name}' {msg}.", job_id=job.id)
    if status == "failed":
        raise_alert(db, "warning", "gpu_job_failed", f"Training job #{job.id} failed: {(error or '')[:200]}",
                    dedupe_key=f"gpu_job_failed:{job.id}", job_id=job.id)


def recover_stale(db, now=None, max_attempts=2) -> int:
    """Requeue (or fail) running jobs whose runner stopped renewing the lease."""
    now = now or utcnow()
    n = 0
    for job in db.scalars(select(TrainingJob).where(TrainingJob.status == "running",
                                                    TrainingJob.lease_until < now)):
        release_devices(db, job.id, now)
        if job.attempts < max_attempts:
            job.status, job.node, job.pid, job.device_ids, job.lease_until = "queued", None, None, [], None
            job.log_tail = (job.log_tail or "") + f"\n[scheduler] runner lost at {now:%H:%M:%S}; job requeued\n"
            notify(db, job.student_id, "gpu_job_requeued", f"Training job #{job.id} was requeued after a node failure.",
                   job_id=job.id)
        else:
            finish_job(db, job, "failed", error="runner lost too many times", now=now)
        raise_alert(db, "warning", "gpu_runner_lost", f"Runner {job.node} stopped renewing job #{job.id}",
                    dedupe_key=f"runner_lost:{job.id}:{job.attempts}", job_id=job.id)
        n += 1
    stale = now - timedelta(seconds=90)
    for d in db.scalars(select(GpuDevice).where(GpuDevice.status == "online", GpuDevice.last_seen_at < stale)):
        d.status = "offline"
        raise_alert(db, "warning", "gpu_device_offline", f"Device {d.name} on {d.node} stopped reporting",
                    dedupe_key=f"dev_offline:{d.id}:{now:%Y%m%d%H}", device_id=d.id)
    return n


def job_dict(j: TrainingJob, owner: Student | None = None, devices=None) -> dict:
    d = {"id": j.id, "name": j.name, "template": j.template, "params": j.params, "status": j.status,
         "gpus_requested": j.gpus_requested, "memory_mb": j.memory_mb, "max_runtime_minutes": j.max_runtime_minutes,
         "node": j.node, "device_ids": j.device_ids, "progress": j.progress, "metrics": j.metrics,
         "exit_code": j.exit_code, "error": j.error, "attempts": j.attempts, "cancel_requested": j.cancel_requested,
         "submitted_at": j.submitted_at, "started_at": j.started_at, "finished_at": j.finished_at,
         "student_id": j.student_id}
    if owner is not None:
        d["student"] = owner.name
    if devices is not None:
        d["devices"] = devices
    return d


def device_dict(d: GpuDevice, job_id=None) -> dict:
    return {"id": d.id, "name": d.name, "node": d.node, "index": d.device_index, "kind": d.kind,
            "memory_mb": d.memory_mb, "pool": d.pool, "status": d.status, "lab_id": d.lab_id,
            "utilization": d.utilization, "memory_used_mb": d.memory_used_mb, "last_seen_at": d.last_seen_at,
            "job_id": job_id}
