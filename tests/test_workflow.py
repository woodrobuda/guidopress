"""Original starter scenarios (adapted to verified JWT identity) plus full transition coverage."""

from __future__ import annotations

import pytest

from tests.helpers import create, to_state


@pytest.fixture
def people(as_user):  # type: ignore[no-untyped-def]
    return as_user("alice", "author"), as_user("bob", "reviewer"), as_user("carol", "publisher")


def test_full_author_review_publish_workflow(client, people):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    item = create(client, author, topic="wellness", audience=["patient"], metadata={"reading_level": "plain"})
    to_state(client, item["id"], author, reviewer, publisher)
    result = client.get("/api/public/content/heart-health-basics")
    assert result.status_code == 200
    data = result.json()
    assert data["revision"] == 1 and data["topic"] == "wellness" and data["published_at"].endswith(("Z", "+00:00"))


def test_author_cannot_approve_own_content(client, as_user):  # type: ignore[no-untyped-def]
    author = as_user("alice", "author")
    item = create(client, author, "sleep-basics")
    client.post(f"/api/content/{item['id']}/submit", headers=author)
    assert client.post(f"/api/content/{item['id']}/approve", headers=author).status_code == 403


def test_unpublished_content_is_not_public(client, as_user):  # type: ignore[no-untyped-def]
    create(client, as_user("alice", "author"), "draft-only")
    assert client.get("/api/public/content/draft-only").status_code == 404


def test_published_content_update_keeps_prior_version_live(client, people):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    iid = create(client, author, "nutrition")["id"]
    to_state(client, iid, author, reviewer, publisher)
    upd = {"title": "Nutrition updated", "body": "Version two"}
    edit = client.put(f"/api/content/{iid}", headers=author, json=upd)
    assert edit.status_code == 200, edit.text
    assert edit.json()["current_revision"] == 2 and edit.json()["status"] == "draft" and edit.json()["is_live"]
    # Patients keep the approved revision until the update is approved and published.
    assert client.get("/api/public/content/nutrition").json()["revision"] == 1
    to_state(client, iid, author, reviewer)
    assert client.get("/api/public/content/nutrition").json()["revision"] == 1
    assert client.post(f"/api/content/{iid}/publish", headers=publisher).status_code == 200
    assert client.get("/api/public/content/nutrition").json()["revision"] == 2
    assert client.post(f"/api/content/{iid}/withdraw", headers=publisher, json={"reason": "review"}).status_code == 200
    assert client.get("/api/public/content/nutrition").status_code == 404
    assert client.post(f"/api/content/{iid}/submit", headers=author).status_code == 409
    assert client.put(f"/api/content/{iid}", headers=author, json={"title": "T", "body": "B2"}).status_code == 200
    assert client.post(f"/api/content/{iid}/submit", headers=author).status_code == 200


@pytest.mark.parametrize(
    ("setup", "action", "role"),
    [
        ("draft", "approve", "reviewer"),
        ("draft", "reject", "reviewer"),
        ("draft", "publish", "publisher"),
        ("draft", "withdraw", "publisher"),
        ("in_review", "submit", "author"),
        ("in_review", "publish", "publisher"),
        ("approved", "approve", "reviewer"),
        ("approved", "submit", "author"),
        ("approved", "withdraw", "publisher"),
        ("published", "publish", "publisher"),
        ("published", "submit", "author"),
        ("published", "approve", "reviewer"),
    ],
)
def test_invalid_transitions_rejected(client, people, setup, action, role):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    who = {"author": author, "reviewer": reviewer, "publisher": publisher}[role]
    iid = create(client, author)["id"]
    if setup != "draft":
        to_state(
            client,
            iid,
            author,
            reviewer if setup in ("approved", "published") else None,
            publisher if setup == "published" else None,
        )
    body = {"reason": "x"} if action in ("reject", "withdraw") else None
    r = client.post(f"/api/content/{iid}/{action}", headers=who, json=body)
    assert r.status_code == 409, r.text


def test_cannot_edit_in_review_or_approved(client, people):  # type: ignore[no-untyped-def]
    author, reviewer, _ = people
    iid = create(client, author)["id"]
    client.post(f"/api/content/{iid}/submit", headers=author)
    upd = {"title": "x", "body": "y"}
    assert client.put(f"/api/content/{iid}", headers=author, json=upd).status_code == 409
    client.post(f"/api/content/{iid}/approve", headers=reviewer)
    assert client.put(f"/api/content/{iid}", headers=author, json=upd).status_code == 409


