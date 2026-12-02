"""Create a repeatable demo setup through the public admin API (safe to run several times).

Usage (from backend/):  python -m scripts.seed_demo
Environment: DEMO_API_URL (default http://127.0.0.1:8000/api), ADMIN_EMAIL, ADMIN_PASSWORD,
             DEMO_STUDENTS=4 (create student1..N@demo.edu with password "password123"; 0 = none), DEMO_DAYS=5
Creates: 3 labs with physical seat layouts (aisles, GPU seats) and equipment, hourly slots 09:00-17:00 UTC for the
next DEMO_DAYS days, an open allocation round, and demo student accounts.
"""
from datetime import datetime, timedelta, timezone
import json
import os
import urllib.error
import urllib.request

BASE = os.getenv("DEMO_API_URL", "http://127.0.0.1:8000/api").rstrip("/")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@example.edu")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin12345")
N_STUDENTS = int(os.getenv("DEMO_STUDENTS", "4"))
DAYS = int(os.getenv("DEMO_DAYS", "5"))

LABS = [
    # name, location, description, rows, cols, aisle_after, gpu_cols, equipment
    ("AI & Robotics Lab", "Block C, 2nd floor", "GPU workstations for ML and robot perception", 4, 6, [3], [1, 6],
     [("gpu", 8), ("python", 24), ("cuda", 8), ("ros", 4)]),
    ("Embedded Systems Lab", "Block B, ground floor", "Microcontrollers, oscilloscopes, sensors", 3, 5, [2], [],
     [("arduino", 15), ("oscilloscope", 6), ("python", 15)]),
    ("Networks Lab", "Block A, 1st floor", "Linux machines and networking gear", 3, 4, [], [],
     [("linux", 12), ("networking", 12)]),
]


def call(path, method="GET", body=None, token=None, ok404=False):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, method=method, headers=headers,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.loads(res.read().decode())
    except urllib.error.HTTPError as exc:
        message = exc.read().decode(errors="replace")
        if ok404 and exc.code in (404, 409):
            return None
        raise RuntimeError(f"{method} {path} failed ({exc.code}): {message}") from exc


def iso(dt):
    return dt.replace(tzinfo=None).isoformat(timespec="seconds")


def main():
    token = call("/auth/login", "POST", {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})["token"]
    lab_map = {l["name"]: l for l in call("/labs", token=token)}
    created_slots = 0
    for name, loc, desc, rows, cols, aisle, gpu_cols, equipment in LABS:
        if name not in lab_map:
            lab = call("/admin/labs", "POST", {"name": name, "location": loc}, token)
            call(f"/admin/labs/{lab['id']}", "PATCH", {"description": desc}, token)
            lab_map[name] = {"id": lab["id"], "seat_count": 0}
        lab_id = lab_map[name]["id"]
        if not lab_map[name].get("seat_count"):
            call(f"/admin/labs/{lab_id}/seats/grid", "POST",
                 {"rows": rows, "cols": cols, "aisle_after": aisle, "gpu_cols": gpu_cols}, token)
        for item, qty in equipment:
            call(f"/admin/labs/{lab_id}/equipment", "POST", {"name": item, "quantity": qty}, token)
        today = datetime.now(timezone.utc).date()
        out = call("/admin/slots/bulk", "POST", {
            "lab_id": lab_id, "date_from": str(today + timedelta(days=1)), "date_to": str(today + timedelta(days=DAYS)),
            "day_start": "09:00", "day_end": "17:00", "duration_minutes": 60, "weekdays": [0, 1, 2, 3, 4, 5, 6]}, token)
        created_slots += out["created"]

    rounds = call("/admin/rounds", token=token)
    open_round = next((r for r in rounds if r.get("status") == "open"), None)
    if not open_round:
        deadline = datetime.now(timezone.utc) + timedelta(minutes=5)
        open_round = call("/admin/rounds", "POST", {"deadline": iso(deadline)}, token)

    made_students = []
    for i in range(1, N_STUDENTS + 1):
        email = f"student{i}@demo.edu"
        r = call("/auth/register", "POST", {"email": email, "name": f"Student {i}", "password": "password123"}, ok404=True)
        if r:
            made_students.append(email)

    sched = call("/admin/scheduler", token=token)
    print("Demo setup complete.")
    print(f"  admin: {ADMIN_EMAIL}")
    print(f"  labs: {', '.join(n for n, *_ in LABS)} (seat layouts + equipment)")
    print(f"  new slots: {created_slots} (hourly 09:00-17:00 UTC, next {DAYS} days)")
    print(f"  open round: #{open_round.get('number')}; automatic allocation {sched['mode']} every {sched['interval_minutes']} min")
    if made_students:
        print(f"  new students: {', '.join(made_students)} (password: password123)")


if __name__ == "__main__":
    main()
