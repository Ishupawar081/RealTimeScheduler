"""Smart Availability: waitlist offers (accept / decline / expiry cascade), auto-accept preference,
and pre-session attendance confirmation with at-risk grace and policy-gated release."""
from datetime import timedelta
from sqlalchemy import select, update
from .common import DomainError, audit, get_policy, notify
from .models import BookingRequest, Booking, Event, LabSlot, Offer, Student, utcnow
from .scheduling import grant_seat


def set_auto_accept(db, student: Student, enabled: bool):
    student.auto_accept = bool(enabled)
    audit(db, student.id, "auto_accept", "student", student.id, enabled=bool(enabled))


def _next_event(db, offer: Offer) -> int:
    ev = Event(key=f"offer_next:{offer.id}", type="slot_released",
               payload={"slot_id": offer.slot_id, "chain": offer.chain})
    db.add(ev)
    db.flush()
    return ev.id


def accept_offer(db, student, offer_id, now=None):
    now = now or utcnow()
    res = db.execute(update(Offer).where(Offer.id == offer_id, Offer.student_id == student.id,
                     Offer.status == "pending", Offer.expires_at > now).values(status="accepted"))
    if res.rowcount == 0:
        raise DomainError("offer not found, already answered, or expired", 409)
    off = db.get(Offer, offer_id)
    req = db.get(BookingRequest, off.request_id)
    if req.status != "waiting":
        raise DomainError("your request is no longer waiting", 409)
    grant_seat(db, req, off.slot_id, "offer", f"offer:{off.id}", "waitlist_offer_accepted",
               "You accepted a waitlist offer made to you as the highest-priority eligible waiting student.")
    audit(db, student.id, "offer.accept", "offer", off.id)
    return off


def decline_offer(db, student, offer_id) -> int:
    res = db.execute(update(Offer).where(Offer.id == offer_id, Offer.student_id == student.id,
                     Offer.status == "pending").values(status="declined"))
    if res.rowcount == 0:
        raise DomainError("no pending offer", 404)
    audit(db, student.id, "offer.decline", "offer", offer_id)
    return _next_event(db, db.get(Offer, offer_id))   # proceed to the next eligible request


def expire_offers(db, now=None) -> list[int]:
    now = now or utcnow()
    ev_ids = []
    for oid in list(db.scalars(select(Offer.id).where(Offer.status == "pending", Offer.expires_at <= now))):
        res = db.execute(update(Offer).where(Offer.id == oid, Offer.status == "pending").values(status="expired"))
        if res.rowcount:
            off = db.get(Offer, oid)
            notify(db, off.student_id, "offer_expired", "Your waitlist offer expired.", offer_id=oid)
            ev_ids.append(_next_event(db, off))
    return ev_ids


def my_offers(db, student):
    return list(db.scalars(select(Offer).where(Offer.student_id == student.id).order_by(Offer.id.desc())))


# ---------------------------------------------------------------- attendance confirmation
def confirm_attendance(db, student, booking_id):
    res = db.execute(update(Booking).where(
        Booking.id == booking_id, Booking.student_id == student.id, Booking.status == "confirmed",
        Booking.attendance_state.in_(("requested", "at_risk"))).values(attendance_state="confirmed"))
    if res.rowcount == 0:
        raise DomainError("no confirmation pending for this booking", 409)
    audit(db, student.id, "attendance.confirm", "booking", booking_id)


def process_confirmations(db, now=None) -> dict:
    """State machine driven purely by time, never by notification delivery:
    none -> requested (lead time) -> at_risk (window elapsed) -> released (grace elapsed AND policy allows)."""
    now = now or utcnow()
    pol = get_policy(db)
    out = {"requested": 0, "at_risk": 0, "released": 0, "events": []}
    if not pol["confirmation_enabled"]:
        return out
    lead = timedelta(hours=pol["confirmation_lead_hours"])
    rows = db.execute(select(Booking, LabSlot.start_time).join(LabSlot, LabSlot.id == Booking.slot_id).where(
        Booking.status == "confirmed", Booking.attendance_state != "confirmed",
        LabSlot.start_time > now)).all()
    for b, start in rows:
        if b.attendance_state == "none" and start - lead <= now:
            b.attendance_state, b.confirm_by = "requested", now + timedelta(hours=pol["confirmation_window_hours"])
            notify(db, b.student_id, "attendance_reminder", "Please confirm your attendance for your lab slot.",
                   booking_id=b.id, confirm_by=b.confirm_by.isoformat())
            out["requested"] += 1
        elif b.attendance_state == "requested" and b.confirm_by <= now:
            b.attendance_state, b.at_risk_since = "at_risk", now
            notify(db, b.student_id, "booking_at_risk", "Your booking is at risk of release: please confirm.",
                   booking_id=b.id)
            out["at_risk"] += 1
        elif (b.attendance_state == "at_risk" and pol["release_unconfirmed"]
              and b.at_risk_since + timedelta(minutes=pol["grace_minutes"]) <= now):
            res = db.execute(update(Booking).where(Booking.id == b.id, Booking.status == "confirmed",
                             Booking.attendance_state == "at_risk").values(
                status="cancelled", cancelled_at=now, version=Booking.version + 1))
            if res.rowcount:
                ev = Event(key=f"slot_released:{b.id}", type="slot_released",
                           payload={"slot_id": b.slot_id, "booking_id": b.id})
                db.add(ev)
                db.flush()
                notify(db, b.student_id, "booking_released", "Your booking was released (no attendance confirmation).",
                       booking_id=b.id)
                audit(db, None, "booking.auto_release", "booking", b.id)
                out["released"] += 1
                out["events"].append(ev.id)
    return out
