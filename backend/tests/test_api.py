from datetime import timedelta
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api import router
from app.auth import hash_password
from app.common import DomainError
from app.db import get_db
from app.models import Student, utcnow


@pytest.fixture()
def client(db):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    db.add(Student(email="admin@x.edu", name="Admin", role="admin", password_hash=hash_password("adminpass1")))
    db.commit()
    return TestClient(app)


def H(tok, **kw):
    return {"Authorization": f"Bearer {tok}", **kw}


def test_end_to_end_http_flow(client):
    admin = client.post("/api/auth/login", json={"email": "admin@x.edu", "password": "adminpass1"}).json()["token"]
    assert client.post("/api/auth/login", json={"email": "admin@x.edu", "password": "bad"}).status_code == 401
    toks = [client.post("/api/auth/register", json={"email": f"u{i}@x.edu", "name": f"U{i}",
                                                      "password": "password123"}).json()["token"] for i in range(2)]
    assert client.post("/api/admin/labs", json={"name": "L1"}, headers=H(toks[0])).status_code == 403
    lab = client.post("/api/admin/labs", json={"name": "L1"}, headers=H(admin)).json()
    start = (utcnow() + timedelta(days=1)).isoformat()
    end = (utcnow() + timedelta(days=1, hours=1)).isoformat()
    sid = client.post("/api/admin/slots", json={"lab_id": lab["id"], "start": start, "end": end, "capacity": 1},
                      headers=H(admin)).json()["id"]
    rid = client.post("/api/admin/rounds", json={"deadline": utcnow().isoformat()}, headers=H(admin)).json()["id"]
    r1 = client.post("/api/requests", json={"preferences": [sid]}, headers=H(toks[0], **{"Idempotency-Key": "k"}))
    r1b = client.post("/api/requests", json={"preferences": [sid]}, headers=H(toks[0], **{"Idempotency-Key": "k"}))
    assert r1.json()["id"] == r1b.json()["id"] and r1b.json()["created"] is False
    client.post("/api/requests", json={"preferences": [sid]}, headers=H(toks[1]))
    assert client.post(f"/api/admin/rounds/{rid}/run", headers=H(admin)).json()["allocated"] == 1
    assert client.post(f"/api/admin/rounds/{rid}/run", headers=H(admin)).status_code == 409
    mine = [client.get("/api/bookings/mine", headers=H(t)).json() for t in toks]
    assert sorted(len(m) for m in mine) == [0, 1]
    winner = toks[0] if mine[0] else toks[1]
    loser = toks[1] if winner == toks[0] else toks[0]
    # explanations are private
    req_w = client.get("/api/requests/mine", headers=H(winner)).json()[-1]["id"]
    assert client.get(f"/api/requests/{req_w}/explanation", headers=H(loser)).status_code == 404
    assert client.get(f"/api/requests/{req_w}/explanation", headers=H(winner)).json()["explanation"]
    # cancel -> the carried request of the loser gets the seat
    bid = mine[0][0]["id"] if mine[0] else mine[1][0]["id"]
    out = client.post(f"/api/bookings/{bid}/cancel", headers=H(winner)).json()
    assert out["reallocation"]["reallocated_to"] is not None
    assert len(client.get("/api/bookings/mine", headers=H(loser)).json()) == 1
    assert client.get("/api/notifications", headers=H(loser)).json()
    sim = client.post("/api/admin/simulations", json={"n_students": 20, "n_rounds": 3}, headers=H(admin))
    assert sim.status_code == 201 and len(sim.json()["results"]) == 5


def test_admin_monitoring_endpoints_and_slot_close(client, db):
    admin = client.post("/api/auth/login", json={"email": "admin@x.edu", "password": "adminpass1"}).json()["token"]
    user = client.post("/api/auth/register", json={"email": "m@x.edu", "name": "M", "password": "password123"}).json()["token"]
    assert client.get("/api/admin/stats", headers=H(user)).status_code == 403
    lab = client.post("/api/admin/labs", json={"name": "L"}, headers=H(admin)).json()
    st = (utcnow() + timedelta(days=1)).isoformat(); en = (utcnow() + timedelta(days=1, hours=1)).isoformat()
    sid = client.post("/api/admin/slots", json={"lab_id": lab["id"], "start": st, "end": en, "capacity": 1}, headers=H(admin)).json()["id"]
    s = client.get("/api/admin/stats", headers=H(admin)).json()
    assert s["students"] == 1 and s["open_slots"] == 1 and s["database"] == "up" and s["redis"] == "disabled"
    for path in ("rounds", "bookings", "team-requests", "exchanges", "requests", "slots"):
        assert client.get(f"/api/admin/{path}", headers=H(admin)).status_code == 200
    assert client.post(f"/api/admin/slots/{sid}/close", headers=H(admin)).json()["closed"] is True
    assert client.get("/api/slots", headers=H(user)).json() == []


def test_exchange_pending_lists_my_proposals(client, db):
    from app.models import Booking, Lab, LabSlot
    from app import exchange as fx
    lab = Lab(name="L"); db.add(lab); db.flush()
    st = utcnow() + timedelta(days=2)
    slots = [LabSlot(lab_id=lab.id, start_time=st + timedelta(hours=3 * i), end_time=st + timedelta(hours=3 * i + 1), capacity=1) for i in range(2)]
    db.add_all(slots); db.flush()
    toks, studs = [], []
    for i in range(2):
        toks.append(client.post("/api/auth/register", json={"email": f"p{i}@x.edu", "name": "P", "password": "password123"}).json()["token"])
        studs.append(db.query(Student).filter_by(email=f"p{i}@x.edu").one())
    bks = [Booking(student_id=studs[i].id, slot_id=slots[i].id) for i in range(2)]
    db.add_all(bks); db.commit()
    fx.create_listing(db, studs[0], bks[0].id); db.commit()
    ex = client.post("/api/exchange/request", json={"my_booking_id": bks[1].id, "target_booking_id": bks[0].id}, headers=H(toks[1])).json()
    mine0 = client.get("/api/exchange/pending", headers=H(toks[0])).json()
    assert mine0[0]["id"] == ex["id"] and mine0[0]["i_consented"] is False
    assert client.get("/api/exchange/pending", headers=H(toks[1])).json()[0]["i_consented"] is True
    assert client.post(f"/api/exchange/{ex['id']}/consent", headers=H(toks[0])).json()["status"] == "executed"
    assert client.get("/api/exchange/pending", headers=H(toks[0])).json() == []
