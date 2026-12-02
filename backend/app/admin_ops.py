"""Administrator operations that are not part of allocation itself: resource management, students, exceptional
requests, attendance, integrity monitoring and live (non-simulated) analytics."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, time as dtime
from sqlalchemy import select, func
from .analytics import jains_index
from .common import DomainError, audit, get_policy, notify, raise_alert
from .models import (AllocationHistory, AllocationRound, AllocationRun, Booking, BookingRequest, Equipment,
                     ExceptionRequest, Lab, LabSlot, Seat, Student, StudentFairness, TrainingJob, GpuDevice, utcnow)
from .seats import active_seat_count, book_seat


# ------------------------------------------------------------------ labs & equipment
def sync_lab_equipment(db, lab_id):
    """Lab.equipment (csv) is what request feasibility checks; derive it from available Equipment rows."""
    lab = db.get(Lab, lab_id)
    rows = list(db.scalars(select(Equipment.name).where(Equipment.lab_id == lab_id, Equipment.status == "available",
                                                        Equipment.quantity > 0).order_by(Equipment.name)))
    if rows or db.scalar(select(func.count()).select_from(Equipment).where(Equipment.lab_id == lab_id)):
        lab.equipment = ",".join(rows)


def update_lab(db, admin, lab_id, **fields):
    lab = db.get(Lab, lab_id)
    if not lab:
        raise DomainError("lab not found", 404)
    for k in ("name", "location", "description", "active", "equipment"):
        if fields.get(k) is not None:
            setattr(lab, k, fields[k])
    audit(db, admin.id, "lab.update", "lab", lab_id, **{k: v for k, v in fields.items() if v is not None})
    return lab


def delete_lab(db, admin, lab_id):
    lab = db.get(Lab, lab_id)
    if not lab:
        raise DomainError("lab not found", 404)
    if db.scalar(select(func.count()).select_from(LabSlot).where(LabSlot.lab_id == lab_id)):
        raise DomainError("lab has time slots; deactivate it instead of deleting", 409)
    for s in db.scalars(select(Seat).where(Seat.lab_id == lab_id)):
        db.delete(s)
    for e in db.scalars(select(Equipment).where(Equipment.lab_id == lab_id)):
        db.delete(e)
    db.delete(lab)
    audit(db, admin.id, "lab.delete", "lab", lab_id)


def upsert_equipment(db, admin, lab_id, name, quantity=1, status="available", equipment_id=None):
    if status not in ("available", "maintenance"):
        raise DomainError("status must be available or maintenance")
    if not db.get(Lab, lab_id):
        raise DomainError("lab not found", 404)
    name = name.strip().lower()
    if not name or "," in name:
        raise DomainError("equipment name is required and may not contain commas")
    e = db.get(Equipment, equipment_id) if equipment_id else db.scalar(
        select(Equipment).where(Equipment.lab_id == lab_id, Equipment.name == name))
    if e is None:
        e = Equipment(lab_id=lab_id, name=name)
        db.add(e)
    e.name, e.quantity, e.status = name, max(0, int(quantity)), status
    db.flush()
    sync_lab_equipment(db, lab_id)
    audit(db, admin.id, "equipment.upsert", "equipment", e.id, name=name, quantity=quantity, status=status)
    return e


def delete_equipment(db, admin, equipment_id):
    e = db.get(Equipment, equipment_id)
    if not e:
        raise DomainError("equipment not found", 404)
    lab_id = e.lab_id
    db.delete(e)
    db.flush()
    sync_lab_equipment(db, lab_id)
    audit(db, admin.id, "equipment.delete", "equipment", equipment_id)


# ------------------------------------------------------------------ slots & seats
def check_capacity_vs_seats(db, lab_id, capacity):
    seats = active_seat_count(db, lab_id)
    if seats and capacity > seats:
        raise DomainError(f"capacity {capacity} exceeds the {seats} active seats of this lab", 400)


def bulk_slots(db, admin, lab_id, date_from, date_to, day_start, day_end, duration_minutes=None, capacity=None,
               weekdays=(0, 1, 2, 3, 4)):
    """Generate back-to-back slots [day_start, day_end) on the chosen weekdays. Existing (lab, start) slots are skipped,
    so the operation is idempotent. Times are UTC."""
    lab = db.get(Lab, lab_id)
    if not lab:
        raise DomainError("lab not found", 404)
    dur = int(duration_minutes or get_policy(db)["default_slot_minutes"])
    if not 15 <= dur <= 600:
        raise DomainError("duration must be 15..600 minutes")
    if date_to < date_from or (date_to - date_from).days > 92:
        raise DomainError("date range must be 0..92 days")
    cap = capacity or active_seat_count(db, lab_id) or lab.seats or 1
    check_capacity_vs_seats(db, lab_id, cap)
    existing = set(db.scalars(select(LabSlot.start_time).where(LabSlot.lab_id == lab_id)))
    made, d = [], date_from
    while d <= date_to:
        if d.weekday() in set(weekdays):
            t = datetime.combine(d, day_start)
            end_day = datetime.combine(d, day_end)
            while t + timedelta(minutes=dur) <= end_day:
                if t not in existing and t > utcnow():
                    s = LabSlot(lab_id=lab_id, start_time=t, end_time=t + timedelta(minutes=dur), capacity=cap)
                    db.add(s)
                    made.append(s)
                t += timedelta(minutes=dur)
        d += timedelta(days=1)
    db.flush()
    audit(db, admin.id, "slot.bulk_create", "lab", lab_id, created=len(made))
    return made


def update_slot(db, admin, slot_id, capacity=None, status=None):
    from .scheduling import remaining_capacity
    s = db.scalar(select(LabSlot).where(LabSlot.id == slot_id).with_for_update())
    if not s:
        raise DomainError("slot not found", 404)
    if capacity is not None:
        used = s.capacity - remaining_capacity(db, [s.id])[s.id]
        if capacity < used:
            raise DomainError(f"{used} seats are booked or held; capacity cannot go below that", 409)
        check_capacity_vs_seats(db, s.lab_id, capacity)
        s.capacity = capacity
    if status is not None:
        if status not in ("open", "closed"):
            raise DomainError("status must be open or closed")
        if status == "closed" and db.scalar(select(func.count()).select_from(Booking).where(
                Booking.slot_id == slot_id, Booking.status == "confirmed")):
            raise DomainError("slot has confirmed bookings; cancel them first", 409)
        s.status = status
    audit(db, admin.id, "slot.update", "slot", slot_id, capacity=capacity, status=status)
    return s


def update_seat(db, admin, seat_id, status=None, label=None, has_gpu=None):
    seat = db.get(Seat, seat_id)
    if not seat:
        raise DomainError("seat not found", 404)
    if status is not None:
        if status not in ("active", "disabled"):
            raise DomainError("status must be active or disabled")
        if status == "disabled":
            future = db.scalar(select(func.count()).select_from(Booking).join(LabSlot, LabSlot.id == Booking.slot_id)
                               .where(Booking.seat_id == seat_id, Booking.status == "confirmed",
                                      LabSlot.end_time > utcnow()))
            if future:
                raise DomainError(f"seat has {future} upcoming booking(s); cancel or move them first", 409)
            over = db.scalar(select(func.max(LabSlot.capacity)).where(LabSlot.lab_id == seat.lab_id,
                                                                     LabSlot.status == "open",
                                                                     LabSlot.start_time > utcnow()))
            if over and over > active_seat_count(db, seat.lab_id) - 1:
                raise_alert(db, "warning", "capacity_conflict",
                            f"Lab {seat.lab_id}: open slots have capacity {over} but only "
                            f"{active_seat_count(db, seat.lab_id) - 1} active seats remain after disabling {seat.label}",
                            dedupe_key=f"cap_conflict:{seat.lab_id}:{utcnow():%Y%m%d%H}", lab_id=seat.lab_id)
        seat.status = status
    if label:
        seat.label = label[:16]
    if has_gpu is not None:
        seat.has_gpu = bool(has_gpu)
    audit(db, admin.id, "seat.update", "seat", seat_id, status=status, label=label)
    return seat


# ------------------------------------------------------------------ students
def students_overview(db):
    counts = dict(db.execute(select(Booking.student_id, func.count()).where(Booking.status == "confirmed")
                             .group_by(Booking.student_id)).all())
    cancels = dict(db.execute(select(Booking.student_id, func.count()).where(Booking.status == "cancelled")
                              .group_by(Booking.student_id)).all())
    waiting = dict(db.execute(select(BookingRequest.student_id, func.count()).where(BookingRequest.status == "waiting")
                              .group_by(BookingRequest.student_id)).all())
    fair = {f.student_id: f for f in db.scalars(select(StudentFairness))}
    out = []
    for s in db.scalars(select(Student).order_by(Student.id)):
        f = fair.get(s.id)
        out.append({"id": s.id, "email": s.email, "name": s.name, "dept": s.dept, "role": s.role, "active": s.active,
                    "created_at": s.created_at, "bookings": counts.get(s.id, 0), "cancellations": cancels.get(s.id, 0),
                    "waiting_requests": waiting.get(s.id, 0),
                    "fairness": f and {"missed_previous": f.missed_previous,
                                       "consecutive_failures": f.consecutive_failures,
                                       "total_failures": f.total_failures, "total_allocations": f.total_allocations}})
    return out


def update_student(db, admin, student_id, active=None, role=None):
    s = db.get(Student, student_id)
    if not s:
        raise DomainError("student not found", 404)
    if s.id == admin.id and (active is False or role == "student"):
        raise DomainError("you cannot deactivate or demote yourself", 409)
    if active is not None:
        s.active = bool(active)
    if role is not None:
        if role not in ("student", "admin"):
            raise DomainError("role must be student or admin")
        s.role = role
    audit(db, admin.id, "student.update", "student", student_id, active=active, role=role)
    return s


# ------------------------------------------------------------------ exceptional requests
def create_exception(db, student, slot_id, reason, seat_id=None):
    slot = db.get(LabSlot, slot_id)
    if not slot or slot.start_time <= utcnow():
        raise DomainError("slot not found or already started", 404)
    if len((reason or "").strip()) < 10:
        raise DomainError("explain the reason (at least 10 characters)")
    if seat_id is not None:
        seat = db.get(Seat, seat_id)
        if not seat or seat.lab_id != slot.lab_id:
            raise DomainError("seat does not belong to this slot's lab")
    if db.scalar(select(ExceptionRequest.id).where(ExceptionRequest.student_id == student.id,
                                                   ExceptionRequest.slot_id == slot_id,
                                                   ExceptionRequest.status == "pending")):
        raise DomainError("you already have a pending exceptional request for this slot", 409)
    x = ExceptionRequest(student_id=student.id, slot_id=slot_id, seat_id=seat_id, reason=reason.strip())
    db.add(x)
    db.flush()
    audit(db, student.id, "exception.create", "exception", x.id, slot=slot_id)
    return x


def decide_exception(db, admin, exception_id, approve: bool, note=""):
    x = db.scalar(select(ExceptionRequest).where(ExceptionRequest.id == exception_id).with_for_update())
    if not x or x.status != "pending":
        raise DomainError("pending exceptional request not found", 404)
    x.admin_id, x.admin_note, x.decided_at = admin.id, note or "", utcnow()
    if approve:
        stu = db.get(Student, x.student_id)
        slot = db.get(LabSlot, x.slot_id)
        if slot.status != "open":          # an exception may target a closed slot: admin re-opens it for this booking
            slot.status = "open"
        b = book_seat(db, stu, x.slot_id, x.seat_id, source="exception", enforce_rules=False)
        x.status, x.booking_id = "approved", b.id
        notify(db, x.student_id, "exception_approved", "Your exceptional booking request was approved.",
               exception_id=x.id, booking_id=b.id)
    else:
        x.status = "rejected"
        notify(db, x.student_id, "exception_rejected",
               "Your exceptional booking request was rejected" + (f": {note}" if note else "."), exception_id=x.id)
    audit(db, admin.id, "exception.approve" if approve else "exception.reject", "exception", x.id, note=note)
    return x


# ------------------------------------------------------------------ attendance
def check_in(db, student, booking_id, now=None):
    now = now or utcnow()
    b = db.get(Booking, booking_id)
    if not b or b.student_id != student.id or b.status != "confirmed":
        raise DomainError("booking not found", 404)
    win = timedelta(minutes=get_policy(db)["checkin_window_minutes"])
    if not (b.slot.start_time - win <= now <= b.slot.end_time):
        raise DomainError(f"check-in opens {win.seconds // 60} min before the start and closes at the end", 409)
    b.checked_in_at, b.presence = now, "present"
    audit(db, student.id, "attendance.checkin", "booking", b.id)
    return b


def mark_presence(db, admin, booking_id, presence):
    if presence not in ("present", "no_show", None):
        raise DomainError("presence must be present or no_show")
    b = db.get(Booking, booking_id)
    if not b or b.status != "confirmed":
        raise DomainError("booking not found", 404)
    b.presence = presence
    audit(db, admin.id, "attendance.mark", "booking", b.id, presence=presence)
    return b


# ------------------------------------------------------------------ integrity monitoring
def integrity_check(db, now=None) -> int:
    """Detect resource conflicts that constraints cannot express and raise alerts (deduplicated per hour)."""
    now = now or utcnow()
    n = 0
    over = db.execute(select(LabSlot.id, LabSlot.capacity, func.count(Booking.id))
                      .join(Booking, Booking.slot_id == LabSlot.id)
                      .where(Booking.status == "confirmed", LabSlot.end_time > now)
                      .group_by(LabSlot.id, LabSlot.capacity)).all()
    for sid, cap, used in over:
        if used > cap:
            n += bool(raise_alert(db, "critical", "overbooked_slot", f"Slot {sid} has {used} bookings for capacity {cap}",
                                  dedupe_key=f"overbooked:{sid}:{now:%Y%m%d%H}", slot_id=sid))
    seat_counts = dict(db.execute(select(Seat.lab_id, func.count()).where(Seat.status == "active")
                                  .group_by(Seat.lab_id)).all())
    for lab_id, mx in db.execute(select(LabSlot.lab_id, func.max(LabSlot.capacity)).where(
            LabSlot.status == "open", LabSlot.start_time > now).group_by(LabSlot.lab_id)).all():
        if lab_id in seat_counts and mx > seat_counts[lab_id]:
            n += bool(raise_alert(db, "warning", "capacity_conflict",
                                  f"Lab {lab_id}: slot capacity {mx} exceeds {seat_counts[lab_id]} active seats",
                                  dedupe_key=f"cap_conflict:{lab_id}:{now:%Y%m%d%H}", lab_id=lab_id))
    return n


# ------------------------------------------------------------------ live analytics
def dashboard(db, days=14, now=None) -> dict:
    now = now or utcnow()
    since = now - timedelta(days=days)
    labs = {l.id: l.name for l in db.scalars(select(Lab))}
    # utilisation: booked seat-hours / offered seat-hours over slots that started in the window (or start soon)
    util = defaultdict(lambda: [0.0, 0.0])
    slots = list(db.scalars(select(LabSlot).where(LabSlot.start_time >= since, LabSlot.status == "open")))
    used = dict(db.execute(select(Booking.slot_id, func.count()).where(Booking.status == "confirmed",
                                                                       Booking.slot_id.in_([s.id for s in slots]))
                           .group_by(Booking.slot_id)).all()) if slots else {}
    for s in slots:
        h = (s.end_time - s.start_time).total_seconds() / 3600
        util[s.lab_id][0] += used.get(s.id, 0) * h
        util[s.lab_id][1] += s.capacity * h
    per_lab = [{"lab_id": k, "lab": labs.get(k, k), "booked_hours": round(v[0], 2), "offered_hours": round(v[1], 2),
                "utilization": round(v[0] / v[1], 4) if v[1] else 0.0} for k, v in sorted(util.items())]
    tot_b, tot_o = sum(v[0] for v in util.values()), sum(v[1] for v in util.values())
    # allocation outcomes from history
    hist = list(db.execute(select(AllocationHistory.round_id, AllocationHistory.student_id, AllocationHistory.outcome,
                                  AllocationHistory.request_id, AllocationHistory.created_at)
                           .where(AllocationHistory.created_at >= since)).all())
    ok = sum(1 for h in hist if h.outcome == "allocated")
    per_round = defaultdict(lambda: [0, 0])
    for h in hist:
        per_round[h.round_id][0 if h.outcome == "allocated" else 1] += 1
    rnums = dict(db.execute(select(AllocationRound.id, AllocationRound.number)).all())
    rounds = [{"round_id": r, "number": rnums.get(r), "allocated": a, "unsuccessful": u,
               "success_rate": round(a / (a + u), 4) if a + u else 0.0}
              for r, (a, u) in sorted(per_round.items(), key=lambda kv: rnums.get(kv[0], 0))][-12:]
    # fairness: Jain's index over allocations per participating student
    alloc = Counter(h.student_id for h in hist if h.outcome == "allocated")
    participants = {h.student_id for h in hist}
    jain = jains_index([alloc.get(s, 0) for s in participants]) if participants else 1.0
    # waiting: rounds until success (carried-from chain length) and minutes from first submission to allocation
    reqs = {r.id: r for r in db.scalars(select(BookingRequest).where(BookingRequest.submitted_at >= since - timedelta(days=30)))}
    waits_rounds, waits_min = [], []
    for h in hist:
        if h.outcome != "allocated" or h.request_id not in reqs:
            continue
        r, n = reqs[h.request_id], 0
        while r.carried_from_id and r.carried_from_id in reqs:
            r, n = reqs[r.carried_from_id], n + 1
        waits_rounds.append(n)
        waits_min.append(max(0.0, (h.created_at - r.submitted_at).total_seconds() / 60))
    # cancellations
    made = db.scalar(select(func.count()).select_from(Booking).where(Booking.created_at >= since)) or 0
    canc = list(db.scalars(select(Booking.cancelled_at).where(Booking.status == "cancelled",
                                                              Booking.cancelled_at >= since)))
    by_day = Counter(c.date().isoformat() for c in canc)
    # automatic allocation runs
    runs = list(db.scalars(select(AllocationRun).where(AllocationRun.started_at >= since)))
    rstat = Counter(r.status for r in runs)
    # GPU
    jobs = Counter(db.scalars(select(TrainingJob.status).where(TrainingJob.submitted_at >= since)))
    devs = list(db.scalars(select(GpuDevice)))
    return {
        "window_days": days,
        "utilization": {"overall": round(tot_b / tot_o, 4) if tot_o else 0.0, "per_lab": per_lab},
        "allocation": {"decisions": len(hist), "allocated": ok, "success_rate": round(ok / len(hist), 4) if hist else 0.0,
                       "per_round": rounds},
        "fairness": {"jain_index": round(jain, 4), "students": len(participants),
                     "allocation_distribution": dict(Counter(alloc.get(s, 0) for s in participants))},
        "waiting": {"avg_rounds": round(sum(waits_rounds) / len(waits_rounds), 3) if waits_rounds else 0.0,
                    "avg_minutes": round(sum(waits_min) / len(waits_min), 1) if waits_min else 0.0,
                    "samples": len(waits_rounds)},
        "cancellations": {"count": len(canc), "rate": round(len(canc) / made, 4) if made else 0.0,
                          "by_day": dict(sorted(by_day.items()))},
        "runs": {"total": len(runs), "by_status": dict(rstat),
                 "avg_duration_ms": round(sum(r.duration_ms for r in runs) / len(runs), 1) if runs else 0.0},
        "gpu": {"jobs_by_status": dict(jobs), "devices": len(devs),
                "devices_online": sum(1 for d in devs if d.status == "online"),
                "avg_utilization": round(sum(d.utilization for d in devs) / len(devs), 1) if devs else 0.0},
    }
