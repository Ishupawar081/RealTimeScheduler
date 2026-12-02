"""Background worker. Safe to run N copies: rounds and events are claimed with compare-and-set updates
and time-limited leases stored in PostgreSQL; a crashed worker's lease simply expires."""
import logging, signal, time
from datetime import timedelta
from sqlalchemy import select
from .config import settings
from .db import SessionLocal
from . import cache
from .main import init_db, setup_logging
from .models import Notification, utcnow
from . import availability as av, scheduling as sch

log = logging.getLogger("worker")
_stop = False


def deliver(n: Notification):
    """External channel hook (email/push). In-app delivery = the row itself, already visible via SSE."""
    log.info("deliver notification %s to student %s", n.id, n.student_id)


def tick(db):
    now = utcnow()
    for rid in sch.due_rounds(db, now):
        out = sch.run_round(db, rid)
        if out:
            log.info("round complete %s", out)
    av.expire_offers(db, now)            # offer expiry cascades to the next eligible waiting student
    av.process_confirmations(db, now)    # reminder -> at-risk -> (policy-gated) release
    db.commit()
    for eid in sch.pending_events(db, now):
        sch.handle_event(db, eid)
    for n in db.scalars(select(Notification).where(Notification.delivery_status == "pending",
                                                    Notification.next_attempt_at <= now).limit(100)):
        try:
            deliver(n)
            n.delivery_status = "sent"
        except Exception:
            n.attempts += 1
            n.next_attempt_at = now + timedelta(seconds=min(300, 2 ** n.attempts))
            if n.attempts >= 8:
                n.delivery_status = "failed"
    db.commit()


def main():
    global _stop
    setup_logging()
    cache.install_publish_hooks()
    init_db()
    signal.signal(signal.SIGTERM, lambda *a: globals().__setitem__("_stop", True))
    signal.signal(signal.SIGINT, lambda *a: globals().__setitem__("_stop", True))
    log.info("worker started")
    while not _stop:
        try:
            with SessionLocal() as db:
                tick(db)
        except Exception:
            log.exception("tick failed")
        time.sleep(settings.worker_poll_seconds)
    log.info("worker stopped gracefully")


if __name__ == "__main__":
    main()
