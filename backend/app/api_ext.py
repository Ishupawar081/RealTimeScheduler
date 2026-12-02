"""HTTP routes for physical seats, TeamSync direct bookings, GPU training, exceptional requests, attendance,
automatic allocation and the extended admin dashboard. Business rules live in the service modules."""
from datetime import date, datetime, time as dtime
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from . import admin_ops as ops, autoalloc, gpu, scheduling as sch, seats as st, teams as tm
from . import teamsync_consecutive as tsc, teamsync_nearby as tsn
from .auth import current_user, require_admin
from .common import DomainError, audit, get_policy
from .db import get_db
from .models import (Alert, AllocationRun, Booking, BookingRequest, Equipment, ExceptionRequest, GpuAllocation,
                     GpuDevice, Lab, LabSlot, Offer, Seat, Student, Team, TeamBooking, TeamMember, TrainingJob, utcnow)

router = APIRouter(prefix="/api")


def run(db, fn, *a, **kw):
    """Execute a service call in the request transaction; DomainError -> HTTP error, everything rolled back."""
    try:
        out = fn(db, *a, **kw)
        db.commit()
        return out
    except DomainError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    except Exception:
        db.rollback()
        raise


def slot_brief(s: LabSlot):
    return {"id": s.id, "lab_id": s.lab_id, "lab": s.lab.name, "start": s.start_time, "end": s.end_time,
            "capacity": s.capacity, "status": s.status}


# ===================================================================== labs, seats, direct booking (students)
@router.get("/labs/{lab_id}")
def lab_detail(lab_id: int, db=Depends(get_db), user=Depends(current_user)):
    lab = db.get(Lab, lab_id)
    if not lab:
        raise HTTPException(404, "lab not found")
    eq = [{"id": e.id, "name": e.name, "quantity": e.quantity, "status": e.status}
          for e in db.scalars(select(Equipment).where(Equipment.lab_id == lab_id).order_by(Equipment.name))]
    return {"id": lab.id, "name": lab.name, "location": lab.location, "description": lab.description,
            "equipment": lab.equipment, "equipment_items": eq, "active": lab.active,
            "seat_count": st.active_seat_count(db, lab_id),
            "gpus": [gpu.device_dict(d) for d in db.scalars(select(GpuDevice).where(GpuDevice.lab_id == lab_id))]}


@router.get("/slots/{slot_id}/seats")
def slot_seats(slot_id: int, db=Depends(get_db), user=Depends(current_user)):
    slot = db.get(LabSlot, slot_id)
    if not slot:
        raise HTTPException(404, "slot not found")
    return {"slot": slot_brief(slot)} | st.seat_map(db, slot, user.id)


class SeatBookIn(BaseModel):
    slot_id: int
    seat_id: int | None = None


@router.post("/bookings/seat", status_code=201)
def book_seat(body: SeatBookIn, db=Depends(get_db), user=Depends(current_user)):
    b = run(db, st.book_seat, user, body.slot_id, body.seat_id)
    return {"id": b.id, "slot_id": b.slot_id, "seat_id": b.seat_id,
            "seat": b.seat.label if b.seat_id else None}


@router.post("/bookings/{bid}/checkin")
def checkin(bid: int, db=Depends(get_db), user=Depends(current_user)):
    b = run(db, ops.check_in, user, bid)
    return {"checked_in_at": b.checked_in_at, "presence": b.presence}


# ===================================================================== TeamSync (two independent variants)
class ConsecutiveIn(BaseModel):
    slot_ids: list[int] = []
    start_slot_id: int | None = None
    count: int | None = Field(None, ge=1, le=6)


class NearbyIn(BaseModel):
    slot_id: int
    seat_ids: list[int] = []
    allow_nearby: bool = False


