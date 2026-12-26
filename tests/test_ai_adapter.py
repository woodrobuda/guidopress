# Copyright 2026 Roy Woods
"""Guidopress AI adapter: read-only sessions, OIDC token reuse, role mapping. Synthetic data only."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.testclient import TestClient as StarletteClient

from guidopress.ai.__main__ import main as ai_main
from guidopress.ai.adapter import GuidopressTools, build, readonly_engine
from guidopress.ai.killswitch import EXIT_DISABLED, AIDisabledError
from guidopress.ai.tools import Principal, ToolError
from guidopress.ai.web import create_app
from tests.conftest import bearer
from tests.helpers import create, to_state

ANALYST = Principal("analyst-1", "analyst", "test")
VIEWER = Principal("viewer-1", "viewer", "test")
Headers = Callable[..., dict[str, str]]


@pytest.fixture(autouse=True)
def _ai_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests exercise the enabled layer; the disabled default is tested below and in test_ai_kill_switch.py."""
    monkeypatch.setenv("REPO_AI_ENABLED", "1")
    monkeypatch.delenv("REPO_AI_DISABLED", raising=False)


@pytest.fixture
def seeded(client: TestClient, as_user: Headers, tmp_path: Path) -> dict[str, Any]:
    author, reviewer, publisher = as_user("ann", "author"), as_user("rev", "reviewer"), as_user("pub", "publisher")
    live = create(client, author, slug="heart-health-basics", topic="cardiology", body="Walk daily. " * 5)
    to_state(client, live["id"], author, reviewer, publisher)
    gone = create(client, author, slug="old-advice", topic="cardiology")
    to_state(client, gone["id"], author, reviewer, publisher)
    r = client.post(f"/api/content/{gone['id']}/recall", headers=reviewer, json={"reason": "Outdated dosage table"})
    assert r.status_code == 200, r.text
    draft = create(client, author, slug="sleep-hygiene", title="Sleep hygiene", body="Draft text about sleep.")
    to_state(client, draft["id"], author)
    r = client.post("/api/templates", headers=as_user("adm", "admin"), json={"name": "Leaflet", "description": "A5"})
    assert r.status_code == 201, r.text
    db_path = Path(os.environ["DATABASE_URL"].removeprefix("sqlite:///"))
    env = {"REPO_AI_ENABLED": "1", "REPO_AI_AUDIT_LOG": str(tmp_path / "ai-audit.jsonl")}
    return {"draft": draft["id"], "live": live["id"], "db": db_path, "env": env}


def test_tools_answer_without_writing(seeded: dict[str, Any]) -> None:
    before = hashlib.sha256(seeded["db"].read_bytes()).hexdigest()
    reg = build(seeded["env"]).registry
    summary = reg.call(VIEWER, "content_summary", {})
    assert summary["items_by_status"] == {"published": 1, "withdrawn": 1, "in_review": 1}
    assert summary["live"] == 1 and summary["recalls"] == 1 and summary["live_topics"] == {"cardiology": 1}
    found = reg.call(VIEWER, "search_published", {"query": "walk", "topic": "cardiology"})
    assert [f["slug"] for f in found] == ["heart-health-basics"]
    assert reg.call(VIEWER, "search_published", {"query": "sleep"}) == []
    page = reg.call(VIEWER, "get_published", {"slug": "heart-health-basics"})
    assert page["body"].startswith("Walk daily.") and page["truncated"] is False
    assert reg.call(VIEWER, "list_templates", {})[0]["name"] == "Leaflet"
    assert reg.call(VIEWER, "recent_recalls", {})[0]["reason"] == "Outdated dosage table"
    work = reg.call(ANALYST, "review_workload", {})
    assert [w["slug"] for w in work["awaiting_decision"]] == ["sleep-hygiene"]
    assert work["periodic_or_rereview"] == []
    status = reg.call(ANALYST, "content_status", {"item_id": seeded["draft"]})
    assert status["status"] == "in_review" and status["revisions"][0]["title"] == "Sleep hygiene"
    rev = reg.call(ANALYST, "get_revision", {"item_id": seeded["draft"]})
    assert rev["body"] == "Draft text about sleep."
    assert "ann" not in json.dumps([summary, found, work, status])
    assert hashlib.sha256(seeded["db"].read_bytes()).hexdigest() == before


