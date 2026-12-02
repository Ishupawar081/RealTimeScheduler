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
    for k, v in updates.items():
        default = DEFAULT_POLICY[k]
        if isinstance(default, bool):
            if not isinstance(v, bool):
                raise DomainError(f"{k} must be true/false")
        elif isinstance(default, (int, float)) and not isinstance(default, bool):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise DomainError(f"{k} must be a number")
            if v < 0:
                raise DomainError(f"{k} must be >= 0")
            if isinstance(default, int) and not isinstance(default, bool):
                updates[k] = int(v) if float(v).is_integer() else v
    if "team_seat_adjacency" in updates and updates["team_seat_adjacency"] not in (4, 8):
        raise DomainError("team_seat_adjacency must be 4 or 8")
    for k in ("exchange_max_cycle_len",):
        if k in updates and updates[k] < 2:
            raise DomainError(f"{k} must be >= 2")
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


def raise_alert(db, severity, kind, message, dedupe_key=None, **detail):
    """Record an operator alert. With a dedupe_key the alert is created once (until acknowledged + rekeyed)."""
    from .models import Alert
    from sqlalchemy.exc import IntegrityError
    if dedupe_key and db.scalar(select(Alert.id).where(Alert.dedupe_key == dedupe_key)):
        return None
    a = Alert(severity=severity, kind=kind, message=message, detail=detail, dedupe_key=dedupe_key)
    if dedupe_key:
        try:
            with db.begin_nested():
                db.add(a)
        except IntegrityError:
            return None
    else:
        db.add(a)
    return a
