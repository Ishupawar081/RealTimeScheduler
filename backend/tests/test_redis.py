import os, threading, time
from app import cache
from app.config import settings

REDIS = os.getenv("TEST_REDIS_URL")


def test_dead_redis_fails_open(monkeypatch):
    """Redis configured but unreachable: nothing raises, rate limiting is skipped, waker degrades to sleep."""
    monkeypatch.setattr(settings, "redis_url", "redis://127.0.0.1:1/0")
    monkeypatch.setattr(cache, "_client", None); monkeypatch.setattr(cache, "_down_until", 0.0)
    assert cache.rate_limited("k", 1) is False and cache.rate_limited("k", 1) is False
    cache.publish_notification(1, 1)
    assert cache.status() == "down"
    w = cache.Waker(1); t = time.time(); w.wait(0.1); w.close()
    assert time.time() - t >= 0.1


def test_disabled_redis(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "")
    assert cache.status() == "disabled" and cache.rate_limited("x", 1) is False


import pytest
@pytest.mark.skipif(not REDIS, reason="needs TEST_REDIS_URL")
def test_real_redis_ratelimit_and_pubsub(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", REDIS)
    monkeypatch.setattr(cache, "_client", None); monkeypatch.setattr(cache, "_down_until", 0.0)
    assert cache.status() == "up"
    key = f"t{time.time()}"
    assert [cache.rate_limited(key, 3) for _ in range(5)] == [False, False, False, True, True]
    w = cache.Waker(42)
    threading.Timer(0.3, cache.publish_notification, args=(42, 7)).start()
    t = time.time(); w.wait(5); w.close()
    assert time.time() - t < 2          # woken by publish, not by the timeout


def test_broken_subscription_does_not_mark_shared_client_down(monkeypatch):
    """Regression: an SSE disconnect used to poison the replica-wide Redis client for 5 s."""
    from app import cache

    class BrokenPubSub:
        def get_message(self, timeout):
            raise ConnectionError("Connection closed by server.")

        def close(self):
            pass
    calls = []
    monkeypatch.setattr(cache, "_fail", lambda e: calls.append(e))
    w = cache.Waker.__new__(cache.Waker)
    w.ps = BrokenPubSub()
    w.wait(0.01)
    assert calls == [] and w.ps is None
