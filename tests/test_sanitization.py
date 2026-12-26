from __future__ import annotations

import pytest

from guidopress.sanitize import clean_html, escape_like, is_valid_slug, plain_text, slugify
from tests.helpers import create


@pytest.mark.parametrize(
    ("dirty", "forbidden"),
    [
        ("<script>alert(1)</script><p>ok</p>", "<script"),
        ('<img src=x onerror="alert(1)">', "onerror"),
        ('<a href="javascript:alert(1)">x</a>', "javascript:"),
        ('<p style="background:url(x)">s</p>', "style"),
        ("<iframe src='https://evil'></iframe>", "<iframe"),
        ("<svg><animate onbegin=alert(1)></svg>", "onbegin"),
        ('<a href="data:text/html;base64,PHNjcmlwdD4=">x</a>', "data:"),
        ("<!-- secret --><p>x</p>", "secret"),
        ("<form action=/x><input></form>", "<form"),
    ],
)
def test_clean_html_strips_dangerous(dirty, forbidden):  # type: ignore[no-untyped-def]
    assert forbidden not in clean_html(dirty)


def test_clean_html_keeps_safe_and_hardens_links():  # type: ignore[no-untyped-def]
    out = clean_html('<h2>Title</h2><p><strong>Bold</strong> <a href="https://nhs.example/x">link</a></p>')
    assert "<h2>Title</h2>" in out and "<strong>Bold</strong>" in out
    assert 'rel="noopener noreferrer nofollow"' in out


def test_plain_text():  # type: ignore[no-untyped-def]
    assert plain_text("  <b>Hello</b>\x00  world ") == "Hello world"
    assert plain_text("Fish &amp; chips") == "Fish & chips"
    assert "<" not in plain_text("&lt;script&gt;alert(1)&lt;/script&gt;")


def test_slugify_and_validation():  # type: ignore[no-untyped-def]
    assert slugify("  Ünïcödé -- Tëxt__42 ") == "unicode-text-42"
    assert slugify("x" * 300) == "x" * 180
    assert is_valid_slug("ok-slug-1") and not is_valid_slug("Bad") and not is_valid_slug("a")


def test_escape_like():  # type: ignore[no-untyped-def]
    assert escape_like(r"50%_\x") == r"50\%\_\\x"


def test_api_sanitizes_body_and_title(client, as_user):  # type: ignore[no-untyped-def]
    a = as_user("alice", "author")
    item = create(
        client,
        a,
        title="<b>Heart</b> health",
        body="<p>Hi</p><script>alert(1)</script>",
        topic="<i>cardio</i>",
        audience=["<b>patient</b>", "patient", "carer"],
        metadata={"level": "<b>plain</b>", "n": 3, "ok": True, "none": None},
    )
    rev = item["revision"]
    assert rev["title"] == "Heart health" and rev["body"] == "<p>Hi</p>"
    assert item["topic"] == "cardio" and item["audience"] == ["patient", "carer"]
    assert rev["metadata_json"] == {"level": "plain", "n": 3, "ok": True, "none": None}


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "", "body": "x"},
        {"title": "x" * 241, "body": "x"},
        {"title": "<b></b>", "body": "x"},
        {"title": "t", "body": "<script>only</script>"},
        {"title": "t", "body": "x" * 200_001},
        {"title": "t", "body": "x", "metadata": {"nested": {"a": 1}}},
        {"title": "t", "body": "x", "metadata": {"bad key!": 1}},
        {"title": "t", "body": "x", "metadata": {f"k{i}": i for i in range(33)}},
        {"title": "t", "body": "x", "metadata": {"k": "v" * 1001}},
        {"title": "t", "body": "x", "audience": ["a"] * 21},
        {"title": "t", "body": "x", "audience": [""]},
        {"title": "t", "body": "x", "unexpected": 1},
        {"title": "t", "body": "x", "template_id": 0},
    ],
)
def test_api_rejects_invalid_input(client, as_user, payload):  # type: ignore[no-untyped-def]
    r = client.post("/api/content", headers=as_user("alice", "author"), json=payload)
    assert r.status_code == 422


def test_validation_errors_do_not_echo_input(client, as_user):  # type: ignore[no-untyped-def]
    r = client.post(
        "/api/content", headers=as_user("alice", "author"), json={"title": "SECRET-PHI-MARKER" * 20, "body": "x"}
    )
    assert r.status_code == 422 and "SECRET-PHI-MARKER" not in r.text


def test_reason_validation(client, as_user):  # type: ignore[no-untyped-def]
    a, r = as_user("alice", "author"), as_user("bob", "reviewer")
    iid = create(client, a)["id"]
    client.post(f"/api/content/{iid}/submit", headers=a)
    assert client.post(f"/api/content/{iid}/reject", headers=r, json={"reason": ""}).status_code == 422
    assert client.post(f"/api/content/{iid}/reject", headers=r, json={"reason": "<b></b>"}).status_code == 422
    assert client.post(f"/api/content/{iid}/reject", headers=r).status_code == 422
