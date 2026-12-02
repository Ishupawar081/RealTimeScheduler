"""Optional Redis integration. EVERYTHING here is best-effort and fails open:
  * pub/sub wake-ups so SSE streams react immediately instead of waiting for the next DB poll,
  * fixed-window rate limiting for auth endpoints.
PostgreSQL stays authoritative: with Redis absent/down SSE simply polls the notifications table and
rate limiting is skipped."""
import logging, time
from sqlalchemy import event
from sqlalchemy.orm import Session
from .config import settings
from .models import Notification

log = logging.getLogger("cache")
_client = None
_down_until = 0.0


def client():
    """Lazy client; after a failure it is not retried for 5 s so a dead Redis costs ~nothing."""
    global _client, _down_until
    if not settings.redis_url or time.time() < _down_until:
        return None
    if _client is None:
        try:
            import redis
            _client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.3, socket_timeout=0.5,
                                           decode_responses=True)
        except Exception:
            _down_until = time.time() + 5
            return None
    return _client


def _fail(e):
    global _client, _down_until
    log.warning("redis unavailable, degrading to PostgreSQL only: %s", e)
    _client, _down_until = None, time.time() + 5


def status() -> str:
    c = client()
    if not settings.redis_url:
        return "disabled"
    try:
        return "up" if c and c.ping() else "down"
    except Exception as e:
        _fail(e)
        return "down"


def publish_notification(student_id: int, notification_id: int):
    c = client()
    if c:
        try:
            c.publish(f"notif:{student_id}", str(notification_id))
        except Exception as e:
            _fail(e)


def rate_limited(key: str, limit: int, window: int = 60) -> bool:
    """True if over the limit. Fails open (returns False) when Redis is unavailable."""
    c = client()
    if not c or limit <= 0:
        return False
    try:
        k = f"rl:{key}:{int(time.time() // window)}"
        n = c.incr(k)
        if n == 1:
            c.expire(k, window + 1)
        return n > limit
    except Exception as e:
        _fail(e)
        return False


class Waker:
    """Used by one SSE connection: wait(timeout) returns early when a notification is published."""

    def __init__(self, student_id: int):
        self.ps = None
        c = client()
        if c:
            try:
                self.ps = c.pubsub(ignore_subscribe_messages=True)
                self.ps.subscribe(f"notif:{student_id}")
            except Exception as e:
                _fail(e)
                self.ps = None

    def wait(self, timeout: float):
        ps = self.ps
        if ps:
            try:
                ps.get_message(timeout=timeout)
                return
            except Exception as e:
                # Only THIS subscription is broken (typically: the SSE client disconnected and close() ran while a
                # thread was still waiting). Do not mark the shared client down - that would disable rate limiting
                # and wake-ups for every other user of this replica. Fall back to polling for this stream.
                if not self.closed:
                    log.debug("pubsub wait failed, falling back to polling: %s", e)
                self.ps = None
        time.sleep(timeout)

    closed = False

    def close(self):
        self.closed = True
        try:
            if self.ps:
                self.ps.close()
        except Exception:
            pass


_installed = False


def install_publish_hooks():
    """After any commit that inserted notifications, publish their ids (central; no call-site changes)."""
    global _installed
    if _installed:
        return
    _installed = True

    @event.listens_for(Session, "after_flush")
    def _collect(session, ctx):
        for obj in session.new:
            if isinstance(obj, Notification):
                session.info.setdefault("notif", []).append(obj)

    @event.listens_for(Session, "after_commit")
    def _publish(session):
        for n in session.info.pop("notif", []):
            publish_notification(n.student_id, n.id)

    @event.listens_for(Session, "after_rollback")
    def _drop(session):
        session.info.pop("notif", None)
