"""Live-version updates, safety recalls, review cycle and re-review on source change."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.helpers import create, to_state


@pytest.fixture
def people(as_user):  # type: ignore[no-untyped-def]
    return as_user("alice", "author"), as_user("bob", "reviewer"), as_user("carol", "publisher")


def _actions(client, admin):  # type: ignore[no-untyped-def]
    return [e["action"] for e in client.get("/api/audit?limit=100", headers=admin).json()["items"]]


def _details(client, admin, action):  # type: ignore[no-untyped-def]
    return [
        e["details"] for e in client.get("/api/audit?limit=100", headers=admin).json()["items"] if e["action"] == action
    ]


def test_publish_sets_review_cycle_and_logs_roles(client, people, as_user):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    iid = create(client, author, "sleep")["id"]
    to_state(client, iid, author, reviewer, publisher)
    item = client.get(f"/api/content/{iid}", headers=reviewer).json()
    assert item["is_live"] and not item["needs_rereview"]
    due = datetime.fromisoformat(item["review_due_at"])
    assert timedelta(days=360) < due - datetime.now(UTC) < timedelta(days=370)
    assert item["last_reviewed_at"] is not None
    assert client.get("/api/public/content/sleep").json()["last_reviewed_at"] is not None
    admin = as_user("root", "admin")
    assert _details(client, admin, "content.approved")[0]["roles"] == ["reviewer"]
    pub = _details(client, admin, "content.published")[0]
    assert pub["approved_by"] == "bob" and pub["roles"] == ["publisher"]


def test_review_cycle_is_configurable(app_factory, as_user):  # type: ignore[no-untyped-def]
    with app_factory(review_cycle_months="3") as c:
        a, r, p = as_user("alice", "author"), as_user("bob", "reviewer"), as_user("carol", "publisher")
        iid = create(c, a, "short-cycle")["id"]
        to_state(c, iid, a, r, p)
        due = datetime.fromisoformat(c.get(f"/api/content/{iid}", headers=r).json()["review_due_at"])
        assert timedelta(days=85) < due - datetime.now(UTC) < timedelta(days=95)


def test_safety_recall_hides_immediately_and_is_published(client, people, as_user):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    iid = create(client, author, "dosing-chart")["id"]
    to_state(client, iid, author, reviewer, publisher)
    # An update is in progress; recall must still hide the live revision.
    client.put(f"/api/content/{iid}", headers=author, json={"title": "t", "body": "v2 draft"})
    assert client.post(f"/api/content/{iid}/recall", headers=author, json={"reason": "x"}).status_code == 403
    before = datetime.now(UTC) - timedelta(seconds=5)
    r = client.post(f"/api/content/{iid}/recall", headers=reviewer, json={"reason": "Incorrect interval in table"})
    assert r.status_code == 200 and r.json()["is_live"] is False
    assert client.get("/api/public/content/dosing-chart").status_code == 404
    assert client.get("/api/public/content?q=Synthetic").json()["total"] == 0
    feed = client.get("/api/public/recalls").json()
    assert feed == [
        {
            "slug": "dosing-chart",
            "revision": 1,
            "reason": "Incorrect interval in table",
            "recalled_at": feed[0]["recalled_at"],
        }
    ]
    assert len(client.get("/api/public/recalls", params={"since": before.isoformat()}).json()) == 1
    later = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
    assert client.get("/api/public/recalls", params={"since": later}).json() == []
    assert client.get("/api/public/recalls", params={"since": "2026-01-01T00:00:00"}).status_code == 422
    assert "content.recalled" in _actions(client, as_user("root", "admin"))


def test_recall_requires_published_and_records_are_immutable(client, people):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    iid = create(client, author, "never-published")["id"]
    assert client.post(f"/api/content/{iid}/recall", headers=publisher, json={"reason": "x"}).status_code == 409
    to_state(client, iid, author, reviewer, publisher)
    assert client.post(f"/api/content/{iid}/recall", headers=publisher, json={"reason": "safety"}).status_code == 200
    item = client.get(f"/api/content/{iid}", headers=reviewer).json()
    assert item["status"] == "withdrawn"

    from guidopress.db import get_sessionmaker
    from guidopress.models import ContentRecall, ImmutableRecordError

    with get_sessionmaker()() as db:
        rec = db.query(ContentRecall).one()
        rec.reason = "edited"
        with pytest.raises(ImmutableRecordError):
            db.commit()


def test_withdraw_requires_live_content(client, people):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    iid = create(client, author, "w-item")["id"]
    to_state(client, iid, author, reviewer, publisher)
    client.put(f"/api/content/{iid}", headers=author, json={"title": "t", "body": "v2"})
    r = client.post(f"/api/content/{iid}/withdraw", headers=publisher, json={"reason": "stop"})
    assert r.status_code == 200 and r.json()["status"] == "draft" and r.json()["is_live"] is False
    assert client.post(f"/api/content/{iid}/withdraw", headers=publisher, json={"reason": "again"}).status_code == 409


def test_source_change_flags_rereview_and_periodic_review_clears(client, people, as_user):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    iid = create(client, author, "bp")["id"]
    to_state(client, iid, author, reviewer, publisher)
    assert client.get("/api/review-queue", headers=reviewer).json() == []
    r = client.post(f"/api/content/{iid}/source-changed", headers=author, json={"reason": "Guideline updated"})
    assert r.status_code == 200 and r.json()["needs_rereview"]
    q = client.get("/api/review-queue", headers=reviewer).json()
    assert [(x["slug"], x["needs_rereview"], x["rereview_reason"], x["overdue"]) for x in q] == [
        ("bp", True, "Guideline updated", False)
    ]
    assert client.get("/api/public/content/bp").status_code == 200  # stays live while re-reviewed
    assert client.get("/api/review-queue", headers=author).status_code == 403
    # The author cannot attest the review of their own content.
    dual = as_user("alice", "author", "reviewer")
    assert client.post(f"/api/content/{iid}/periodic-review", headers=dual).status_code == 403
    r = client.post(f"/api/content/{iid}/periodic-review", headers=reviewer)
    assert r.status_code == 200 and not r.json()["needs_rereview"]
    assert client.get("/api/review-queue", headers=reviewer).json() == []
    assert _details(client, as_user("root", "admin"), "content.periodic_review")[0]["roles"] == ["reviewer"]
    stranger = as_user("zed", "author")
    assert client.post(f"/api/content/{iid}/source-changed", headers=stranger, json={"reason": "x"}).status_code == 404


def test_overdue_review_enters_queue(client, people):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    iid = create(client, author, "old")["id"]
    to_state(client, iid, author, reviewer, publisher)
    from guidopress.db import get_sessionmaker
    from guidopress.models import ContentItem

    with get_sessionmaker()() as db:
        item = db.get(ContentItem, iid)
        assert item is not None
        item.review_due_at = datetime.now(UTC) - timedelta(days=1)
        db.commit()
    q = client.get("/api/review-queue", headers=reviewer).json()
    assert q[0]["overdue"] is True and q[0]["needs_rereview"] is False


def test_periodic_review_needs_live_content(client, people):  # type: ignore[no-untyped-def]
    author, _, _ = people
    iid = create(client, author, "draft-x")["id"]
    assert client.post(f"/api/content/{iid}/periodic-review", headers=people[1]).status_code == 409
