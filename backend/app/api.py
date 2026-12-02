import asyncio, json
from datetime import datetime
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from . import cache, availability as av, exchange as fx, scheduling as sch, teams as tm
from .analytics import run_comparison
from .auth import current_user, hash_password, make_token, require_admin, verify_password
from .config import settings
from .common import DomainError, audit, get_policy, set_policy
from .db import SessionLocal, get_db
from .models import (AllocationExplanation, AllocationRound, AuditLog, Booking, BookingRequest, Exchange,
                     ExchangeHistory, ExchangeListing, Lab, Offer, Team, TeamBookingRequest, TeamMember, LabSlot, Notification, SimulationRun, Student,
                     StudentAvailability, StudentFairness, utcnow)

router = APIRouter(prefix="/api")


def commit(db):
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise


def slot_dict(db, s: LabSlot):
    rem = sch.remaining_capacity(db, [s.id])[s.id]
    return {"id": s.id, "lab_id": s.lab_id, "lab": s.lab.name, "start": s.start_time, "end": s.end_time,
            "capacity": s.capacity, "remaining": rem, "equipment": s.lab.equipment}


# ---------------------------------------------------------------- auth
class RegisterIn(BaseModel):
    email: str
    name: str
    password: str = Field(min_length=8)
    dept: str = ""


class LoginIn(BaseModel):
    email: str
    password: str


def limit(request: Request, bucket: str):
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
    if cache.rate_limited(f"{bucket}:{ip}", settings.rate_limit_per_min):
        raise HTTPException(429, "too many requests, slow down")


@router.post("/auth/register", status_code=201)
def register(body: RegisterIn, request: Request, db=Depends(get_db)):
    limit(request, "register")
    if db.scalar(select(Student.id).where(Student.email == body.email.lower())):
        raise HTTPException(409, "email already registered")
    s = Student(email=body.email.lower(), name=body.name, dept=body.dept,
                password_hash=hash_password(body.password), role="student")
    db.add(s)
    db.flush()
    sch.get_fairness(db, s.id)
    commit(db)
    return {"id": s.id, "token": make_token(s)}


@router.post("/auth/login")
def login(body: LoginIn, request: Request, db=Depends(get_db)):
    limit(request, "login")
    s = db.scalar(select(Student).where(Student.email == body.email.lower()))
    if not s or not verify_password(body.password, s.password_hash):
        raise HTTPException(401, "invalid credentials")
    return {"token": make_token(s), "role": s.role}


@router.post("/auth/logout")
def logout(user=Depends(current_user)):
    return {"ok": True}  # stateless JWT: client discards the token


@router.get("/auth/me")
def me(user=Depends(current_user)):
    return {"id": user.id, "email": user.email, "name": user.name, "role": user.role, "dept": user.dept,
            "auto_accept": user.auto_accept}


# ---------------------------------------------------------------- labs & slots
class LabIn(BaseModel):
    name: str
    location: str = ""
    equipment: str = ""
    seats: int = 1


class SlotIn(BaseModel):
    lab_id: int
    start: datetime
    end: datetime
    capacity: int = Field(ge=1)


@router.get("/labs")
def labs(db=Depends(get_db), user=Depends(current_user)):
    return list(db.scalars(select(Lab).order_by(Lab.id)))


@router.get("/slots")
def slots(lab_id: int | None = None, db=Depends(get_db), user=Depends(current_user)):
    q = select(LabSlot).where(LabSlot.status == "open", LabSlot.start_time > utcnow()).order_by(LabSlot.start_time)
    if lab_id:
        q = q.where(LabSlot.lab_id == lab_id)
    return [slot_dict(db, s) for s in db.scalars(q)]


@router.get("/slots/{slot_id}/alternatives")
def alternatives(slot_id: int, db=Depends(get_db), user=Depends(current_user)):
    return [slot_dict(db, s) for s in sch.recommend_alternatives(db, user, slot_id)]


