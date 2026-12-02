"""Physical seats: layouts, seat maps, direct seat booking and automatic seat assignment.

Concurrency model (PostgreSQL): the LabSlot row is locked FOR UPDATE before capacity is checked, so two
bookings for the same slot serialize; the partial unique index uq_slot_seat_active (slot_id, seat_id WHERE
confirmed) makes a double-booked seat impossible even if a code path forgot the lock, and uq_active_booking
stops one student holding the same slot twice. Any IntegrityError is reported as a 409 conflict."""
from datetime import timedelta
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from .common import DomainError, audit, get_policy, notify
from .models import (Booking, BookingPreference, BookingRequest, AllocationRound, Lab, LabSlot, Seat,
                     utcnow)


def row_label(r: int) -> str:
    s, r = "", r
    while True:
        s = chr(ord("A") + r % 26) + s
        r = r // 26 - 1
        if r < 0:
            return s


def active_seat_count(db, lab_id) -> int:
    return db.scalar(select(func.count()).select_from(Seat).where(Seat.lab_id == lab_id,
                                                                  Seat.status == "active")) or 0


def generate_grid(db, lab_id, rows: int, cols: int, aisle_after: list[int] | None = None, gpu_cols=()):
    """Create a rows x cols grid. `aisle_after` = column numbers after which an aisle gap is left
    (gaps break adjacency, exactly like a real corridor). Refuses if the lab already has booked seats."""
    if not (1 <= rows <= 26 * 2 and 1 <= cols <= 40):
        raise DomainError("rows must be 1..52 and cols 1..40")
    lab = db.get(Lab, lab_id)
    if not lab:
        raise DomainError("lab not found", 404)
    existing = list(db.scalars(select(Seat).where(Seat.lab_id == lab_id)))
    if existing:
        used = db.scalar(select(func.count()).select_from(Booking).where(
            Booking.seat_id.in_([s.id for s in existing])))
        if used:
            raise DomainError("this lab already has seats with bookings; edit seats individually", 409)
        for s in existing:
            db.delete(s)
        db.flush()
    aisle_after = sorted(set(aisle_after or []))
    out = []
    for r in range(rows):
        x = 0
        for c in range(cols):
            out.append(Seat(lab_id=lab_id, label=f"{row_label(r)}{c + 1}", row=r, col=x,
                            has_gpu=(c + 1) in set(gpu_cols)))
            x += 1
            if (c + 1) in aisle_after:
                x += 1                      # physical gap
    db.add_all(out)
    lab.seats = len(out)
    db.flush()
    return out


def taken_seat_ids(db, slot_id) -> set[int]:
    return set(db.scalars(select(Booking.seat_id).where(Booking.slot_id == slot_id, Booking.status == "confirmed",
                                                        Booking.seat_id.is_not(None))))


def free_seats(db, slot: LabSlot) -> list[Seat]:
    taken = taken_seat_ids(db, slot.id)
    return [s for s in db.scalars(select(Seat).where(Seat.lab_id == slot.lab_id, Seat.status == "active")
                                  .order_by(Seat.row, Seat.col)) if s.id not in taken]


class SeatPicker:
    """Assigns the lowest (row, col) free seat per slot during one transaction (rounds, reallocation).
    Labs without a seat layout get seat_id=None (capacity-only, the legacy behaviour)."""

    def __init__(self, db):
        self.db, self._free = db, {}

    def take(self, slot_id) -> int | None:
        if slot_id not in self._free:
            slot = self.db.get(LabSlot, slot_id)
            self._free[slot_id] = [s.id for s in free_seats(self.db, slot)]
        lst = self._free[slot_id]
        return lst.pop(0) if lst else None


def seat_map(db, slot: LabSlot, viewer_id: int) -> dict:
    from .scheduling import remaining_capacity
    seats = list(db.scalars(select(Seat).where(Seat.lab_id == slot.lab_id).order_by(Seat.row, Seat.col)))
    owners = dict(db.execute(select(Booking.seat_id, Booking.student_id).where(
        Booking.slot_id == slot.id, Booking.status == "confirmed", Booking.seat_id.is_not(None))).all())
    rem = remaining_capacity(db, [slot.id])[slot.id]
    reserved = queue_reserved(db, slot.id)
    out = []
    for s in seats:
        state = ("disabled" if s.status != "active" else "mine" if owners.get(s.id) == viewer_id
                 else "taken" if s.id in owners else "free")
        out.append({"id": s.id, "label": s.label, "row": s.row, "col": s.col, "state": state, "has_gpu": s.has_gpu})
    return {"slot_id": slot.id, "lab_id": slot.lab_id, "remaining": rem, "queue_reserved": reserved,
            "bookable": max(0, rem - reserved), "seats": out,
            "rows": (max((s.row for s in seats), default=-1) + 1), "cols": (max((s.col for s in seats), default=-1) + 1)}


def queue_reserved(db, slot_id) -> int:
    """Seats that waiting round requests ranking this slot could still claim (fairness queue protection)."""
    return db.scalar(select(func.count(func.distinct(BookingRequest.id))).select_from(BookingRequest)
                     .join(BookingPreference, BookingPreference.request_id == BookingRequest.id)
                     .join(AllocationRound, AllocationRound.id == BookingRequest.round_id)
                     .where(BookingRequest.status == "waiting", AllocationRound.status.in_(("open", "processing")),
                            BookingPreference.slot_id == slot_id)) or 0


