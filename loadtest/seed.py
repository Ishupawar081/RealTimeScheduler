"""Seeds a lab, slots and an open round through the API. usage: python loadtest/seed.py http://127.0.0.1:8080"""
import sys
from datetime import datetime, timedelta, timezone
import httpx

host = sys.argv[1]
n_slots = int(sys.argv[2]) if len(sys.argv) > 2 else 40
c = httpx.Client(base_url=host, timeout=30)
tok = c.post("/api/auth/login", json={"email": "admin@example.edu", "password": "admin12345"}).json()["token"]
h = {"Authorization": f"Bearer {tok}"}
lab = c.post("/api/admin/labs", json={"name": "LoadLab", "equipment": "pc"}, headers=h).json()
base = (datetime.now(timezone.utc) + timedelta(days=2)).replace(tzinfo=None, minute=0, second=0, microsecond=0)
for i in range(n_slots):
    s = base + timedelta(hours=i)
    c.post("/api/admin/slots", json={"lab_id": lab["id"], "start": s.isoformat(),
           "end": (s + timedelta(hours=1)).isoformat(), "capacity": 5}, headers=h)
c.post("/api/admin/rounds", json={"deadline": (datetime.now(timezone.utc) + timedelta(days=30)).replace(tzinfo=None).isoformat()}, headers=h)
print("seeded", n_slots, "slots")