@router.post("/admin/labs", status_code=201)
def create_lab(body: LabIn, db=Depends(get_db), admin=Depends(require_admin)):
    lab = Lab(**body.model_dump())
    db.add(lab)
    db.flush()
    audit(db, admin.id, "lab.create", "lab", lab.id)
    commit(db)
    return lab


@router.post("/admin/slots", status_code=201)
def create_slot(body: SlotIn, db=Depends(get_db), admin=Depends(require_admin)):
    if body.end <= body.start or not db.get(Lab, body.lab_id):
        raise HTTPException(400, "invalid slot")
    s = LabSlot(lab_id=body.lab_id, start_time=body.start, end_time=body.end, capacity=body.capacity)
    db.add(s)
    db.flush()
    audit(db, admin.id, "slot.create", "slot", s.id)
    commit(db)
    return {"id": s.id}


# ---------------------------------------------------------------- rounds & requests
class RoundIn(BaseModel):
    deadline: datetime


class RequestIn(BaseModel):
    preferences: list[int] = []          # slot ids, best first
    min_duration_minutes: int = 0
    required_equipment: str = ""
    accept_any: bool = False


@router.get("/rounds/current")
def get_current_round(db=Depends(get_db), user=Depends(current_user)):
    r = sch.current_round(db)
    return r and {"id": r.id, "number": r.number, "deadline": r.deadline, "status": r.status}


@router.post("/admin/rounds", status_code=201)
def admin_create_round(body: RoundIn, db=Depends(get_db), admin=Depends(require_admin)):
    r = sch.create_round(db, body.deadline, actor=admin.id)
    commit(db)
    return {"id": r.id, "number": r.number}