def check_booking_limits(db, student_id, new_slots: list[LabSlot], now=None):
    """max active bookings, weekly hours (ISO week of each new slot), booking horizon."""
    now = now or utcnow()
    pol = get_policy(db)
    active = list(db.execute(select(LabSlot.start_time, LabSlot.end_time).join(Booking, Booking.slot_id == LabSlot.id)
                             .where(Booking.student_id == student_id, Booking.status == "confirmed",
                                    LabSlot.end_time > now)).all())
    if len(active) + len(new_slots) > pol["max_active_bookings_per_student"]:
        raise DomainError(f"booking limit reached: at most {pol['max_active_bookings_per_student']} active bookings", 409)
    horizon = now + timedelta(days=pol["booking_horizon_days"])
    for s in new_slots:
        if s.start_time > horizon:
            raise DomainError(f"bookings can be made at most {pol['booking_horizon_days']} days ahead", 409)
    hours = {}
    for st, en in active + [(s.start_time, s.end_time) for s in new_slots]:
        wk = st.isocalendar()[:2]
        hours[wk] = hours.get(wk, 0) + (en - st).total_seconds() / 3600
    for s in new_slots:
        if hours[s.start_time.isocalendar()[:2]] > pol["max_booking_hours_per_week"] + 1e-9:
            raise DomainError(f"weekly limit of {pol['max_booking_hours_per_week']} lab hours exceeded", 409)


def lock_slots(db, slot_ids) -> dict[int, LabSlot]:
    """Row-lock slots in ascending id order (deadlock-free when several transactions lock overlapping sets)."""
    rows = list(db.scalars(select(LabSlot).where(LabSlot.id.in_(sorted(set(slot_ids))))
                           .order_by(LabSlot.id).with_for_update()))
    return {s.id: s for s in rows}


def validate_student_slot(db, student_id, slot: LabSlot, now, exclude_booking_ids=()):
    from .scheduling import student_busy_index
    if slot.status != "open":
        raise DomainError("slot is closed", 409)
    if slot.start_time <= now:
        raise DomainError("slot has already started", 409)
    lab = db.get(Lab, slot.lab_id)
    if lab is not None and lab.active is False:
        raise DomainError("lab is not active", 409)
    if db.scalar(select(Booking.id).where(Booking.student_id == student_id, Booking.slot_id == slot.id,
                                          Booking.status == "confirmed")):
        raise DomainError("you already hold a booking in this slot", 409)
    if student_busy_index(db, student_id, exclude_booking_ids).overlaps(slot.start_time, slot.end_time):
        raise DomainError("time conflict with your timetable or another booking", 409)


def book_seat(db, student, slot_id: int, seat_id: int | None, now=None, source="direct",
              enforce_rules=True) -> Booking:
    """Instant booking of one seat (or any free seat when seat_id is None)."""
    from .scheduling import remaining_capacity
    now = now or utcnow()
    pol = get_policy(db)
    if enforce_rules and not pol["direct_booking_enabled"]:
        raise DomainError("direct booking is disabled by the administrator; submit a request to the allocation round", 409)
    slot = lock_slots(db, [slot_id]).get(slot_id)
    if not slot:
        raise DomainError("slot not found", 404)
    validate_student_slot(db, student.id, slot, now)
    if enforce_rules:
        check_booking_limits(db, student.id, [slot], now)
    rem = remaining_capacity(db, [slot.id])[slot.id]
    if rem <= 0:
        raise DomainError("slot is full", 409)
    if enforce_rules and pol["direct_booking_respect_queue"] and rem - queue_reserved(db, slot.id) <= 0:
        raise DomainError("the remaining seats are reserved for students waiting in the fairness queue; "
                          "submit a request to the allocation round instead", 409)
    has_layout = active_seat_count(db, slot.lab_id) > 0
    if seat_id is None and has_layout:
        fs = free_seats(db, slot)
        if not fs:
            raise DomainError("no free seat in this slot", 409)
        seat_id = fs[0].id
    if seat_id is not None:
        seat = db.get(Seat, seat_id)
        if not seat or seat.lab_id != slot.lab_id:
            raise DomainError("seat does not belong to this lab", 400)
        if seat.status != "active":
            raise DomainError("seat is not available", 409)
        if seat.id in taken_seat_ids(db, slot.id):
            raise DomainError("seat already booked for this slot", 409)
    b = Booking(student_id=student.id, slot_id=slot.id, seat_id=seat_id, source=source)
    db.add(b)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise DomainError("seat was just taken by someone else; pick another seat", 409)
    used = db.scalar(select(func.count()).select_from(Booking).where(Booking.slot_id == slot.id,
                                                                    Booking.status == "confirmed"))
    if used > slot.capacity:      # belt and braces (SQLite has no row locks)
        raise DomainError("slot is full", 409)
    label = db.get(Seat, seat_id).label if seat_id else "-"
    notify(db, student.id, "booking_confirmed", f"Seat {label} booked for {slot.start_time:%d %b %H:%M} UTC.",
           booking_id=b.id, slot_id=slot.id, seat_id=seat_id)
    audit(db, student.id, "booking.direct", "booking", b.id, slot=slot.id, seat=seat_id, source=source)
    return b
