"""HTTP integration: every new endpoint through FastAPI + the real database, with several students and an admin."""
from datetime import timedelta
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api import router
from app.api_ext import router as ext
from app.auth import hash_password
from app.common import DomainError
from app.db import get_db
from app.models import GpuDevice, Student, utcnow


@pytest.fixture()
def c(db):
    app = FastAPI()
    app.include_router(router)
    app.include_router(ext)

    @app.exception_handler(DomainError)
    async def _de(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": exc.message}, status_code=exc.status)
    app.dependency_overrides[get_db] = lambda: db
    db.add(Student(email="admin@x.edu", name="Admin", role="admin", password_hash=hash_password("adminpass1")))
    db.commit()
    return TestClient(app)


def H(t, **kw):
    return {"Authorization": f"Bearer {t}", **kw}


def login(c, email="admin@x.edu", pw="adminpass1"):
    return c.post("/api/auth/login", json={"email": email, "password": pw}).json()["token"]


def reg(c, i):
    return c.post("/api/auth/register", json={"email": f"u{i}@x.edu", "name": f"U{i}", "password": "password123"}).json()["token"]


def iso(d):
    return d.replace(microsecond=0).isoformat()


@pytest.fixture()
def world(c):
    adm = login(c)
    lab = c.post("/api/admin/labs", json={"name": "Robotics"}, headers=H(adm)).json()
    assert c.post(f"/api/admin/labs/{lab['id']}/seats/grid", json={"rows": 2, "cols": 4, "aisle_after": [2]},
                  headers=H(adm)).json()["created"] == 8
    base = (utcnow() + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)
    slots = [c.post("/api/admin/slots", json={"lab_id": lab["id"], "start": iso(base + timedelta(hours=h)),
                                              "end": iso(base + timedelta(hours=h + 1)), "capacity": 8},
                    headers=H(adm)).json()["id"] for h in range(3)]
    toks = [reg(c, i) for i in range(4)]
    return adm, lab, slots, toks


def test_seat_map_and_booking_flow(c, world):
    adm, lab, slots, toks = world
    m = c.get(f"/api/slots/{slots[0]}/seats", headers=H(toks[0])).json()
    assert len(m["seats"]) == 8 and m["bookable"] == 8 and m["cols"] == 5          # aisle gap visible
    seat = m["seats"][0]["id"]
    r = c.post("/api/bookings/seat", json={"slot_id": slots[0], "seat_id": seat}, headers=H(toks[0]))
    assert r.status_code == 201 and r.json()["seat"] == "A1"
    assert c.post("/api/bookings/seat", json={"slot_id": slots[0], "seat_id": seat}, headers=H(toks[1])).status_code == 409
    mine = c.get("/api/bookings/mine", headers=H(toks[0])).json()
    assert mine[0]["seat"] == "A1"
    states = {s["label"]: s["state"] for s in c.get(f"/api/slots/{slots[0]}/seats", headers=H(toks[1])).json()["seats"]}
    assert states["A1"] == "taken"
    assert c.post("/api/admin/slots", json={"lab_id": lab["id"], "start": iso(utcnow() + timedelta(days=5)),
                                            "end": iso(utcnow() + timedelta(days=5, hours=1)), "capacity": 9},
                  headers=H(adm)).status_code == 400                                  # more than the seats


def test_teamsync_endpoints(c, world):
    adm, lab, slots, toks = world
    tid = c.post("/api/teams", json={"name": "Alpha"}, headers=H(toks[0])).json()["id"]
    for i in (1, 2):
        c.post(f"/api/teams/{tid}/invite", json={"email": f"u{i}@x.edu"}, headers=H(toks[0]))
        assert c.post(f"/api/teams/{tid}/accept", headers=H(toks[i])).status_code == 200
    assert len(c.get(f"/api/teams/{tid}/members", headers=H(toks[1])).json()) == 3
    r = c.post(f"/api/teams/{tid}/book/consecutive", json={"start_slot_id": slots[0], "count": 2}, headers=H(toks[0]))
    assert r.status_code == 201 and r.json()["kind"] == "consecutive" and len(r.json()["slots"]) == 2
    assert c.post(f"/api/teams/{tid}/book/consecutive", json={"slot_ids": [slots[2]]}, headers=H(toks[1])).status_code == 403
    pv = c.get(f"/api/teams/{tid}/nearby/preview?slot_id={slots[2]}", headers=H(toks[0])).json()
    assert len(pv["seat_ids"]) == 3 and pv["mode"] == "adjacent"
    n = c.post(f"/api/teams/{tid}/book/nearby", json={"slot_id": slots[2]}, headers=H(toks[0]))
    assert n.status_code == 201 and sorted(m["seat"] for m in n.json()["members"]) == sorted(pv["labels"])
    mine = c.get("/api/teams/bookings/mine", headers=H(toks[2])).json()
    assert {x["kind"] for x in mine} == {"consecutive", "nearby"}
    cancel = c.post(f"/api/teams/bookings/{n.json()['id']}/cancel", headers=H(toks[0]))
    assert cancel.status_code == 200 and len(cancel.json()["released_events"]) == 3


def test_flexislot_http_flow(c, world):
    adm, lab, slots, toks = world
    b = [c.post("/api/bookings/seat", json={"slot_id": slots[i]}, headers=H(toks[i])).json()["id"] for i in range(3)]
    for i in range(3):
        assert c.post("/api/exchange/listings", json={"booking_id": b[i], "wanted_slot_ids": [slots[(i + 1) % 3]]},
                      headers=H(toks[i])).status_code == 201
    assert len(c.get("/api/exchange/listings/mine", headers=H(toks[0])).json()[0]["wanted"]) == 1
    cyc = c.get("/api/exchange/cycles", headers=H(toks[0])).json()["cycles"]
    assert cyc == [b]
    ex = c.post("/api/exchange/cycles/propose", json={"booking_ids": cyc[0]}, headers=H(toks[0])).json()
    pend = c.get("/api/exchange/pending", headers=H(toks[1])).json()[0]
    assert pend["you_give"]["id"] == slots[1] and pend["you_get"]["id"] == slots[2] and pend["participants"] == 3
    c.post(f"/api/exchange/{ex['id']}/consent", headers=H(toks[1]))
    done = c.post(f"/api/exchange/{ex['id']}/consent", headers=H(toks[2])).json()
    assert done["status"] == "executed"
    assert c.get("/api/bookings/mine", headers=H(toks[0])).json()[0]["slot"]["id"] == slots[1]
    hist = c.get("/api/exchange/history", headers=H(toks[0])).json()
    assert hist[0]["old_slot"]["id"] == slots[0] and hist[0]["new_slot"]["id"] == slots[1]
    assert c.get("/api/exchange/mine", headers=H(toks[0])).json()[0]["status"] == "executed"
    # proposer cancel + unlist
    c.post("/api/exchange/listings", json={"booking_id": b[0]}, headers=H(toks[0]))
    e2 = c.post("/api/exchange/request", json={"my_booking_id": b[1], "target_booking_id": b[0]}, headers=H(toks[1])).json()
    assert c.post(f"/api/exchange/{e2['id']}/cancel", headers=H(toks[0])).status_code == 403
    assert c.post(f"/api/exchange/{e2['id']}/cancel", headers=H(toks[1])).json()["status"] == "cancelled"
    assert c.delete(f"/api/exchange/listings/{b[0]}", headers=H(toks[0])).status_code == 200


def test_scheduler_admin_endpoints(c, world):
    adm, lab, slots, toks = world
    assert c.get("/api/admin/scheduler", headers=H(toks[0])).status_code == 403
    s = c.get("/api/admin/scheduler", headers=H(adm)).json()
    assert s["enabled"] and s["interval_minutes"] == 5 and s["mode"] == "automatic"
    assert c.put("/api/admin/scheduler", json={"paused": True}, headers=H(adm)).json()["mode"] == "paused"
    assert c.put("/api/admin/scheduler", json={"paused": False, "interval_minutes": 10}, headers=H(adm)).json()["interval_minutes"] == 10
    assert c.put("/api/admin/scheduler", json={"interval_minutes": 0}, headers=H(adm)).status_code == 422
    c.post("/api/admin/rounds", json={"deadline": iso(utcnow() + timedelta(hours=1))}, headers=H(adm))
    for t in toks[:3]:
        c.post("/api/requests", json={"preferences": [slots[0]]}, headers=H(t))
    run = c.post("/api/admin/scheduler/run", headers=H(adm)).json()
    assert run["status"] == "success" and run["allocated"] == 3 and run["trigger"] == "manual"
    runs = c.get("/api/admin/scheduler/runs", headers=H(adm)).json()
    assert runs[0]["id"] == run["id"] and runs[0]["duration_ms"] >= 0
    seats = [b["seat"] for t in toks[:3] for b in c.get("/api/bookings/mine", headers=H(t)).json()]
    assert len(set(seats)) == 3 and None not in seats
    note = c.get("/api/notifications", headers=H(toks[0])).json()
    assert any(n["type"] == "allocation_result" for n in note)
    assert c.get("/api/notifications/unread", headers=H(toks[0])).json()["unread"] >= 1
    c.post("/api/notifications/read-all", headers=H(toks[0]))
    assert c.get("/api/notifications/unread", headers=H(toks[0])).json()["unread"] == 0


def test_admin_management_endpoints(c, world, db):
    adm, lab, slots, toks = world
    lid = lab["id"]
    assert c.post(f"/api/admin/labs/{lid}/equipment", json={"name": "GPU", "quantity": 4}, headers=H(adm)).status_code == 201
    assert c.get(f"/api/labs/{lid}", headers=H(toks[0])).json()["equipment"] == "gpu"
    eq = c.get(f"/api/admin/labs/{lid}/equipment", headers=H(adm)).json()[0]
    c.put(f"/api/admin/equipment/{eq['id']}", json={"name": "gpu", "quantity": 4, "status": "maintenance"}, headers=H(adm))
    assert c.get(f"/api/labs/{lid}", headers=H(toks[0])).json()["equipment"] == ""
    made = c.post("/api/admin/slots/bulk", json={"lab_id": lid, "date_from": str((utcnow() + timedelta(days=7)).date()),
                                                 "date_to": str((utcnow() + timedelta(days=13)).date()),
                                                 "day_start": "09:00", "day_end": "12:00", "duration_minutes": 60,
                                                 "weekdays": [0, 1, 2, 3, 4, 5, 6]}, headers=H(adm)).json()
    assert made["created"] == 21
    again = c.post("/api/admin/slots/bulk", json={"lab_id": lid, "date_from": str((utcnow() + timedelta(days=7)).date()),
                                                  "date_to": str((utcnow() + timedelta(days=13)).date()),
                                                  "day_start": "09:00", "day_end": "12:00", "weekdays": [0, 1, 2, 3, 4, 5, 6]},
                   headers=H(adm)).json()
    assert again["created"] == 0                                                          # idempotent
    assert c.patch(f"/api/admin/slots/{slots[0]}", json={"capacity": 4}, headers=H(adm)).json()["capacity"] == 4
    seat = c.get(f"/api/admin/labs/{lid}/seats", headers=H(adm)).json()[0]
    assert c.patch(f"/api/admin/seats/{seat['id']}", json={"status": "disabled"}, headers=H(adm)).json()["status"] == "disabled"
    studs = c.get("/api/admin/students", headers=H(adm)).json()
    sid = next(s["id"] for s in studs if s["email"] == "u3@x.edu")
    c.patch(f"/api/admin/students/{sid}", json={"active": False}, headers=H(adm))
    assert c.post("/api/auth/login", json={"email": "u3@x.edu", "password": "password123"}).status_code == 403
    assert c.get("/api/auth/me", headers=H(toks[3])).status_code == 403                 # old token revoked too
    bid = c.post("/api/bookings/seat", json={"slot_id": slots[1]}, headers=H(toks[0])).json()["id"]
    assert c.post(f"/api/admin/bookings/{bid}/cancel", headers=H(adm)).json()["cancelled"] is True
    for path in ("waitlist", "teams", "team-bookings", "exceptions", "alerts", "analytics", "gpu/devices", "gpu/jobs",
                 "attendance", "scheduler/runs"):
        assert c.get(f"/api/admin/{path}", headers=H(adm)).status_code == 200, path
    stats = c.get("/api/admin/stats", headers=H(adm)).json()
    assert "open_alerts" in stats and "gpu_running" in stats
    assert c.patch(f"/api/admin/labs/{lid}", json={"active": False}, headers=H(adm)).json()["active"] is False
    assert c.get("/api/slots", headers=H(toks[0])).json() == []                         # inactive lab hidden


def test_exceptions_and_attendance_http(c, world):
    adm, lab, slots, toks = world
    x = c.post("/api/exceptions", json={"slot_id": slots[0], "reason": "Need extra hours for the robot demo"},
               headers=H(toks[0])).json()
    assert c.get("/api/admin/exceptions?status=pending", headers=H(adm)).json()[0]["id"] == x["id"]
    d = c.post(f"/api/admin/exceptions/{x['id']}/decide", json={"approve": True}, headers=H(adm)).json()
    assert d["status"] == "approved" and d["booking_id"]
    assert c.post(f"/api/bookings/{d['booking_id']}/checkin", headers=H(toks[0])).status_code == 409   # too early
    assert c.post(f"/api/admin/bookings/{d['booking_id']}/presence", json={"presence": "no_show"},
                  headers=H(adm)).json()["presence"] == "no_show"


def test_gpu_http(c, world, db):
    adm, lab, slots, toks = world
    assert c.post("/api/gpu/jobs", json={"template": "mlp_classifier"}, headers=H(toks[0])).status_code == 409
    db.add(GpuDevice(name="cpu0", node="n1", device_index=0, kind="cpu", status="online")); db.commit()
    t = c.get("/api/gpu/templates", headers=H(toks[0])).json()
    assert "mlp_classifier" in t["templates"] and t["capacity"]["max_per_node"] == 1
    j = c.post("/api/gpu/jobs", json={"template": "mlp_classifier", "params": {"epochs": 10}, "name": "demo"},
               headers=H(toks[0], **{"Idempotency-Key": "abc"})).json()
    j2 = c.post("/api/gpu/jobs", json={"template": "mlp_classifier", "params": {"epochs": 10}, "name": "demo"},
                headers=H(toks[0], **{"Idempotency-Key": "abc"})).json()
    assert j["id"] == j2["id"] and j2["created"] is False
    mine = c.get("/api/gpu/jobs/mine", headers=H(toks[0])).json()
    assert mine[0]["status"] == "queued" and mine[0]["queue_position"] == 1
    assert c.get(f"/api/gpu/jobs/{j['id']}", headers=H(toks[1])).status_code == 404     # private
    assert c.post(f"/api/gpu/jobs/{j['id']}/cancel", headers=H(toks[0])).json()["status"] == "cancelled"
    cl = c.get("/api/gpu/cluster", headers=H(toks[1])).json()
    assert cl["devices"][0]["kind"] == "cpu"