@router.post("/admin/rounds/{round_id}/run")
def admin_run_round(round_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    out = sch.run_round(db, round_id)
    if out is None:
        raise HTTPException(409, "round not runnable (already completed or claimed)")
    return out


@router.post("/requests", status_code=201)
def submit(body: RequestIn, idempotency_key: str | None = Header(None), db=Depends(get_db),
           user=Depends(current_user)):
    try:
        req, created = sch.submit_request(db, user, body.preferences, idempotency_key,
                                          body.min_duration_minutes, body.required_equipment, body.accept_any)
        commit(db)
    except DomainError as e:
        raise HTTPException(e.status, e.message)
    return {"id": req.id, "status": req.status, "round_id": req.round_id, "created": created}


@router.get("/requests/mine")
def my_requests(db=Depends(get_db), user=Depends(current_user)):
    rows = db.scalars(select(BookingRequest).where(BookingRequest.student_id == user.id)
                      .order_by(BookingRequest.id.desc()))
    return [{"id": r.id, "round_id": r.round_id, "status": r.status,
             "preferences": [p.slot_id for p in r.preferences]} for r in rows]


@router.post("/requests/{rid}/withdraw")
def withdraw(rid: int, db=Depends(get_db), user=Depends(current_user)):
    try:
        sch.withdraw_request(db, user, rid)
        commit(db)
    except DomainError as e:
        raise HTTPException(e.status, e.message)
    return {"ok": True}


@router.get("/requests/{rid}/explanation")
def explanation(rid: int, db=Depends(get_db), user=Depends(current_user)):
    req = db.get(BookingRequest, rid)
    if not req or (req.student_id != user.id and user.role != "admin"):
        raise HTTPException(404, "not found")  # never reveals other students' data
    ex = db.scalar(select(AllocationExplanation).where(AllocationExplanation.request_id == rid))
    return {"request_id": rid, "status": req.status, "code": ex and ex.code,
            "explanation": ex.text if ex else "No decision yet."}


@router.get("/fairness/me")
def my_fairness(db=Depends(get_db), user=Depends(current_user)):
    f = sch.get_fairness(db, user.id)
    commit(db)
    return {"missed_previous": f.missed_previous, "consecutive_failures": f.consecutive_failures,
            "total_failures": f.total_failures, "total_allocations": f.total_allocations}


@router.get("/waitlist/position")
def waitlist_position(db=Depends(get_db), user=Depends(current_user)):
    rnd = sch.current_round(db)
    mine = rnd and db.scalar(select(BookingRequest).where(BookingRequest.round_id == rnd.id,
                             BookingRequest.student_id == user.id, BookingRequest.status == "waiting"))
    if not mine:
        return {"position": None}
    from .scheduler_core import rank
    reqs = list(db.scalars(select(BookingRequest).where(BookingRequest.round_id == rnd.id,
                                                         BookingRequest.status == "waiting")))
    cands, _ = sch.build_candidates(db, reqs, {}, rnd.number, get_policy(db)["fairness_window_rounds"])
    order = [c.student_id for c in rank(cands, rnd.policy, rnd.seed, rnd.id)]
    return {"position": order.index(user.id) + 1, "of": len(order)}


# ---------------------------------------------------------------- bookings
@router.get("/bookings/mine")
def my_bookings(db=Depends(get_db), user=Depends(current_user)):
    rows = db.scalars(select(Booking).where(Booking.student_id == user.id).order_by(Booking.id.desc()))
    return [{"id": b.id, "status": b.status, "source": b.source, "version": b.version,
             "attendance_state": b.attendance_state, "team_request_id": b.team_request_id,
             "slot": slot_dict(db, b.slot)} for b in rows]


@router.post("/bookings/{bid}/cancel")
def cancel(bid: int, db=Depends(get_db), user=Depends(current_user)):
    try:
        ev = sch.cancel_booking(db, user, bid)
        commit(db)
    except DomainError as e:
        raise HTTPException(e.status, e.message)
    res = sch.handle_event(db, ev.id)   # worker would also pick it up if this process dies here
    return {"cancelled": True, "reallocation": res}


# ---------------------------------------------------------------- timetable
class UnavailIn(BaseModel):
    start: datetime
    end: datetime
    title: str = ""


class CsvIn(BaseModel):
    csv: str


@router.get("/timetable")
def timetable(db=Depends(get_db), user=Depends(current_user)):
    return list(db.scalars(select(StudentAvailability).where(StudentAvailability.student_id == user.id)
                           .order_by(StudentAvailability.start_time)))


@router.post("/timetable", status_code=201)
def add_tt(body: UnavailIn, db=Depends(get_db), user=Depends(current_user)):
    try:
        a = sch.add_unavailable(db, user, body.start, body.end, body.title)
    except DomainError as e:
        raise HTTPException(e.status, e.message)
    commit(db)
    return {"id": a.id}


@router.post("/timetable/csv", status_code=201)
def add_tt_csv(body: CsvIn, db=Depends(get_db), user=Depends(current_user)):
    try:
        n = sch.import_timetable_csv(db, user, body.csv)
    except DomainError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)
    commit(db)
    return {"imported": n}


@router.delete("/timetable/{aid}")
def del_tt(aid: int, db=Depends(get_db), user=Depends(current_user)):
    a = db.get(StudentAvailability, aid)
    if not a or a.student_id != user.id:
        raise HTTPException(404, "not found")
    db.delete(a)
    commit(db)
    return {"ok": True}


# ---------------------------------------------------------------- FlexiSlot
class ListingIn(BaseModel):
    booking_id: int
    wanted_slot_ids: list[int] = []


class DirectIn(BaseModel):
    my_booking_id: int
    target_booking_id: int


class CycleIn(BaseModel):
    booking_ids: list[int]


def ex_dict(e: Exchange):
    return {"id": e.id, "kind": e.kind, "booking_ids": e.booking_ids, "status": e.status,
            "consents": e.consents, "failure_reason": e.failure_reason}


def _fx(db, fn, *a):
    try:
        out = fn(db, *a)
        commit(db)
        return out
    except DomainError as e:
        db.rollback()
        raise HTTPException(e.status, e.message)


@router.post("/exchange/listings", status_code=201)
def list_for_exchange(body: ListingIn, db=Depends(get_db), user=Depends(current_user)):
    l = _fx(db, fx.create_listing, user, body.booking_id, body.wanted_slot_ids)
    return {"id": l.id}


