# Copyright 2026 Roy Woods
"""Web UI tests: every page and flow, role and object-level authorization negatives, CSRF, headers, XSS."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from guidopress.ui import kit
from guidopress.ui.app import create_ui_app
from tests.conftest import ROLE_GROUP, TokenFactory

BASE = "http://127.0.0.1"
SYNTH = "<p>Synthetic leaflet text for testing only.</p>"


class UI:
    def __init__(self, client: TestClient) -> None:
        self.c = client
        self.csrf = ""

    def get(self, path: str, **kw: Any) -> Any:
        r = self.c.get(path, follow_redirects=False, **kw)
        m = re.search(r'name="csrf" value="([^"]+)"', r.text)
        if m:
            self.csrf = m.group(1)
        return r

    def post(self, path: str, data: dict[str, str] | None = None, csrf: bool = True, **kw: Any) -> Any:
        payload = dict(data or {})
        if csrf:
            payload.setdefault("csrf", self.csrf)
        headers = {"Origin": BASE, "Sec-Fetch-Site": "same-origin"} | kw.pop("headers", {})
        return self.c.post(path, data=payload, headers=headers, follow_redirects=False, **kw)

    def login(self, token: str) -> Any:
        r = self.post("/login", {"token": token}, csrf=False)
        assert r.status_code == 303, r.text
        self.get("/")
        return r


@pytest.fixture
def ui_factory(app_factory: Callable[..., TestClient], make_token: TokenFactory) -> Iterator[Callable[..., UI]]:
    api = app_factory()
    apps: list[TestClient] = []

    def make(user: str | None = None, *roles: str) -> UI:
        client = TestClient(create_ui_app(api_app=api.app), base_url=BASE)
        apps.append(client)
        ui = UI(client)
        if user:
            ui.login(make_token(user, [ROLE_GROUP[r] for r in roles]))
        return ui

    yield make
    for c in apps:
        c.close()
    api.close()


def _create(ui: UI, title: str = "Heart health basics", body: str = SYNTH) -> int:
    ui.get("/content/new")
    r = ui.post("/content/new", {"title": title, "body": body, "topic": "cardiology", "audience": "adults, carers"})
    assert r.status_code == 303, r.text
    return int(r.headers["location"].rsplit("/", 1)[1])


def _act(ui: UI, item: int, action: str, reason: str | None = "Synthetic reason", confirm: bool = True) -> Any:
    ui.get(f"/content/{item}")
    data = {"confirm": "yes"} if confirm else {}
    if reason is not None:
        data["reason"] = reason
    return ui.post(f"/content/{item}/{action}", data)


def test_login_page_headers_and_static_css(ui_factory: Callable[..., UI]) -> None:
    ui = ui_factory()
    r = ui.get("/login")
    assert r.status_code == 200 and "Access token" in r.text
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert "script-src" not in r.headers["content-security-policy"]
    for h in ("x-content-type-options", "x-frame-options", "referrer-policy", "cache-control"):
        assert h in r.headers
    assert "<script" not in r.text
    css = ui.get("/static/ui.css")
    assert css.status_code == 200 and "text/css" in css.headers["content-type"]
    assert "http://" not in css.text and "https://" not in css.text and "@import" not in css.text
    assert ui.get("/").headers["location"] == "/login"
    assert ui.get("/content/1").headers["location"] == "/login"


def test_login_failures_cookie_flags_and_logout(ui_factory: Callable[..., UI], make_token: TokenFactory) -> None:
    ui = ui_factory()
    assert ui.post("/login", {"token": "not-a-jwt"}, csrf=False).status_code == 401
    assert ui.post("/login", {"token": ""}, csrf=False).status_code == 401
    assert ui.post("/login", {"token": "x"}, csrf=False, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    r = ui.post("/login", {"token": make_token("alice", ["cur-author"])}, csrf=False)
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Secure" not in cookie
    first = ui.c.cookies.get("ui_session")
    assert ui.get("/login").headers["location"] == "/"
    ui.post("/login", {"token": make_token("alice", ["cur-author"])}, csrf=False)
    assert ui.c.cookies.get("ui_session") != first  # session id rotated on every sign-in
    page = ui.get("/")
    assert "alice" in page.text and "author" in page.text
    assert ui.post("/logout", {"csrf": "wrong"}).status_code == 403
    assert ui.post("/logout").status_code == 303
    assert ui.get("/").headers["location"] == "/login"
    assert ui.post("/logout").headers["location"] == "/login"


def test_author_review_publish_end_to_end(ui_factory: Callable[..., UI], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    author, reviewer, publisher = (
        ui_factory("ann", "author"),
        ui_factory("rita", "reviewer"),
        ui_factory("pat", "publisher"),
    )
    item = _create(author, body="<p>Synthetic body</p><script>alert(1)</script><p onclick=x>ok</p>")
    page = author.get(f"/content/{item}")
    assert page.status_code == 200 and "Submit for review" in page.text and "draft" in page.text
    assert "<script>alert" not in page.text and "onclick" not in page.text
    assert author.get(f"/content/{item}/preview").status_code == 200
    edit = author.get(f"/content/{item}/edit")
    assert edit.status_code == 200 and "Save new revision" in edit.text
    r = author.post(f"/content/{item}/edit", {"title": "Heart health basics v2", "body": SYNTH, "change_note": "tidy"})
    assert r.status_code == 303
    assert "Heart health basics v2" in author.get(f"/content/{item}").text
    assert author.post(f"/content/{item}/submit").status_code == 303
    assert "Submitted for review." in author.get(f"/content/{item}").text

    queue = reviewer.get("/review")
    assert queue.status_code == 200 and "Heart health basics v2" in queue.text
    assert _act(reviewer, item, "reject", reason=None).status_code == 400  # reason required
    assert _act(reviewer, item, "approve", confirm=False).status_code == 400  # confirmation required
    assert _act(reviewer, item, "approve").status_code == 303
    assert "Approved" in reviewer.get(f"/content/{item}").text
    assert _act(reviewer, item, "publish").status_code == 403  # reviewer lacks publisher role

    assert "Heart health basics v2" in publisher.get("/publish").text
    assert _act(publisher, item, "publish").status_code == 303
    assert "Published." in publisher.get(f"/content/{item}").text
    cal = publisher.get("/calendar")
    assert cal.status_code == 200 and "published: Heart health basics v2" in cal.text
    assert publisher.get("/calendar?month=bad").status_code == 400
    assert publisher.get("/calendar?month=1999-01").status_code == 400
    assert publisher.get("/calendar?month=2026-01").status_code == 200
    assert publisher.get("/calendar?month=2026-12").status_code == 200

    assert _act(reviewer, item, "periodic-review", reason=None).status_code == 303
    assert _act(author, item, "source-changed").status_code == 303
    assert "needs re-review" in author.get(f"/content/{item}").text
    assert "source" in reviewer.get("/review").text.lower()
    assert _act(publisher, item, "withdraw", reason="").status_code == 400
    assert _act(publisher, item, "withdraw").status_code == 303
    assert "Withdrawn" in publisher.get(f"/content/{item}").text
    assert _act(publisher, item, "recall").status_code == 303  # recall works on withdrawn content too

    logs = caplog.text
    assert "Heart health" not in logs and "Synthetic body" not in logs and "Bearer" not in logs


def test_recall_and_admin_audit(ui_factory: Callable[..., UI]) -> None:
    author, reviewer, publisher = (
        ui_factory("ann", "author"),
        ui_factory("rita", "reviewer"),
        ui_factory("pat", "publisher"),
    )
    item = _create(author)
    author.post(f"/content/{item}/submit")
    _act(reviewer, item, "approve")
    _act(publisher, item, "publish")
    assert _act(reviewer, item, "recall", reason="Synthetic safety issue").status_code == 303
    admin = ui_factory("root", "admin")
    page = admin.get("/audit")
    assert page.status_code == 200 and "content.recalled" in page.text and "verified" in page.text
    overview = admin.get("/")
    assert "Audit" in overview.text and "periodic reviews due" in overview.text


def test_separation_of_duties_shown_to_user(ui_factory: Callable[..., UI]) -> None:
    both = ui_factory("sam", "author", "reviewer")
    item = _create(both)
    both.post(f"/content/{item}/submit")
    r = _act(both, item, "approve")
    assert r.status_code == 403 and "Separation of duties" in r.text


def test_idor_and_role_negatives(ui_factory: Callable[..., UI]) -> None:
    owner, other = ui_factory("ann", "author"), ui_factory("bob", "author")
    item = _create(owner)
    assert other.get(f"/content/{item}").status_code == 404
    assert other.get(f"/content/{item}/preview").status_code == 404
    assert other.get(f"/content/{item}/edit").status_code == 404
    other.get("/content/new")
    assert other.post(f"/content/{item}/edit", {"title": "x", "body": SYNTH}).status_code == 404
    assert other.post(f"/content/{item}/submit").status_code == 404
    assert "Heart health basics" not in other.get("/content").text
    for path in ("/review", "/publish", "/audit"):
        assert other.get(path).status_code == 403, path
    assert "Review queue" not in other.get("/").text  # nav hides pages the role cannot use
    reviewer = ui_factory("rita", "reviewer")
    assert reviewer.get(f"/content/{item}").status_code == 200  # reviewers can read all items
    assert reviewer.get(f"/content/{item}/edit").status_code == 403
    assert reviewer.get("/content/new").status_code == 200  # template list is open to any role
    assert reviewer.post("/content/new", {"title": "x", "body": SYNTH}).status_code == 403
    assert ui_factory().get("/content").status_code == 303
    assert other.get("/content/0").status_code == 404
    assert other.get("/content/abc").status_code == 404
    assert other.get("/content/99999999999").status_code == 404
    assert other.post(f"/content/{item}/explode").status_code == 404


def test_csrf_origin_host_and_form_limits(ui_factory: Callable[..., UI]) -> None:
    ui = ui_factory("ann", "author")
    item = _create(ui)
    assert ui.post(f"/content/{item}/submit", {"csrf": "forged"}).status_code == 403
    assert ui.post(f"/content/{item}/submit", {"x": "1"}, csrf=False).status_code == 403
    assert ui.post(f"/content/{item}/submit", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert ui.post(f"/content/{item}/submit", headers={"Origin": "https://evil.example"}).status_code == 403
    r = ui.c.post(
        f"/content/{item}/submit",
        data={"csrf": ui.csrf},
        headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"},
        follow_redirects=False,
    )
    assert r.status_code == 303  # Chrome sends Origin: null with Referrer-Policy no-referrer
    assert ui.c.get("/", headers={"Host": "evil.example"}).status_code == 400
    assert ui.c.get("/login", headers={"Host": "evil.example"}).status_code == 400
    big = ui.c.post(
        "/content/new",
        content=b"a=" + b"x" * (kit.MAX_FORM_BYTES + 10),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Origin": BASE},
    )
    assert big.status_code == 413
    js = ui.c.post("/content/new", json={"csrf": ui.csrf}, headers={"Origin": BASE})
    assert js.status_code == 415
    assert ui.c.put("/content/new").status_code == 405


def test_validation_errors_and_xss_are_escaped(ui_factory: Callable[..., UI]) -> None:
    ui = ui_factory("ann", "author")
    ui.get("/content/new")
    r = ui.post("/content/new", {"title": "", "body": SYNTH})
    assert r.status_code == 400 and "title" in r.text
    item = _create(ui, title='<img src=x onerror="alert(1)">Synthetic')
    page = ui.get(f"/content/{item}")
    assert "<img src=x" not in page.text
    assert ui.get("/content?status=bogus").status_code == 400
    assert "draft" in ui.get("/content?status=draft").text
    assert ui.get("/calendar").status_code == 200


def test_expired_or_revoked_token_ends_session(ui_factory: Callable[..., UI]) -> None:
    ui = ui_factory("ann", "author")
    for session in _sessions(ui):
        session.credentials = {"authorization": "Bearer revoked"}
    assert ui.get("/content").headers["location"] == "/login"


def _sessions(ui: UI) -> list[kit.Session]:
    login_route = next(r for r in ui.c.app.routes if getattr(r, "path", "") == "/login")  # type: ignore[attr-defined]
    uikit: kit.UIKit = login_route.endpoint.__self__
    return list(uikit.sessions._items.values())


def test_dev_identity_login_and_production_disable(
    ui_factory: Callable[..., UI], monkeypatch: pytest.MonkeyPatch
) -> None:
    ui = ui_factory()
    assert "Development identity" in ui.get("/login").text
    r = ui.post("/login", {"mode": "dev", "user": "dana", "role": "author,reviewer"}, csrf=False)
    assert r.status_code == 303
    assert "dana" in ui.get("/").text
    monkeypatch.setenv("ALLOW_DEV_IDENTITY", "false")
    from guidopress.config import get_settings

    get_settings.cache_clear()
    off = TestClient(create_ui_app(api_app=ui.c.app), base_url=BASE)
    assert "Development identity" not in off.get("/login").text


def test_login_rate_limit_and_internal_errors(ui_factory: Callable[..., UI], monkeypatch: pytest.MonkeyPatch) -> None:
    ui = ui_factory()
    codes = [ui.post("/login", {"token": "bad"}, csrf=False).status_code for _ in range(12)]
    assert codes[-1] == 429
    signed = ui_factory("ann", "author")

    async def boom(api: kit.ApiClient, status: str | None = None) -> list[dict[str, Any]]:
        raise RuntimeError("secret detail")

    monkeypatch.setattr("guidopress.ui.app._all_content", boom)
    r = signed.get("/content")
    assert r.status_code == 500 and "secret detail" not in r.text


def test_kit_units() -> None:
    clock = [0.0]
    store = kit.SessionStore(idle=10, absolute=100, clock=lambda: clock[0])
    s = store.create(kit.UIUser("u", frozenset({"author"})), {})
    assert store.get(s.sid) is s and store.get(None) is None and store.get("x" * 200) is None
    clock[0] = 11
    assert store.get(s.sid) is None
    assert kit.unescape("&lt;b&gt;") == "<b>" and kit.unescape(None) == ""
    assert kit._detail({"detail": [{"loc": ["body", "title"], "msg": "bad"}]}) == "title: bad"
    assert kit._detail(None) == "Request failed"
    with pytest.raises(ValueError):
        kit.redirect("//evil.example")
    assert kit.redirect("/x", a=1, b=None).headers["location"] == "/x?a=1"
    user = kit.UIUser("u", frozenset({"a"}), extra=(("k", 1),))
    assert user.get("k") == 1 and user.has("a") and not user.has("b")
    with pytest.raises(kit.UIError):
        kit.require_confirmation({"confirm": "yes", "reason": "x" * 501})


def test_cli_refuses_non_loopback_and_runs_on_localhost(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    from guidopress.ui import __main__ as cli

    assert cli.main(["--host", "0.0.0.0"]) == 2  # noqa: S104 - asserting the refusal
    assert cli.main(["--host", "10.0.0.5", "--behind-tls-proxy"]) == 2
    assert cli._loopback("127.0.0.2") and not cli._loopback("example.org")
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: calls.append(kw))
    assert cli.main([]) == 0 and calls[0]["host"] == "127.0.0.1"
    assert cli.main(["--host", "10.0.0.5", "--behind-tls-proxy", "--allowed-host", "ui.example"]) == 0
