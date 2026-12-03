import pytest
import requests

from threadpulse.http import (
    BlockedError,
    HttpClient,
    HttpError,
    HttpSettings,
    NetworkError,
    NotFoundError,
    RateLimitedError,
    redact,
)

from .conftest import FakeSession, make_response

URL = "https://api.example.com/x"


def client(session, sleeps, **kw):
    settings = HttpSettings(max_retries=kw.pop("max_retries", 2), backoff_base_seconds=0.01, **kw)
    return HttpClient(settings, session, sleep=sleeps.append)


def test_sets_user_agent():
    session = FakeSession()
    HttpClient(HttpSettings(user_agent="UA/1"), session)
    assert session.headers["User-Agent"] == "UA/1"


def test_retry_after_on_429(sleeps):
    session = FakeSession([make_response(429, headers={"Retry-After": "3"}), make_response(200, {"ok": True})])
    assert client(session, sleeps).get_json(URL) == {"ok": True}
    assert 3.0 in sleeps


def test_discord_retry_after_in_body(sleeps):
    session = FakeSession([make_response(429, {"retry_after": 0.5}), make_response(204)])
    client(session, sleeps).request("POST", URL)
    assert 0.5 in sleeps


def test_5xx_retries_then_raises(sleeps):
    session = FakeSession([make_response(502)] * 3)
    with pytest.raises(HttpError, match="502"):
        client(session, sleeps).get_json(URL)
    assert len(session.calls) == 3


def test_network_error_retries(sleeps):
    session = FakeSession([requests.ConnectionError("boom"), make_response(200, [])])
    assert client(session, sleeps).get_json(URL) == []
    session = FakeSession([requests.Timeout()] * 3)
    with pytest.raises(NetworkError):
        client(session, sleeps).get_json(URL)


def test_403_and_404_are_not_retried(sleeps):
    session = FakeSession([make_response(403, text="<html>blocked</html>")])
    with pytest.raises(BlockedError) as exc:
        client(session, sleeps).get_json(URL)
    assert "(página HTML)" in str(exc.value)
    session = FakeSession([make_response(404)])
    with pytest.raises(NotFoundError):
        client(session, sleeps).get_json(URL)
    assert len(session.calls) == 1


def test_wait_too_long_gives_up(sleeps):
    session = FakeSession([make_response(429, headers={"Retry-After": "900"})])
    with pytest.raises(RateLimitedError):
        client(session, sleeps, max_wait_seconds=60).get_json(URL)
    assert sleeps == []


def test_min_interval_per_host(sleeps):
    clock = [100.0]
    session = FakeSession([make_response(200, {})] * 2)
    http = HttpClient(HttpSettings(), session, sleep=lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s)), monotonic=lambda: clock[0])
    http.set_min_interval("https://api.example.com", 5)
    http.get_json(URL)
    http.get_json(URL)
    assert sleeps == [pytest.approx(5.0)]


def test_exhausted_quota_header_delays_next_call(sleeps):
    clock = [0.0]
    session = FakeSession([
        make_response(200, {}, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "12"}),
        make_response(200, {}),
    ])
    http = HttpClient(HttpSettings(), session, sleep=sleeps.append, monotonic=lambda: clock[0])
    http.get_json(URL)
    http.get_json(URL)
    assert sleeps == [pytest.approx(12.0)]


def test_redact_webhook():
    url = "https://discord.com/api/webhooks/123456/SECRET-token_x"
    assert redact(url) == "https://discord.com/api/webhooks/123456/***"