@router.get("/exchange/listings")
def browse(db=Depends(get_db), user=Depends(current_user)):
    out = []
    for l in fx.active_listings(db):
        if l.student_id != user.id:  # no student identity exposed
            out.append({"listing_id": l.id, "booking_id": l.booking_id,
                        "slot": slot_dict(db, db.get(Booking, l.booking_id).slot),
                        "wanted_slot_ids": l.wanted_slot_ids})
    return out


@router.post("/exchange/request", status_code=201)
def request_exchange(body: DirectIn, db=Depends(get_db), user=Depends(current_user)):
    return ex_dict(_fx(db, fx.request_direct, user, body.my_booking_id, body.target_booking_id))


@router.get("/exchange/cycles")
def cycles(db=Depends(get_db), user=Depends(current_user)):
    return {"cycles": fx.discover_cycles(db, user)}


@router.post("/exchange/cycles/propose", status_code=201)
def propose(body: CycleIn, db=Depends(get_db), user=Depends(current_user)):
    return ex_dict(_fx(db, fx.propose_cycle, user, body.booking_ids))


@router.post("/exchange/{eid}/consent")
def consent(eid: int, db=Depends(get_db), user=Depends(current_user)):
    return ex_dict(_fx(db, fx.consent, user, eid))


@router.post("/exchange/{eid}/reject")
def reject(eid: int, db=Depends(get_db), user=Depends(current_user)):
    return ex_dict(_fx(db, fx.reject, user, eid))


@router.get("/exchange/pending")
def ex_pending(db=Depends(get_db), user=Depends(current_user)):
    """Pending proposals that involve one of MY bookings (so the UI can offer consent / reject)."""
    mine = set(db.scalars(select(Booking.id).where(Booking.student_id == user.id)))
    out = []
    for e in db.scalars(select(Exchange).where(Exchange.status == "pending").order_by(Exchange.id.desc())):
        if mine & set(e.booking_ids):
            out.append(ex_dict(e) | {"i_consented": user.id in e.consents,
                                     "slots": [slot_dict(db, db.get(Booking, b).slot) for b in e.booking_ids]})
    return out


@router.get("/exchange/history")
def ex_history(db=Depends(get_db), user=Depends(current_user)):
    rows = db.scalars(select(ExchangeHistory).where(ExchangeHistory.student_id == user.id)
                      .order_by(ExchangeHistory.id.desc()))
    return [{"exchange_id": r.exchange_id, "booking_id": r.booking_id, "old_slot_id": r.old_slot_id,
             "new_slot_id": r.new_slot_id, "at": r.created_at} for r in rows]


# ---------------------------------------------------------------- admin
class PolicyIn(BaseModel):
    ranking_policy: str | None = None
    first_time_quota: float | None = None
    fairness_window_rounds: int | None = None
    round_interval_minutes: int | None = None
    lottery_seed: int | None = None
    exchange_deadline_hours: int | None = None
    exchange_max_per_student: int | None = None
    exchange_max_cycle_len: int | None = None
    team_max_size: int | None = None
    allow_partial_team_allocation: bool | None = None
    aging_threshold_rounds: int | None = None
    offer_window_minutes: int | None = None
    confirmation_enabled: bool | None = None
    confirmation_lead_hours: int | None = None
    confirmation_window_hours: int | None = None
    grace_minutes: int | None = None
    release_unconfirmed: bool | None = None


class SimIn(BaseModel):
    n_students: int = Field(60, ge=2, le=500)
    n_rounds: int = Field(8, ge=1, le=50)
    slots_per_round: int = Field(10, ge=1, le=60)
    cap_per_slot: int = Field(2, ge=1, le=20)
    participation: float = Field(0.6, ge=0.05, le=1)
    prefs_k: int = Field(3, ge=1, le=10)
    seed: int = 1
    quota: float = Field(0.2, ge=0, le=1)
    ranking: str = "lexicographic"
    aging: int = Field(0, ge=0, le=50)


@router.get("/admin/policy")
def read_policy(db=Depends(get_db), admin=Depends(require_admin)):
    return get_policy(db)


