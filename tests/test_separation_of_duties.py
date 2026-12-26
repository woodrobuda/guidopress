from __future__ import annotations

from tests.helpers import create, to_state


def test_admin_cannot_approve_own_content(client, as_user):  # type: ignore[no-untyped-def]
    admin = as_user("root", "admin")
    iid = create(client, admin)["id"]
    client.post(f"/api/content/{iid}/submit", headers=admin)
    r = client.post(f"/api/content/{iid}/approve", headers=admin)
    assert r.status_code == 403 and "Separation of duties" in r.json()["detail"]
    assert client.post(f"/api/content/{iid}/reject", headers=admin, json={"reason": "x"}).status_code == 403


def test_co_author_revision_blocks_approval(client, as_user):  # type: ignore[no-untyped-def]
    alice, admin = as_user("alice", "author"), as_user("root", "admin")
    iid = create(client, alice)["id"]
    client.put(f"/api/content/{iid}", headers=admin, json={"title": "t", "body": "admin edit"})
    client.post(f"/api/content/{iid}/submit", headers=alice)
    assert client.post(f"/api/content/{iid}/approve", headers=admin).status_code == 403


def test_submitter_cannot_approve(client, as_user):  # type: ignore[no-untyped-def]
    alice, admin, other_admin = as_user("alice", "author"), as_user("root", "admin"), as_user("ops", "admin")
    iid = create(client, alice)["id"]
    client.post(f"/api/content/{iid}/submit", headers=admin)
    assert client.post(f"/api/content/{iid}/approve", headers=admin).status_code == 403
    assert client.post(f"/api/content/{iid}/approve", headers=other_admin).status_code == 200


def test_reviewer_cannot_publish_what_they_approved(client, as_user):  # type: ignore[no-untyped-def]
    alice, both = as_user("alice", "author"), as_user("bob", "reviewer", "publisher")
    iid = create(client, alice)["id"]
    to_state(client, iid, alice, both)
    r = client.post(f"/api/content/{iid}/publish", headers=both)
    assert r.status_code == 403
    assert client.post(f"/api/content/{iid}/publish", headers=as_user("carol", "publisher")).status_code == 200


def test_reviewer_publish_rule_configurable(app_factory, as_user):  # type: ignore[no-untyped-def]
    with app_factory(SOD_REVIEWER_CANNOT_PUBLISH="false") as c:
        alice, both = as_user("alice", "author"), as_user("bob", "reviewer", "publisher")
        iid = create(c, alice)["id"]
        to_state(c, iid, alice, both)
        assert c.post(f"/api/content/{iid}/publish", headers=both).status_code == 200


def test_author_cannot_publish_own(client, as_user):  # type: ignore[no-untyped-def]
    ap = as_user("alice", "author", "publisher")
    iid = create(client, ap)["id"]
    to_state(client, iid, ap, as_user("bob", "reviewer"))
    assert client.post(f"/api/content/{iid}/publish", headers=ap).status_code == 403


def test_author_publish_rule_configurable(app_factory, as_user):  # type: ignore[no-untyped-def]
    with app_factory(SOD_AUTHOR_CANNOT_PUBLISH="false") as c:
        ap = as_user("alice", "author", "publisher")
        iid = create(c, ap)["id"]
        to_state(c, iid, ap, as_user("bob", "reviewer"), ap)


def test_submitter_cannot_reject(client, as_user):  # type: ignore[no-untyped-def]
    alice, admin, other_admin = as_user("alice", "author"), as_user("root", "admin"), as_user("ops", "admin")
    iid = create(client, alice)["id"]
    client.post(f"/api/content/{iid}/submit", headers=admin)
    r = client.post(f"/api/content/{iid}/reject", headers=admin, json={"reason": "x"})
    assert r.status_code == 403 and "submitter cannot review" in r.json()["detail"]
    r = client.post(f"/api/content/{iid}/reject", headers=other_admin, json={"reason": "x"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"


def test_approved_content_cannot_be_edited(client, as_user):  # type: ignore[no-untyped-def]
    alice, bob = as_user("alice", "author"), as_user("bob", "reviewer")
    iid = create(client, alice)["id"]
    to_state(client, iid, alice, bob)
    r = client.put(f"/api/content/{iid}", headers=alice, json={"title": "t", "body": "sneaky edit"})
    assert r.status_code == 409
    item = client.get(f"/api/content/{iid}", headers=alice).json()
    assert item["status"] == "approved" and item["approved_revision"] == item["current_revision"] == 1


def test_edit_after_return_to_draft_clears_approval(client, as_user):  # type: ignore[no-untyped-def]
    alice, bob, carol = as_user("alice", "author"), as_user("bob", "reviewer"), as_user("carol", "publisher")
    iid = create(client, alice)["id"]
    to_state(client, iid, alice, bob, carol)
    assert client.post(f"/api/content/{iid}/withdraw", headers=carol, json={"reason": "update"}).status_code == 200
    r = client.put(f"/api/content/{iid}", headers=alice, json={"title": "t", "body": "revised"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "draft" and data["current_revision"] == 2
    assert data["approved_revision"] is None
    assert data.get("approved_by") is None and data.get("approved_at") is None
    # must be re-reviewed: cannot publish straight from draft
    assert client.post(f"/api/content/{iid}/publish", headers=carol).status_code == 409


def test_publish_refuses_revision_mismatch(client, as_user):  # type: ignore[no-untyped-def]
    from guidopress.db import get_sessionmaker
    from guidopress.models import ContentItem

    alice, bob, carol = as_user("alice", "author"), as_user("bob", "reviewer"), as_user("carol", "publisher")
    iid = create(client, alice)["id"]
    to_state(client, iid, alice, bob)
    with get_sessionmaker()() as db:
        item = db.get(ContentItem, iid)
        assert item is not None
        item.current_revision += 1  # simulate approval no longer matching current content
        db.commit()
    r = client.post(f"/api/content/{iid}/publish", headers=carol)
    assert r.status_code == 409 and "Approved revision" in r.json()["detail"]


def test_random_transitions_never_self_approve(client, as_user):  # type: ignore[no-untyped-def]
    import random

    rng = random.Random(20261101)
    actor = as_user("alice", "author", "reviewer", "publisher")
    iid = create(client, actor)["id"]
    for i in range(60):
        action = rng.choice(["edit", "submit", "approve", "reject", "publish", "withdraw"])
        if action == "edit":
            client.put(f"/api/content/{iid}", headers=actor, json={"title": "t", "body": f"body {i}"})
        else:
            body = {"reason": "x"} if action in ("reject", "withdraw") else None
            r = client.post(f"/api/content/{iid}/{action}", headers=actor, json=body)
            if action in ("approve", "reject"):
                assert r.status_code in (403, 409)
        item = client.get(f"/api/content/{iid}", headers=actor).json()
        assert item["status"] not in ("approved", "published")
        assert item["approved_revision"] is None