def tb_dict(db, tb: TeamBooking):
    slots = [slot_brief(s) for s in db.scalars(select(LabSlot).where(LabSlot.id.in_(tb.slot_ids))
                                               .order_by(LabSlot.start_time))]
    team = db.get(Team, tb.team_id)
    seats = dict(db.execute(select(Booking.student_id, Seat.label).join(Seat, Seat.id == Booking.seat_id)
                            .where(Booking.team_booking_id == tb.id, Booking.slot_id == tb.slot_ids[0])).all())
    names = dict(db.execute(select(Student.id, Student.name).where(Student.id.in_(tb.detail.get("members", [])))).all())
    return {"id": tb.id, "team_id": tb.team_id, "team": team.name if team else None, "kind": tb.kind,
            "status": tb.status, "lab_id": tb.lab_id, "slots": slots, "detail": tb.detail,
            "members": [{"id": m, "name": names.get(m), "seat": seats.get(m)} for m in tb.detail.get("members", [])],
            "created_at": tb.created_at, "leader_id": team.leader_id if team else None}


@router.post("/teams/{tid}/book/consecutive", status_code=201)
def team_book_consecutive(tid: int, body: ConsecutiveIn, idempotency_key: str | None = Header(None),
                          db=Depends(get_db), user=Depends(current_user)):
    tb, created = run(db, tsc.book_consecutive, user, tid, body.slot_ids or None, body.start_slot_id, body.count,
                      idempotency_key)
    return tb_dict(db, tb) | {"created": created}


@router.get("/teams/{tid}/nearby/preview")
def team_nearby_preview(tid: int, slot_id: int, allow_nearby: bool = False, db=Depends(get_db),
                        user=Depends(current_user)):
    return run(db, tsn.preview, user, tid, slot_id, allow_nearby)


@router.post("/teams/{tid}/book/nearby", status_code=201)
def team_book_nearby(tid: int, body: NearbyIn, idempotency_key: str | None = Header(None), db=Depends(get_db),
                     user=Depends(current_user)):
    tb, created = run(db, tsn.book_nearby, user, tid, body.slot_id, body.seat_ids or None, body.allow_nearby,
                      idempotency_key)
    return tb_dict(db, tb) | {"created": created}


@router.get("/teams/bookings/mine")
def my_team_bookings(db=Depends(get_db), user=Depends(current_user)):
    return [tb_dict(db, tb) for tb in tm.team_bookings_for(db, user.id)]


@router.post("/teams/bookings/{tbid}/cancel")
def team_booking_cancel(tbid: int, db=Depends(get_db), user=Depends(current_user)):
    ids = run(db, tm.cancel_group_booking, user, tbid)
    return {"released_events": [sch.handle_event(db, e) for e in ids]}


@router.get("/teams/{tid}/members")
def team_members(tid: int, db=Depends(get_db), user=Depends(current_user)):
    if not db.scalar(select(TeamMember.id).where(TeamMember.team_id == tid, TeamMember.student_id == user.id,
                                                 TeamMember.status.in_(("member", "invited")))):
        raise HTTPException(404, "team not found")
    rows = db.execute(select(TeamMember.student_id, TeamMember.status, Student.name, Student.email)
                      .join(Student, Student.id == TeamMember.student_id)
                      .where(TeamMember.team_id == tid, TeamMember.status.in_(("member", "invited")))).all()
    return [{"id": a, "status": b, "name": c, "email": d} for a, b, c, d in rows]


# ===================================================================== GPU training (students)
class JobIn(BaseModel):
    name: str = ""
    template: str
    params: dict = {}
    gpus: int = 1
    memory_mb: int = 1024
    max_runtime_minutes: int = 30
    command: str | None = None


def _devices_for(db, job):
    return [gpu.device_dict(d) for d in db.scalars(select(GpuDevice).where(GpuDevice.id.in_(job.device_ids or [])))]


@router.get("/gpu/templates")
def gpu_templates(db=Depends(get_db), user=Depends(current_user)):
    pol = get_policy(db)
    return {"templates": {k: {"title": v["title"], "params": {p: {"min": lo, "max": hi, "default": d}
                                                               for p, (lo, hi, d) in v["params"].items()}}
                          for k, v in gpu.TEMPLATES.items()},
            "allow_custom": pol["gpu_allow_custom_commands"], "capacity": gpu.batch_capacity(db),
            "limits": {k: pol[k] for k in ("gpu_max_running_per_student", "gpu_max_queued_per_student",
                                           "gpu_max_gpus_per_job", "gpu_max_runtime_minutes", "gpu_max_memory_mb")}}