@router.put("/admin/policy")
def write_policy(body: PolicyIn, db=Depends(get_db), admin=Depends(require_admin)):
    try:
        pol = set_policy(db, body.model_dump(exclude_none=True))
    except DomainError as e:
        raise HTTPException(e.status, e.message)
    audit(db, admin.id, "policy.update", "config", None, **body.model_dump(exclude_none=True))
    commit(db)
    return pol


@router.post("/admin/simulations", status_code=201)
def simulate(body: SimIn, db=Depends(get_db), admin=Depends(require_admin)):
    res = run_comparison(**body.model_dump())
    run = SimulationRun(params=res["params"], results=res["results"], created_by=admin.id)
    db.add(run)
    commit(db)
    return {"id": run.id, **res}


@router.get("/admin/simulations")
def sims(db=Depends(get_db), admin=Depends(require_admin)):
    return [{"id": r.id, "params": r.params, "results": r.results, "at": r.created_at}
            for r in db.scalars(select(SimulationRun).order_by(SimulationRun.id.desc()).limit(20))]


@router.get("/admin/audit")
def audit_log(limit: int = 100, db=Depends(get_db), admin=Depends(require_admin)):
    return list(db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 500))))


@router.get("/admin/requests")
def admin_requests(status: str | None = None, db=Depends(get_db), admin=Depends(require_admin)):
    q = select(BookingRequest).order_by(BookingRequest.id.desc()).limit(500)
    if status:
        q = q.where(BookingRequest.status == status)
    return [{"id": r.id, "student_id": r.student_id, "round_id": r.round_id, "status": r.status}
            for r in db.scalars(q)]


# ---------------------------------------------------------------- notifications + SSE
@router.get("/notifications")
def notifications(after_id: int = 0, db=Depends(get_db), user=Depends(current_user)):
    return list(db.scalars(select(Notification).where(Notification.student_id == user.id,
                                                      Notification.id > after_id).order_by(Notification.id)))


def fetch_events(db, student_id, after_id, limit=100):
    return list(db.scalars(select(Notification).where(Notification.student_id == student_id,
                           Notification.id > after_id).order_by(Notification.id).limit(limit)))


@router.get("/events/stream")
async def stream(request: Request, last_event_id: str | None = Header(None), user=Depends(current_user)):
    """SSE backed by PostgreSQL (notifications.id = event id), so ANY replica can serve ANY client and
    Last-Event-ID resume works after reconnecting to a different instance."""
    cursor = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0
    uid = user.id

    def poll(after):
        with SessionLocal() as s:
            return [(n.id, n.type, json.dumps({"message": n.message, **n.payload}, default=str))
                    for n in fetch_events(s, uid, after)]

    async def gen():
        nonlocal cursor
        waker = await asyncio.to_thread(cache.Waker, uid)
        idle = 0
        yield "retry: 3000\n\n"
        try:
            while not await request.is_disconnected():
                rows = await asyncio.to_thread(poll, cursor)   # PostgreSQL is always the source of truth
                for nid, typ, data in rows:
                    cursor = nid
                    yield f"id: {nid}\nevent: {typ}\ndata: {data}\n\n"
                idle = 0 if rows else idle + 1
                if idle and idle % 5 == 0:
                    yield ": heartbeat\n\n"
                # with Redis: wakes immediately on publish; without: plain 2 s poll
                await asyncio.to_thread(waker.wait, 2.0)
        finally:
            waker.close()

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- TeamSync
class TeamIn(BaseModel):
    name: str


class InviteIn(BaseModel):
    email: str


class RemoveIn(BaseModel):
    student_id: int


class TeamReqIn(BaseModel):
    start_slot_ids: list[int]
    consecutive_slots: int = 1
    required_equipment: str = ""


def _drain(db, event_ids):
    return [sch.handle_event(db, e) for e in event_ids]


@router.post("/teams", status_code=201)
def create_team(body: TeamIn, db=Depends(get_db), user=Depends(current_user)):
    t = tm.create_team(db, user, body.name)
    commit(db)
    return {"id": t.id}


