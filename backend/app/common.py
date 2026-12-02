import json
from sqlalchemy import select
from .config import DEFAULT_POLICY
from .models import AuditLog, Notification, SystemConfig


class DomainError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


def get_policy(db) -> dict:
    row = db.get(SystemConfig, "policy")
    return {**DEFAULT_POLICY, **(row.value if row else {})}


def set_policy(db, updates: dict) -> dict:
    unknown = set(updates) - set(DEFAULT_POLICY)
    if unknown:
        raise DomainError(f"unknown policy keys: {sorted(unknown)}")
    if updates.get("ranking_policy", "lexicographic") not in ("lexicographic", "numeric"):
        raise DomainError("ranking_policy must be lexicographic or numeric")
    if not 0 <= float(updates.get("first_time_quota", 0)) <= 1:
        raise DomainError("first_time_quota must be within [0,1]")
    cur = get_policy(db)
    cur.update(updates)
    row = db.get(SystemConfig, "policy")
    if row:
        row.value = cur
    else:
        db.add(SystemConfig(key="policy", value=cur))
    return cur


def audit(db, actor_id, action, entity="", entity_id=None, **detail):
    db.add(AuditLog(actor_id=actor_id, action=action, entity=entity, entity_id=entity_id, detail=detail))


def notify(db, student_id, type_, message, **payload):
    """Rows are written in the SAME transaction as the state change (outbox pattern).
    Delivery is retried separately by the worker; failure never rolls back a booking."""
    n = Notification(student_id=student_id, type=type_, message=message, payload=payload)
    db.add(n)
    return n