def test_roles_and_errors(seeded: dict[str, Any]) -> None:
    reg = build(seeded["env"]).registry
    with pytest.raises(ToolError, match="analyst"):
        reg.call(VIEWER, "get_revision", {"item_id": seeded["draft"]})
    with pytest.raises(ToolError):
        reg.call(VIEWER, "get_published", {"slug": "sleep-hygiene"})  # drafts are not visible as published
    with pytest.raises(ToolError):
        reg.call(ANALYST, "content_status", {"item_id": 9999})
    with pytest.raises(ToolError):
        reg.call(ANALYST, "get_revision", {"item_id": seeded["draft"], "revision": 42})


def test_readonly_engine_blocks_writes(seeded: dict[str, Any], tmp_path: Path) -> None:
    engine = readonly_engine(os.environ["DATABASE_URL"])
    with Session(engine) as db, pytest.raises(OperationalError):
        db.execute(text("DELETE FROM content_templates"))
    pg = readonly_engine("postgresql+psycopg://reader@localhost/guidopress")
    assert pg.get_execution_options()["postgresql_readonly"] is True
    with pytest.raises(ValueError, match="sqlite or postgresql"):
        readonly_engine("mysql://x/y")
    empty = GuidopressTools(readonly_engine(f"sqlite:///{tmp_path / 'empty.db'}"))
    with pytest.raises(ToolError, match="database query failed"):
        empty.content_summary({})


def test_oidc_tokens_are_reused(seeded: dict[str, Any], make_token: Callable[..., str]) -> None:
    web = StarletteClient(create_app(build(seeded["env"])), base_url="http://127.0.0.1")
    reviewer = web.get("/api/tools", headers=bearer(make_token("rev", ["cur-reviewer"]))).json()
    assert reviewer["principal"] == "oidc:rev" and reviewer["role"] == "analyst"
    author = web.get("/api/tools", headers=bearer(make_token("ann", ["cur-author"]))).json()
    assert author["role"] == "viewer"
    assert web.get("/api/tools", headers=bearer(make_token("nobody", []))).status_code == 401
    assert web.get("/api/tools", headers=bearer(make_token("x", ["cur-author"], key="rogue"))).status_code == 401
    assert web.get("/api/tools", headers=bearer("x" * 9000)).status_code in (401, 413)


def test_entry_point_lists_tools(seeded: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    assert ai_main(["tools"]) == 0
    assert "review_workload" in capsys.readouterr().out


@pytest.mark.parametrize(
    "env",
    [
        {},
        {
            "REPO_AI_ENABLED": "1",
            "REPO_AI_DISABLED": "1",
            "REPO_AI_BASE_URL": "http://127.0.0.1:9/v1",
            "REPO_AI_MODEL": "m",
        },
    ],
)
def test_kill_switch_stops_adapter_before_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], env: dict[str, str]
) -> None:
    import guidopress.ai.adapter as adapter

    engines: list[str] = []
    monkeypatch.setattr(adapter, "readonly_engine", lambda url: engines.append(url))
    with pytest.raises(AIDisabledError):
        build(env)
    monkeypatch.delenv("REPO_AI_ENABLED")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for argv in (["mcp"], ["web"], ["tools"]):
        assert ai_main(argv) == EXIT_DISABLED
    assert "AI access is disabled" in capsys.readouterr().err
    assert engines == []


def test_main_application_exposes_no_ai_routes(client: Any) -> None:
    paths = {getattr(route, "path", "") for route in client.app.routes}
    assert not {p for p in paths if p.startswith(("/api/chat", "/api/tools", "/mcp"))}
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 404
    assert client.post("/mcp", json={}).status_code == 404
