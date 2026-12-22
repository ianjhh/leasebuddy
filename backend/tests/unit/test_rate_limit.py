from starlette.requests import HTTPConnection

from app.config import settings
from app.services import rate_limit
from app.services.rate_limit import RateLimiter, client_ip


def connection(headers: dict[str, str]) -> HTTPConnection:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return HTTPConnection({"type": "http", "headers": raw, "client": ("10.0.0.1", 1)})


async def test_window_slides_and_keys_are_separate(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: now)
    limiter = RateLimiter("")
    assert [await limiter.allow("a", 2, 60) for _ in range(3)] == [True, True, False]
    assert await limiter.allow("b", 2, 60)
    now += 61
    assert await limiter.allow("a", 2, 60)


async def test_idle_visitors_are_forgotten(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: now)
    limiter = RateLimiter("")
    for visitor in range(100):
        await limiter.allow(f"ip-{visitor}", 1, 60)
    now += 200
    await limiter.allow("new", 1, 60)
    assert list(limiter._hits) == ["new"]


def test_client_ip_prefers_the_trusted_header(monkeypatch):
    spoofed = connection({"X-Forwarded-For": "1.1.1.1, 2.2.2.2", "CF-Connecting-IP": "9.9.9.9"})
    monkeypatch.setattr(settings, "CLIENT_IP_HEADER", "CF-Connecting-IP")
    assert client_ip(spoofed) == "9.9.9.9"
    monkeypatch.setattr(settings, "CLIENT_IP_HEADER", "")
    assert client_ip(spoofed) == "1.1.1.1"
    assert client_ip(connection({})) == "10.0.0.1"
