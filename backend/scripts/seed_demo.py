"""Create a small, repeatable demo setup using the public admin API.

Usage (from backend): python -m scripts.seed_demo
Optional environment: DEMO_API_URL, ADMIN_EMAIL, ADMIN_PASSWORD
"""
from datetime import datetime, timedelta, timezone
import json
import os
import urllib.error
import urllib.request

BASE = os.getenv("DEMO_API_URL", "http://127.0.0.1:8000/api").rstrip("/")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@example.edu")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin12345")


def call(path, method="GET", body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, method=method, headers=headers,
                               data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return json.loads(res.read().decode())
    except urllib.error.HTTPError as exc:
        message = exc.read().decode(errors="replace")
        raise RuntimeError(f"{method} {path} failed ({exc.code}): {message}") from exc


def next_weekday(days_ahead):
    d = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days_ahead)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def iso(dt):
    return dt.replace(tzinfo=None).isoformat(timespec="seconds")


def main():
    auth = call("/auth/login", "POST", {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    token = auth["token"]
    labs = call("/labs", token=token)
    lab_map = {l["name"]: l["id"] for l in labs}
    demo_labs = [
        ("Demo AI Lab", "GPU,Python,CUDA,ML", "AI & machine learning experiments"),
        ("Demo Systems Lab", "Linux,Networking,CPU", "Systems and networking work"),
        ("Demo Robotics Lab", "Robotics,Arduino,Sensors", "Robotics and embedded projects"),
        ("Demo Data Lab", "Python,SQL,Data Science", "Data engineering and analytics"),
    ]
    for name, equipment, _ in demo_labs:
        if name not in lab_map:
            lab = call("/admin/labs", "POST", {"name": name, "equipment": equipment}, token)
            lab_map[name] = lab["id"]

    existing = call("/admin/slots", token=token)
    existing_keys = {(s["lab_id"], datetime.fromisoformat(str(s["start"]).replace("Z", "")).replace(tzinfo=None).isoformat(timespec="minutes")) for s in existing}
    made = []
    for day_offset, daypart in [(1, 9), (1, 14), (2, 10), (2, 15)]:
        start = next_weekday(day_offset).replace(hour=daypart, minute=0)
        end = start + timedelta(hours=2)
        for name, _, _ in demo_labs:
            lab_id = lab_map[name]
            key = (lab_id, start.replace(tzinfo=None).isoformat(timespec="minutes"))
            if key in existing_keys:
                continue
            slot = call("/admin/slots", "POST", {"lab_id": lab_id, "start": iso(start), "end": iso(end), "capacity": 1}, token)
            made.append((name, slot["id"], start))
            existing_keys.add(key)

    rounds = call("/admin/rounds", token=token)
    open_round = next((r for r in rounds if r.get("status") == "open"), None)
    if not open_round:
        deadline = datetime.now(timezone.utc) + timedelta(minutes=45)
        new_round = call("/admin/rounds", "POST", {"deadline": iso(deadline)}, token)
        open_round = {**new_round, "status": "open", "deadline": iso(deadline)}

    print("Demo setup complete.")
    print(f"Admin: {ADMIN_EMAIL}")
    print(f"Open allocation round: #{open_round.get('number')} (deadline {open_round.get('deadline')})")
    print(f"Demo labs: {len(demo_labs)}")
    print(f"New demo slots created: {len(made)}")
    for name, slot_id, start in made:
        print(f"  {name}: slot #{slot_id} — {start.strftime('%a %d %b, %H:%M UTC')}")
    print("Register 2–4 student accounts in the UI to demonstrate fairness and allocation.")


if __name__ == "__main__":
    main()