@router.post("/gpu/jobs", status_code=201)
def gpu_submit(body: JobIn, idempotency_key: str | None = Header(None), db=Depends(get_db),
               user=Depends(current_user)):
    job, created = run(db, gpu.submit_job, user, body.name, body.template, body.params, body.gpus, body.memory_mb,
                       body.max_runtime_minutes, body.command, idempotency_key)
    return gpu.job_dict(job) | {"created": created}


@router.get("/gpu/jobs/mine")
def gpu_mine(db=Depends(get_db), user=Depends(current_user)):
    jobs = list(db.scalars(select(TrainingJob).where(TrainingJob.student_id == user.id)
                           .order_by(TrainingJob.id.desc()).limit(50)))
    q = [j.id for j in gpu.fair_queue(db, utcnow())]
    return [gpu.job_dict(j, devices=_devices_for(db, j)) | {"queue_position": (q.index(j.id) + 1) if j.id in q else None}
            for j in jobs]


@router.get("/gpu/jobs/{jid}")
def gpu_job(jid: int, db=Depends(get_db), user=Depends(current_user)):
    j = db.get(TrainingJob, jid)
    if not j or (j.student_id != user.id and user.role != "admin"):
        raise HTTPException(404, "job not found")
    return gpu.job_dict(j, devices=_devices_for(db, j)) | {"log": j.log_tail}


@router.post("/gpu/jobs/{jid}/cancel")
def gpu_cancel(jid: int, db=Depends(get_db), user=Depends(current_user)):
    return gpu.job_dict(run(db, gpu.cancel_job, user, jid, user.role == "admin"))


@router.get("/gpu/cluster")
def gpu_cluster(db=Depends(get_db), user=Depends(current_user)):
    active = dict(db.execute(select(GpuAllocation.device_id, GpuAllocation.job_id).where(GpuAllocation.active.is_(True))).all())
    devs = [gpu.device_dict(d, active.get(d.id)) for d in db.scalars(select(GpuDevice).order_by(GpuDevice.node, GpuDevice.device_index))]
    if user.role != "admin":
        for d in devs:
            d["job_id"] = "busy" if d["job_id"] else None
    counts = dict(db.execute(select(TrainingJob.status, func.count()).group_by(TrainingJob.status)).all())
    return {"devices": devs, "queued": counts.get("queued", 0), "running": counts.get("running", 0)}


# ===================================================================== exceptional requests
class ExceptionIn(BaseModel):
    slot_id: int
    seat_id: int | None = None
    reason: str


class DecideIn(BaseModel):
    approve: bool
    note: str = ""


def exc_dict(db, x: ExceptionRequest):
    s = db.get(LabSlot, x.slot_id)
    stu = db.get(Student, x.student_id)
    return {"id": x.id, "student_id": x.student_id, "student": stu.name if stu else None, "slot": slot_brief(s),
            "seat_id": x.seat_id, "reason": x.reason, "status": x.status, "admin_note": x.admin_note,
            "booking_id": x.booking_id, "created_at": x.created_at, "decided_at": x.decided_at}


@router.post("/exceptions", status_code=201)
def exc_create(body: ExceptionIn, db=Depends(get_db), user=Depends(current_user)):
    return exc_dict(db, run(db, ops.create_exception, user, body.slot_id, body.reason, body.seat_id))


@router.get("/exceptions/mine")
def exc_mine(db=Depends(get_db), user=Depends(current_user)):
    return [exc_dict(db, x) for x in db.scalars(select(ExceptionRequest).where(ExceptionRequest.student_id == user.id)
                                                 .order_by(ExceptionRequest.id.desc()))]


@router.post("/exceptions/{xid}/cancel")
def exc_cancel(xid: int, db=Depends(get_db), user=Depends(current_user)):
    x = db.get(ExceptionRequest, xid)
    if not x or x.student_id != user.id or x.status != "pending":
        raise HTTPException(404, "pending request not found")
    x.status = "cancelled"
    db.commit()
    return {"ok": True}