@router.get("/teams/mine")
def my_teams(db=Depends(get_db), user=Depends(current_user)):
    rows = db.execute(select(Team, TeamMember.status).join(TeamMember, TeamMember.team_id == Team.id)
                      .where(TeamMember.student_id == user.id, TeamMember.status.in_(("member", "invited")))).all()
    return [{"id": t.id, "name": t.name, "leader_id": t.leader_id, "my_status": st,
             "members": tm.active_members(db, t.id)} for t, st in rows]


@router.post("/teams/{tid}/invite")
def team_invite(tid: int, body: InviteIn, db=Depends(get_db), user=Depends(current_user)):
    _fx(db, tm.invite, user, tid, body.email)
    return {"ok": True}


@router.post("/teams/{tid}/accept")
def team_accept(tid: int, db=Depends(get_db), user=Depends(current_user)):
    _fx(db, tm.respond_invite, user, tid, True)
    return {"ok": True}


@router.post("/teams/{tid}/decline")
def team_decline(tid: int, db=Depends(get_db), user=Depends(current_user)):
    _fx(db, tm.respond_invite, user, tid, False)
    return {"ok": True}


@router.post("/teams/{tid}/remove")
def team_remove(tid: int, body: RemoveIn, db=Depends(get_db), user=Depends(current_user)):
    ids = _fx(db, tm.remove_member, user, tid, body.student_id)
    return {"released_events": _drain(db, ids)}


@router.post("/teams/{tid}/requests", status_code=201)
def team_request(tid: int, body: TeamReqIn, idempotency_key: str | None = Header(None), db=Depends(get_db),
                 user=Depends(current_user)):
    tr, created = _fx(db, tm.submit_team_request, user, tid, body.start_slot_ids, body.consecutive_slots,
                      body.required_equipment, idempotency_key)
    return {"id": tr.id, "status": tr.status, "created": created}


@router.post("/teams/requests/{trid}/withdraw")
def team_withdraw(trid: int, db=Depends(get_db), user=Depends(current_user)):
    _fx(db, tm.withdraw_team_request, user, trid)
    return {"ok": True}


@router.post("/teams/requests/{trid}/cancel")
def team_cancel(trid: int, db=Depends(get_db), user=Depends(current_user)):
    ids = _fx(db, tm.cancel_team_booking, user, trid)
    return {"released_events": _drain(db, ids)}


@router.get("/teams/requests/mine")
def my_team_requests(db=Depends(get_db), user=Depends(current_user)):
    rows = db.scalars(select(TeamBookingRequest).join(TeamMember, TeamMember.team_id == TeamBookingRequest.team_id)
                      .where(TeamMember.student_id == user.id, TeamMember.status == "member")
                      .order_by(TeamBookingRequest.id.desc()))
    return [{"id": r.id, "team_id": r.team_id, "status": r.status, "round_id": r.round_id,
             "consecutive_slots": r.consecutive_slots, "start_slot_ids": r.start_slot_ids} for r in rows]


# ---------------------------------------------------------------- Smart availability
class AutoIn(BaseModel):
    enabled: bool


@router.put("/me/auto-accept")
def auto_accept(body: AutoIn, db=Depends(get_db), user=Depends(current_user)):
    av.set_auto_accept(db, user, body.enabled)
    commit(db)
    return {"auto_accept": user.auto_accept}


@router.get("/offers")
def offers(db=Depends(get_db), user=Depends(current_user)):
    return [{"id": o.id, "slot": slot_dict(db, db.get(LabSlot, o.slot_id)), "status": o.status,
             "expires_at": o.expires_at} for o in av.my_offers(db, user)]


@router.post("/offers/{oid}/accept")
def offer_accept(oid: int, db=Depends(get_db), user=Depends(current_user)):
    _fx(db, av.accept_offer, user, oid)
    return {"accepted": True}


@router.post("/offers/{oid}/decline")
def offer_decline(oid: int, db=Depends(get_db), user=Depends(current_user)):
    ev = _fx(db, av.decline_offer, user, oid)
    return {"declined": True, "next": sch.handle_event(db, ev)}