def test_revisions_history_is_preserved(client, people):  # type: ignore[no-untyped-def]
    author, _, _ = people
    iid = create(client, author, body="v1")["id"]
    client.put(f"/api/content/{iid}", headers=author, json={"title": "t2", "body": "v2"})
    revs = client.get(f"/api/content/{iid}/revisions", headers=author).json()
    assert [r["body"] for r in revs] == ["v1", "v2"]
    assert all(r["created_at"].endswith(("Z", "+00:00")) for r in revs)


def test_slug_conflict_and_autogeneration(client, as_user):  # type: ignore[no-untyped-def]
    a = as_user("alice", "author")
    create(client, a, "dup")
    r = client.post("/api/content", headers=a, json={"slug": "dup", "title": "x", "body": "y"})
    assert r.status_code == 409
    r = client.post("/api/content", headers=a, json={"title": "Café  & Côte: Hydration!", "body": "y"})
    assert r.status_code == 201 and r.json()["slug"] == "cafe-cote-hydration"
    r = client.post("/api/content", headers=a, json={"title": "!!!", "body": "y"})
    assert r.status_code == 422
    for bad in ("UPPER", "a", "trailing-", "double--dash", "sp ace", "../etc"):
        assert client.post("/api/content", headers=a, json={"slug": bad, "title": "x", "body": "y"}).status_code == 422


def test_public_slug_path_validated(client):  # type: ignore[no-untyped-def]
    assert client.get("/api/public/content/NOT_A_SLUG").status_code == 422


def test_search_pagination_and_wildcards(client, people):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    for i in range(5):
        iid = create(
            client,
            author,
            f"item-{i}",
            title=f"Item {i}",
            body=f"Body {i} 100% hydration_tips",
            topic="hydration" if i % 2 else "sleep",
        )["id"]
        to_state(client, iid, author, reviewer, publisher)
    iid = create(client, author, "plain", title="Plain", body="nothing special")["id"]
    to_state(client, iid, author, reviewer, publisher)
    create(client, author, "unpublished", title="Item draft", body="100% draft")

    page = client.get("/api/public/content?limit=2&offset=0").json()
    assert page["total"] == 6 and len(page["items"]) == 2
    assert client.get("/api/public/content?q=100%25").json()["total"] == 5  # literal %, not wildcard
    assert client.get("/api/public/content?q=_").json()["total"] == 5  # literal _
    assert client.get("/api/public/content?q=%25%25").json()["total"] == 0
    assert client.get("/api/public/content?topic=hydration").json()["total"] == 2
    assert client.get("/api/public/content?q=item&topic=sleep").json()["total"] == 3
    assert client.get("/api/public/content?limit=101").status_code == 422
    assert client.get("/api/public/content?q=" + "x" * 101).status_code == 422


def test_search_only_matches_published_revision(client, people):  # type: ignore[no-untyped-def]
    author, reviewer, publisher = people
    iid = create(client, author, "rev-search", body="original words")["id"]
    to_state(client, iid, author, reviewer, publisher)
    client.post(f"/api/content/{iid}/withdraw", headers=publisher, json={"reason": "update"})
    client.put(f"/api/content/{iid}", headers=author, json={"title": "t", "body": "secret-draft words"})
    assert client.get("/api/public/content?q=secret-draft").json()["total"] == 0


def test_list_content_pagination_and_filter(client, people):  # type: ignore[no-untyped-def]
    author, reviewer, _ = people
    for i in range(3):
        create(client, author, f"x-{i}")
    iid = create(client, author, "x-9")["id"]
    client.post(f"/api/content/{iid}/submit", headers=author)
    r = client.get("/api/content?limit=2", headers=author).json()
    assert r["total"] == 4 and len(r["items"]) == 2
    assert client.get("/api/content?status=in_review", headers=reviewer).json()["total"] == 1
    assert client.get("/api/content?status=bogus", headers=reviewer).status_code == 422


def test_template_validation_on_create(client, as_user):  # type: ignore[no-untyped-def]
    admin, author = as_user("root", "admin"), as_user("alice", "author")
    t = client.post("/api/templates", headers=admin, json={"name": "Leaflet", "metadata_schema": {"level": "plain"}})
    assert t.status_code == 201
    assert client.post("/api/templates", headers=admin, json={"name": "Leaflet"}).status_code == 409
    assert client.get("/api/templates", headers=author).json()[0]["name"] == "Leaflet"
    create(client, author, "with-template", template_id=t.json()["id"])
    r = client.post(
        "/api/content", headers=author, json={"slug": "bad-t", "title": "x", "body": "y", "template_id": 999}
    )
    assert r.status_code == 422
    assert client.post("/api/templates", headers=author, json={"name": "Nope"}).status_code == 403


def test_health_and_ready(client):  # type: ignore[no-untyped-def]
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").json() == {"status": "ready"}
