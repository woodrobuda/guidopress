from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

SYNTH = "Synthetic educational content for testing only."


def create(client: TestClient, h: dict[str, str], slug: str = "heart-health-basics", **extra: Any) -> dict[str, Any]:
    body = {"slug": slug, "title": extra.pop("title", "Heart health basics"), "body": extra.pop("body", SYNTH)}
    body.update(extra)
    r = client.post("/api/content", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def to_state(
    client: TestClient,
    item_id: int,
    author: dict[str, str],
    reviewer: dict[str, str] | None = None,
    publisher: dict[str, str] | None = None,
) -> None:
    assert client.post(f"/api/content/{item_id}/submit", headers=author).status_code == 200
    if reviewer:
        r = client.post(f"/api/content/{item_id}/approve", headers=reviewer)
        assert r.status_code == 200, r.text
    if publisher:
        r = client.post(f"/api/content/{item_id}/publish", headers=publisher)
        assert r.status_code == 200, r.text