@router.get("/admin/exceptions")
def admin_exceptions(status: str | None = None, db=Depends(get_db), admin=Depends(require_admin)):
    q = select(ExceptionRequest).order_by(ExceptionRequest.id.desc()).limit(300)
    if status:
        q = q.where(ExceptionRequest.status == status)
    return [exc_dict(db, x) for x in db.scalars(q)]


@router.post("/admin/exceptions/{xid}/decide")
def admin_decide(xid: int, body: DecideIn, db=Depends(get_db), admin=Depends(require_admin)):
    return exc_dict(db, run(db, ops.decide_exception, admin, xid, body.approve, body.note))


# ===================================================================== automatic allocation scheduler (admin)
class SchedIn(BaseModel):
    enabled: bool | None = None
    paused: bool | None = None
    interval_minutes: int | None = Field(None, ge=1, le=1440)


@router.get("/admin/scheduler")
def sched_get(db=Depends(get_db), admin=Depends(require_admin)):
    s = autoalloc.get_state(db)
    db.commit()
    rnd = sch.current_round(db)
    pend = autoalloc.pending_counts(db, rnd.id) if rnd else (0, 0)
    return autoalloc.state_dict(s) | {"current_round": rnd and {"id": rnd.id, "number": rnd.number,
                                                                "deadline": rnd.deadline},
                                      "pending_requests": pend[0], "pending_team_requests": pend[1]}


@router.put("/admin/scheduler")
def sched_put(body: SchedIn, db=Depends(get_db), admin=Depends(require_admin)):
    s = run(db, autoalloc.configure, admin.id, body.enabled, body.paused, body.interval_minutes)
    return autoalloc.state_dict(s)


@router.post("/admin/scheduler/run")
def sched_run(db=Depends(get_db), admin=Depends(require_admin)):
    try:
        r = autoalloc.run_cycle(db, "manual")
    except DomainError as e:
        raise HTTPException(e.status, e.message)
    audit(db, admin.id, "scheduler.manual_run", "allocation_run", r.id)
    db.commit()
    return autoalloc.run_dict(r)


@router.get("/admin/scheduler/runs")
def sched_runs(limit: int = 50, db=Depends(get_db), admin=Depends(require_admin)):
    return [autoalloc.run_dict(r) for r in db.scalars(select(AllocationRun).order_by(AllocationRun.id.desc())
                                                       .limit(min(limit, 500)))]


# ===================================================================== alerts
@router.get("/admin/alerts")
def alerts(include_acknowledged: bool = False, db=Depends(get_db), admin=Depends(require_admin)):
    q = select(Alert).order_by(Alert.id.desc()).limit(200)
    if not include_acknowledged:
        q = q.where(Alert.acknowledged_at.is_(None))
    return [{"id": a.id, "severity": a.severity, "kind": a.kind, "message": a.message, "detail": a.detail,
             "created_at": a.created_at, "acknowledged_at": a.acknowledged_at} for a in db.scalars(q)]


@router.post("/admin/alerts/{aid}/ack")
def alert_ack(aid: int, db=Depends(get_db), admin=Depends(require_admin)):
    a = db.get(Alert, aid)
    if not a:
        raise HTTPException(404, "alert not found")
    a.acknowledged_at, a.acknowledged_by = utcnow(), admin.id
    if a.dedupe_key:
        a.dedupe_key = f"{a.dedupe_key}#ack{a.id}"   # a recurrence after acknowledgement alerts again
    db.commit()
    return {"ok": True}


@router.post("/admin/alerts/ack-all")
def alert_ack_all(db=Depends(get_db), admin=Depends(require_admin)):
    n = 0
    for a in db.scalars(select(Alert).where(Alert.acknowledged_at.is_(None))):
        a.acknowledged_at, a.acknowledged_by = utcnow(), admin.id
        if a.dedupe_key:
            a.dedupe_key = f"{a.dedupe_key}#ack{a.id}"
        n += 1
    db.commit()
    return {"acknowledged": n}


