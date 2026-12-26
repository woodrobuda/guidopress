"""Role and ownership enforcement."""

from __future__ import annotations

from tests.helpers import create, to_state


def test_roles_required_for_actions(client, as_user):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = as_user("alice", "author"), as_user("bob", "reviewer"), as_user("carol", "publisher")
    nobody = as_user("zed")  # authenticated, no roles
    assert (
        client.post("/api/content", headers=reviewer, json={"slug": "ab", "title": "t", "body": "b"}).status_code == 403
    )
    assert client.get("/api/content", headers=nobody).status_code == 403
    assert client.get("/api/templates", headers=nobody).status_code == 403
    iid = create(client, author)["id"]
    client.post(f"/api/content/{iid}/submit", headers=author)
    assert client.post(f"/api/content/{iid}/approve", headers=publisher).status_code == 403
    assert client.post(f"/api/content/{iid}/reject", headers=author, json={"reason": "x"}).status_code == 403
    client.post(f"/api/content/{iid}/approve", headers=reviewer)
    assert client.post(f"/api/content/{iid}/publish", headers=reviewer).status_code == 403
    assert client.post(f"/api/content/{iid}/publish", headers=author).status_code == 403
    assert client.get("/api/audit", headers=publisher).status_code == 403


def test_author_isolation(client, as_user):  # type: ignore[no-untyped-def]
    alice, mallory = as_user("alice", "author"), as_user("mallory", "author")
    iid = create(client, alice)["id"]
    # Other authors cannot see, edit or submit (404 to avoid existence disclosure)
    assert client.get(f"/api/content/{iid}", headers=mallory).status_code == 404
    assert client.get(f"/api/content/{iid}/revisions", headers=mallory).status_code == 404
    assert client.put(f"/api/content/{iid}", headers=mallory, json={"title": "x", "body": "y"}).status_code == 404
    assert client.post(f"/api/content/{iid}/submit", headers=mallory).status_code == 404
    assert client.get("/api/content", headers=mallory).json()["total"] == 0
    assert client.get("/api/content", headers=alice).json()["total"] == 1


def test_reviewer_author_can_see_but_not_edit_others(client, as_user):  # type: ignore[no-untyped-def]
    alice, rev_author = as_user("alice", "author"), as_user("ralph", "author", "reviewer")
    iid = create(client, alice)["id"]
    assert client.get(f"/api/content/{iid}", headers=rev_author).status_code == 200
    assert client.put(f"/api/content/{iid}", headers=rev_author, json={"title": "x", "body": "y"}).status_code == 403
    assert client.post(f"/api/content/{iid}/submit", headers=rev_author).status_code == 403


def test_admin_can_edit_and_submit_for_owner(client, as_user):  # type: ignore[no-untyped-def]
    alice, admin = as_user("alice", "author"), as_user("root", "admin")
    iid = create(client, alice)["id"]
    r = client.put(f"/api/content/{iid}", headers=admin, json={"title": "fixed", "body": "fixed body"})
    assert r.status_code == 200 and r.json()["revision"]["created_by"] == "root"
    assert client.post(f"/api/content/{iid}/submit", headers=admin).status_code == 200


def test_missing_item_404(client, as_user):  # type: ignore[no-untyped-def]
    a = as_user("alice", "author")
    assert client.get("/api/content/999", headers=a).status_code == 404
    assert client.get("/api/content/0", headers=a).status_code == 422


def test_public_endpoints_need_no_auth_and_hide_drafts(client, as_user):  # type: ignore[no-untyped-def]
    a, r, p = as_user("alice", "author"), as_user("bob", "reviewer"), as_user("carol", "publisher")
    iid = create(client, a)["id"]
    to_state(client, iid, a, r)
    assert client.get("/api/public/content").json()["total"] == 0
    client.post(f"/api/content/{iid}/publish", headers=p)
    assert client.get("/api/public/content").json()["total"] == 1