@router.post("/bookings/{bid}/confirm")
def confirm_attendance(bid: int, db=Depends(get_db), user=Depends(current_user)):
    _fx(db, av.confirm_attendance, user, bid)
    return {"confirmed": True}


# ---------------------------------------------------------------- admin monitoring & management
@router.get("/admin/stats")
def stats(db=Depends(get_db), admin=Depends(require_admin)):
    def n(model, *where):
        return db.scalar(select(func.count()).select_from(model).where(*where))
    rnd = sch.current_round(db)
    from .models import Event
    return {"students": n(Student, Student.role == "student"), "labs": n(Lab), "open_slots": n(LabSlot, LabSlot.status == "open"),
            "waiting_requests": n(BookingRequest, BookingRequest.status == "waiting"),
            "confirmed_bookings": n(Booking, Booking.status == "confirmed"),
            "cancelled_bookings": n(Booking, Booking.status == "cancelled"),
            "waiting_team_requests": n(TeamBookingRequest, TeamBookingRequest.status == "waiting"),
            "pending_offers": n(Offer, Offer.status == "pending"),
            "pending_events": n(Event, Event.status != "done"),
            "pending_notifications": n(Notification, Notification.delivery_status == "pending"),
            "pending_exchanges": n(Exchange, Exchange.status == "pending"),
            "current_round": rnd and {"id": rnd.id, "number": rnd.number, "deadline": rnd.deadline},
            "redis": cache.status(), "database": "up"}


@router.get("/admin/rounds")
def rounds(db=Depends(get_db), admin=Depends(require_admin)):
    return [{"id": r.id, "number": r.number, "status": r.status, "deadline": r.deadline, "policy": r.policy,
             "first_time_quota": r.first_time_quota, "completed_at": r.completed_at}
            for r in db.scalars(select(AllocationRound).order_by(AllocationRound.number.desc()).limit(30))]


@router.get("/admin/bookings")
def admin_bookings(status: str | None = None, db=Depends(get_db), admin=Depends(require_admin)):
    q = select(Booking).order_by(Booking.id.desc()).limit(300)
    if status:
        q = q.where(Booking.status == status)
    return [{"id": b.id, "student_id": b.student_id, "slot_id": b.slot_id, "lab": b.slot.lab.name,
             "start": b.slot.start_time, "status": b.status, "source": b.source,
             "attendance_state": b.attendance_state, "team_request_id": b.team_request_id} for b in db.scalars(q)]


@router.get("/admin/team-requests")
def admin_team_requests(db=Depends(get_db), admin=Depends(require_admin)):
    return [{"id": r.id, "team_id": r.team_id, "round_id": r.round_id, "status": r.status,
             "consecutive_slots": r.consecutive_slots, "start_slot_ids": r.start_slot_ids,
             "members": tm.active_members(db, r.team_id)}
            for r in db.scalars(select(TeamBookingRequest).order_by(TeamBookingRequest.id.desc()).limit(200))]


@router.get("/admin/exchanges")
def admin_exchanges(db=Depends(get_db), admin=Depends(require_admin)):
    return [ex_dict(e) | {"kind": e.kind, "created_at": e.created_at}
            for e in db.scalars(select(Exchange).order_by(Exchange.id.desc()).limit(200))]


@router.post("/admin/slots/{slot_id}/close")
def close_slot(slot_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    s = db.get(LabSlot, slot_id)
    if not s:
        raise HTTPException(404, "slot not found")
    if db.scalar(select(func.count()).select_from(Booking).where(Booking.slot_id == slot_id,
                                                                   Booking.status == "confirmed")):
        raise HTTPException(409, "slot has confirmed bookings; cancel them first")
    s.status = "closed"
    audit(db, admin.id, "slot.close", "slot", slot_id)
    commit(db)
    return {"closed": True}


@router.get("/admin/slots")
def admin_slots(db=Depends(get_db), admin=Depends(require_admin)):
    return [slot_dict(db, s) | {"status": s.status}
            for s in db.scalars(select(LabSlot).order_by(LabSlot.start_time).limit(300))]