# ===================================================================== analytics
@router.get("/admin/analytics")
def analytics(days: int = 14, db=Depends(get_db), admin=Depends(require_admin)):
    return ops.dashboard(db, max(1, min(days, 365)))


# ===================================================================== resource management (admin)
class LabPatch(BaseModel):
    name: str | None = None
    location: str | None = None
    description: str | None = None
    active: bool | None = None
    equipment: str | None = None


class GridIn(BaseModel):
    rows: int = Field(ge=1, le=52)
    cols: int = Field(ge=1, le=40)
    aisle_after: list[int] = []
    gpu_cols: list[int] = []


class SeatPatch(BaseModel):
    status: str | None = None
    label: str | None = None
    has_gpu: bool | None = None


class EquipIn(BaseModel):
    name: str
    quantity: int = Field(1, ge=0, le=10000)
    status: str = "available"


class BulkSlotIn(BaseModel):
    lab_id: int
    date_from: date
    date_to: date
    day_start: dtime = dtime(9, 0)
    day_end: dtime = dtime(17, 0)
    duration_minutes: int | None = None
    capacity: int | None = Field(None, ge=1)
    weekdays: list[int] = [0, 1, 2, 3, 4]


class SlotPatch(BaseModel):
    capacity: int | None = Field(None, ge=1)
    status: str | None = None


class DeviceIn(BaseModel):
    pool: str | None = None
    status: str | None = None
    lab_id: int | None = None
    name: str | None = None


class StudentPatch(BaseModel):
    active: bool | None = None
    role: str | None = None


class PresenceIn(BaseModel):
    presence: str | None


@router.patch("/admin/labs/{lab_id}")
def lab_patch(lab_id: int, body: LabPatch, db=Depends(get_db), admin=Depends(require_admin)):
    lab = run(db, ops.update_lab, admin, lab_id, **body.model_dump())
    return {"id": lab.id, "name": lab.name, "active": lab.active}


