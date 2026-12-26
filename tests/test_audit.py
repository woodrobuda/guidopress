from __future__ import annotations

import pytest
from sqlalchemy import text

from guidopress.models import AuditEvent, ContentRevision, ImmutableRecordError
from tests.helpers import create, to_state


@pytest.fixture
def populated(client, as_user):  # type: ignore[no-untyped-def]
    a, r, p = as_user("alice", "author"), as_user("bob", "reviewer"), as_user("carol", "publisher")
    iid = create(client, a)["id"]
    to_state(client, iid, a, r, p)
    client.post(f"/api/content/{iid}/withdraw", headers=p, json={"reason": "outdated"})
    return client, as_user("root", "admin")


def _session():  # type: ignore[no-untyped-def]
    from guidopress.db import get_sessionmaker

    return get_sessionmaker()()


def test_audit_events_recorded_and_chained(populated):  # type: ignore[no-untyped-def]
    client, admin = populated
    page = client.get("/api/audit", headers=admin).json()
    actions = [e["action"] for e in reversed(page["items"])]
    assert actions == [
        "content.created",
        "content.submitted",
        "content.approved",
        "content.published",
        "content.withdrawn",
    ]
    items = list(reversed(page["items"]))
    assert items[0]["prev_hash"] == "0" * 64
    assert all(items[i]["prev_hash"] == items[i - 1]["hash"] for i in range(1, len(items)))
    assert client.get("/api/audit/verify", headers=admin).json() == {
        "valid": True,
        "events_checked": 5,
        "first_invalid_seq": None,
    }
    assert client.get("/api/audit?limit=2&offset=1", headers=admin).json()["items"][0]["seq"] == 4


def test_audit_never_contains_body(populated):  # type: ignore[no-untyped-def]
    client, admin = populated
    assert "Synthetic educational content" not in client.get("/api/audit", headers=admin).text


def test_tampering_detected(populated):  # type: ignore[no-untyped-def]
    client, admin = populated
    with _session() as db:  # bypass ORM guards with raw SQL, as an attacker with DB access might
        db.execute(text("UPDATE audit_events SET actor_id='mallory' WHERE seq=3"))
        db.commit()
    v = client.get("/api/audit/verify", headers=admin).json()
    assert v["valid"] is False and v["first_invalid_seq"] == 3


def test_deletion_detected(populated):  # type: ignore[no-untyped-def]
    client, admin = populated
    with _session() as db:
        db.execute(text("DELETE FROM audit_events WHERE seq=2"))
        db.commit()
    v = client.get("/api/audit/verify", headers=admin).json()
    assert v["valid"] is False and v["first_invalid_seq"] == 3


def test_tail_truncation_detected(populated):  # type: ignore[no-untyped-def]
    client, admin = populated
    with _session() as db:
        db.execute(text("DELETE FROM audit_events WHERE seq=5"))
        db.commit()
    assert client.get("/api/audit/verify", headers=admin).json()["valid"] is False


def test_orm_blocks_update_and_delete_of_immutable_rows(populated):  # type: ignore[no-untyped-def]
    with _session() as db:
        ev = db.query(AuditEvent).first()
        ev.action = "forged"
        with pytest.raises(ImmutableRecordError):
            db.commit()
        db.rollback()
        rev = db.query(ContentRevision).first()
        rev.body = "changed"
        with pytest.raises(ImmutableRecordError):
            db.flush()
        db.rollback()
        db.delete(db.query(ContentRevision).first())
        with pytest.raises(ImmutableRecordError):
            db.flush()


def test_template_creation_audited(client, as_user):  # type: ignore[no-untyped-def]
    admin = as_user("root", "admin")
    client.post("/api/templates", headers=admin, json={"name": "Leaflet"})
    items = client.get("/api/audit", headers=admin).json()["items"]
    assert items[0]["action"] == "template.created" and items[0]["object_type"] == "template"


def test_empty_chain_valid(client, as_user):  # type: ignore[no-untyped-def]
    assert client.get("/api/audit/verify", headers=as_user("root", "admin")).json()["valid"] is True
