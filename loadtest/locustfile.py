"""Locust scenario (NOT executed as part of this delivery).
Setup: admin creates a lab, many slots and an open round; then:
  locust -f loadtest/locustfile.py --host http://localhost:8080 -u 300 -r 30 --headless -t 2m
Run once with `--scale backend=1` and once with `--scale backend=3` and compare."""
import random, uuid
from locust import HttpUser, task, between


class Student(HttpUser):
    wait_time = between(0.5, 2)

    def on_start(self):
        email = f"{uuid.uuid4().hex[:10]}@load.test"
        r = self.client.post("/api/auth/register", json={"email": email, "name": "L", "password": "password123"})
        self.h = {"Authorization": f"Bearer {r.json()['token']}"}
        self.slots = [s["id"] for s in self.client.get("/api/slots", headers=self.h).json()]

    @task(5)
    def browse(self):
        self.client.get("/api/slots", headers=self.h)

    @task(3)
    def request_slot(self):
        if self.slots:
            self.client.post("/api/requests", json={"preferences": random.sample(self.slots, min(3, len(self.slots)))},
                             headers={**self.h, "Idempotency-Key": uuid.uuid4().hex})

    @task(1)
    def status(self):
        self.client.get("/api/requests/mine", headers=self.h)
