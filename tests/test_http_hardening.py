from __future__ import annotations

import json
import logging

from guidopress.middleware import RateLimiter
from tests.helpers import create


def test_security_headers(client):  # type: ignore[no-untyped-def]
    r = client.get("/health")
    h = r.headers
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert "default-src 'none'" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "no-referrer"
    assert h["cache-control"] == "no-store"
    assert "x-request-id" in h
    assert "server" not in h
    assert "strict-transport-security" not in h  # test env: no HSTS


def test_hsts_outside_dev(app_factory):  # type: ignore[no-untyped-def]
    with app_factory(APP_ENV="staging", ALLOW_DEV_IDENTITY="false") as c:
        assert "max-age=63072000" in c.get("/health").headers["strict-transport-security"]
        assert c.get("/docs").status_code == 404


def test_docs_csp_in_dev(client):  # type: ignore[no-untyped-def]
    r = client.get("/docs")
    assert r.status_code == 200 and "cdn.jsdelivr.net" in r.headers["content-security-policy"]


def test_body_size_limit(client, as_user):  # type: ignore[no-untyped-def]
    big = "x" * (600 * 1024)
    r = client.post("/api/content", headers=as_user("alice", "author"), json={"title": "t", "body": big})
    assert r.status_code == 413


def test_body_size_limit_streamed(client, as_user):  # type: ignore[no-untyped-def]
    def gen():  # type: ignore[no-untyped-def]
        for _ in range(700):
            yield b"x" * 1024

    h = {**as_user("alice", "author"), "content-type": "application/json"}
    r = client.post("/api/content", headers=h, content=gen())
    assert r.status_code == 413


def test_invalid_content_length(client):  # type: ignore[no-untyped-def]
    r = client.post("/api/content", headers={"content-length": "abc"}, content=b"")
    assert r.status_code == 400


def test_rate_limit(app_factory, as_user):  # type: ignore[no-untyped-def]
    with app_factory(RATE_LIMIT_PER_MINUTE="3", RATE_LIMIT_PUBLIC_PER_MINUTE="2") as c:
        h = as_user("alice", "author")
        codes = [c.get("/api/content", headers=h).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        pub = [c.get("/api/public/content").status_code for _ in range(3)]
        assert pub == [200, 200, 429]
        r = c.get("/api/public/content")
        assert int(r.headers["retry-after"]) >= 1
        assert c.get("/health").status_code == 200  # probes exempt


def test_rate_limiter_unit():  # type: ignore[no-untyped-def]
    rl = RateLimiter(limit=1, window=60, max_keys=2)
    assert rl.allow("a")[0] and not rl.allow("a")[0]
    rl.allow("b")
    rl.allow("c")
    rl.allow("d")  # exceeds max_keys -> table cleared (bounded memory)
    assert rl.allow("a")[0]
    rl.reset()
    assert rl.allow("a")[0]


def test_cors(app_factory):  # type: ignore[no-untyped-def]
    with app_factory(CORS_ALLOW_ORIGINS='["https://portal.example.test"]') as c:
        ok = c.options(
            "/api/content", headers={"Origin": "https://portal.example.test", "Access-Control-Request-Method": "GET"}
        )
        assert ok.headers.get("access-control-allow-origin") == "https://portal.example.test"
        bad = c.options(
            "/api/content", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"}
        )
        assert "access-control-allow-origin" not in bad.headers


def test_trusted_hosts(app_factory):  # type: ignore[no-untyped-def]
    with app_factory(TRUSTED_HOSTS='["api.example.test"]') as c:
        assert c.get("/health").status_code == 400
        assert c.get("/health", headers={"host": "api.example.test"}).status_code == 200


def test_unhandled_errors_hide_details(client, as_user, monkeypatch):  # type: ignore[no-untyped-def]
    from guidopress import main

    def boom(*a, **k):  # type: ignore[no-untyped-def]
        raise RuntimeError("db password is hunter2")

    monkeypatch.setattr(main, "_load_item", boom)
    from fastapi.testclient import TestClient

    c = TestClient(client.app, raise_server_exceptions=False)
    r = c.get("/api/content/1", headers=as_user("alice", "author"))
    assert r.status_code == 500 and r.json() == {"detail": "Internal server error"}
    assert "hunter2" not in r.text


def test_ready_reports_db_failure(client, monkeypatch):  # type: ignore[no-untyped-def]
    from sqlalchemy.orm import Session

    def fail(*a, **k):  # type: ignore[no-untyped-def]
        raise OSError("down")

    monkeypatch.setattr(Session, "execute", fail)
    assert client.get("/ready").status_code == 503


def test_logs_are_structured_and_phi_free(client, as_user):  # type: ignore[no-untyped-def]
    import io

    from guidopress.logging_config import JsonFormatter

    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    old = root.level
    root.setLevel(logging.INFO)
    try:
        create(client, as_user("alice", "author"), "phi-check", body="PHI-MARKER-BODY", title="PHI-MARKER-TITLE")
        client.get("/api/public/content?q=PHI-MARKER-QUERY")
        client.get("/api/public/content/phi-check")
        client.get("/api/content", headers={"Authorization": "Bearer PHI-MARKER-TOKEN"})
    finally:
        root.removeHandler(handler)
        root.setLevel(old)
    # Drop the test client's own transport logs (httpx, or httpx2 when the mcp SDK installs it); the app's are kept.
    client_loggers = ('"logger": "httpx"', '"logger": "httpx2"')
    out = "\n".join(line for line in buf.getvalue().splitlines() if not any(c in line for c in client_loggers))
    lines = [json.loads(line) for line in out.splitlines()]
    assert any(line.get("path") == "/api/public/content/{slug}" for line in lines)
    assert "PHI-MARKER" not in out and "phi-check" not in out


def test_json_formatter_exc_info():  # type: ignore[no-untyped-def]
    from guidopress.logging_config import JsonFormatter

    try:
        raise ValueError("secret")
    except ValueError:
        import sys

        rec = logging.LogRecord("x", logging.ERROR, __file__, 1, "boom", None, sys.exc_info())
    out = json.loads(JsonFormatter().format(rec))
    assert out["exc_type"] == "ValueError" and "secret" not in json.dumps(out)