@router.delete("/admin/labs/{lab_id}")
def lab_delete(lab_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    run(db, ops.delete_lab, admin, lab_id)
    return {"ok": True}


@router.post("/admin/labs/{lab_id}/seats/grid", status_code=201)
def lab_grid(lab_id: int, body: GridIn, db=Depends(get_db), admin=Depends(require_admin)):
    seats = run(db, st.generate_grid, lab_id, body.rows, body.cols, body.aisle_after, body.gpu_cols)
    audit(db, admin.id, "seat.grid", "lab", lab_id, rows=body.rows, cols=body.cols)
    db.commit()
    return {"created": len(seats)}


@router.get("/admin/labs/{lab_id}/seats")
def lab_seats(lab_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    return [{"id": s.id, "label": s.label, "row": s.row, "col": s.col, "status": s.status, "has_gpu": s.has_gpu}
            for s in db.scalars(select(Seat).where(Seat.lab_id == lab_id).order_by(Seat.row, Seat.col))]


@router.patch("/admin/seats/{seat_id}")
def seat_patch(seat_id: int, body: SeatPatch, db=Depends(get_db), admin=Depends(require_admin)):
    s = run(db, ops.update_seat, admin, seat_id, body.status, body.label, body.has_gpu)
    return {"id": s.id, "status": s.status, "label": s.label}


@router.get("/admin/labs/{lab_id}/equipment")
def equipment_list(lab_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    return [{"id": e.id, "name": e.name, "quantity": e.quantity, "status": e.status}
            for e in db.scalars(select(Equipment).where(Equipment.lab_id == lab_id).order_by(Equipment.name))]


@router.post("/admin/labs/{lab_id}/equipment", status_code=201)
def equipment_add(lab_id: int, body: EquipIn, db=Depends(get_db), admin=Depends(require_admin)):
    e = run(db, ops.upsert_equipment, admin, lab_id, body.name, body.quantity, body.status)
    return {"id": e.id}


@router.put("/admin/equipment/{eid}")
def equipment_put(eid: int, body: EquipIn, db=Depends(get_db), admin=Depends(require_admin)):
    e = db.get(Equipment, eid)
    if not e:
        raise HTTPException(404, "equipment not found")
    run(db, ops.upsert_equipment, admin, e.lab_id, body.name, body.quantity, body.status, eid)
    return {"ok": True}


@router.delete("/admin/equipment/{eid}")
def equipment_del(eid: int, db=Depends(get_db), admin=Depends(require_admin)):
    run(db, ops.delete_equipment, admin, eid)
    return {"ok": True}


@router.post("/admin/slots/bulk", status_code=201)
def slots_bulk(body: BulkSlotIn, db=Depends(get_db), admin=Depends(require_admin)):
    made = run(db, ops.bulk_slots, admin, body.lab_id, body.date_from, body.date_to, body.day_start, body.day_end,
               body.duration_minutes, body.capacity, body.weekdays)
    return {"created": len(made)}


@router.patch("/admin/slots/{slot_id}")
def slot_patch(slot_id: int, body: SlotPatch, db=Depends(get_db), admin=Depends(require_admin)):
    s = run(db, ops.update_slot, admin, slot_id, body.capacity, body.status)
    return {"id": s.id, "capacity": s.capacity, "status": s.status}


@router.get("/admin/gpu/devices")
def devices(db=Depends(get_db), admin=Depends(require_admin)):
    active = dict(db.execute(select(GpuAllocation.device_id, GpuAllocation.job_id).where(GpuAllocation.active.is_(True))).all())
    return [gpu.device_dict(d, active.get(d.id)) for d in db.scalars(select(GpuDevice).order_by(GpuDevice.node, GpuDevice.device_index))]


@router.patch("/admin/gpu/devices/{did}")
def device_patch(did: int, body: DeviceIn, db=Depends(get_db), admin=Depends(require_admin)):
    d = db.get(GpuDevice, did)
    if not d:
        raise HTTPException(404, "device not found")
    if body.pool is not None:
        if body.pool not in ("batch", "interactive"):
            raise HTTPException(400, "pool must be batch or interactive")
        d.pool = body.pool
    if body.status is not None:
        if body.status not in ("online", "maintenance"):
            raise HTTPException(400, "status must be online or maintenance")
        d.status = body.status
    if body.lab_id is not None:
        d.lab_id = body.lab_id or None
    if body.name:
        d.name = body.name[:120]
    audit(db, admin.id, "gpu.device_update", "gpu_device", did, **body.model_dump(exclude_none=True))
    db.commit()
    return gpu.device_dict(d)


@router.get("/admin/gpu/jobs")
def admin_jobs(status: str | None = None, db=Depends(get_db), admin=Depends(require_admin)):
    q = select(TrainingJob).order_by(TrainingJob.id.desc()).limit(300)
    if status:
        q = q.where(TrainingJob.status == status)
    names = dict(db.execute(select(Student.id, Student.name)).all())
    return [gpu.job_dict(j) | {"student": names.get(j.student_id)} for j in db.scalars(q)]


@router.get("/admin/students")
def admin_students(db=Depends(get_db), admin=Depends(require_admin)):
    return ops.students_overview(db)


@router.patch("/admin/students/{sid}")
def admin_student_patch(sid: int, body: StudentPatch, db=Depends(get_db), admin=Depends(require_admin)):
    s = run(db, ops.update_student, admin, sid, body.active, body.role)
    return {"id": s.id, "active": s.active, "role": s.role}


@router.get("/admin/students/{sid}/bookings")
def admin_student_bookings(sid: int, db=Depends(get_db), admin=Depends(require_admin)):
    return [{"id": b.id, "status": b.status, "source": b.source, "slot": slot_brief(b.slot),
             "seat": b.seat.label if b.seat_id else None, "presence": b.presence}
            for b in db.scalars(select(Booking).where(Booking.student_id == sid).order_by(Booking.id.desc()))]


@router.post("/admin/bookings/{bid}/cancel")
def admin_cancel(bid: int, db=Depends(get_db), admin=Depends(require_admin)):
    b = db.get(Booking, bid)
    if not b:
        raise HTTPException(404, "booking not found")
    ev = run(db, sch.cancel_booking, admin, bid, True)
    return {"cancelled": True, "reallocation": sch.handle_event(db, ev.id)}


@router.post("/admin/team-bookings/{tbid}/cancel")
def admin_team_cancel(tbid: int, db=Depends(get_db), admin=Depends(require_admin)):
    ids = run(db, tm.cancel_group_booking, admin, tbid, True)
    return {"released_events": [sch.handle_event(db, e) for e in ids]}


@router.get("/admin/teams")
def admin_teams(db=Depends(get_db), admin=Depends(require_admin)):
    names = dict(db.execute(select(Student.id, Student.name)).all())
    out = []
    for t in db.scalars(select(Team).order_by(Team.id.desc()).limit(300)):
        mem = list(db.execute(select(TeamMember.student_id, TeamMember.status).where(
            TeamMember.team_id == t.id, TeamMember.status.in_(("member", "invited")))).all())
        out.append({"id": t.id, "name": t.name, "leader_id": t.leader_id, "leader": names.get(t.leader_id),
                    "members": [{"id": m, "name": names.get(m), "status": s} for m, s in mem]})
    return out


@router.get("/admin/team-bookings")
def admin_team_bookings(db=Depends(get_db), admin=Depends(require_admin)):
    return [tb_dict(db, tb) for tb in db.scalars(select(TeamBooking).order_by(TeamBooking.id.desc()).limit(200))]


@router.get("/admin/waitlist")
def admin_waitlist(db=Depends(get_db), admin=Depends(require_admin)):
    """The live fairness queue of the open round, in the exact order allocation would use, plus held offers."""
    from .scheduler_core import rank, weights_from_policy
    rnd = sch.current_round(db)
    pol = get_policy(db)
    queue = []
    if rnd:
        reqs = list(db.scalars(select(BookingRequest).where(BookingRequest.round_id == rnd.id,
                                                             BookingRequest.status == "waiting")))
        cands, _ = sch.build_candidates(db, reqs, {}, rnd.number, pol["fairness_window_rounds"])
        names = dict(db.execute(select(Student.id, Student.name)).all())
        by = {r.student_id: r for r in reqs}
        for i, c in enumerate(rank(cands, rnd.policy, rnd.seed, rnd.id, weights_from_policy(pol))):
            r = by[c.student_id]
            queue.append({"position": i + 1, "request_id": r.id, "student_id": c.student_id,
                          "student": names.get(c.student_id), "missed_previous": c.missed_prev,
                          "consecutive_failures": c.consecutive, "carried": bool(r.carried_from_id),
                          "preferences": [p.slot_id for p in r.preferences], "submitted_at": r.submitted_at})
    offers = [{"id": o.id, "student_id": o.student_id, "slot_id": o.slot_id, "status": o.status,
               "expires_at": o.expires_at} for o in db.scalars(select(Offer).order_by(Offer.id.desc()).limit(100))]
    return {"round": rnd and {"id": rnd.id, "number": rnd.number, "deadline": rnd.deadline, "policy": rnd.policy},
            "queue": queue, "offers": offers}


@router.get("/admin/attendance")
def attendance(day: date | None = None, db=Depends(get_db), admin=Depends(require_admin)):
    d = day or utcnow().date()
    start, end = datetime.combine(d, dtime(0)), datetime.combine(d, dtime(23, 59, 59))
    rows = db.scalars(select(Booking).join(LabSlot, LabSlot.id == Booking.slot_id).where(
        Booking.status == "confirmed", LabSlot.start_time >= start, LabSlot.start_time <= end)
        .order_by(LabSlot.start_time))
    names = dict(db.execute(select(Student.id, Student.name)).all())
    return [{"booking_id": b.id, "student": names.get(b.student_id), "student_id": b.student_id,
             "slot": slot_brief(b.slot), "seat": b.seat.label if b.seat_id else None,
             "presence": b.presence, "checked_in_at": b.checked_in_at, "attendance_state": b.attendance_state}
            for b in rows]


@router.post("/admin/bookings/{bid}/presence")
def presence(bid: int, body: PresenceIn, db=Depends(get_db), admin=Depends(require_admin)):
    b = run(db, ops.mark_presence, admin, bid, body.presence)
    return {"presence": b.presence}
