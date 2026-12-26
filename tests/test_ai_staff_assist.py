"""AI assistance: off by default, drafts only, provenance marked, approval/SoD cannot be bypassed."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from guidopress import staff_assist as ai
from guidopress.config import ConfigError, Settings, get_settings
from tests.helpers import create, to_state

AI_ON = {"ai_enabled": "true", "ai_provider": "fake"}


@pytest.fixture(autouse=True)
def _clean_ai(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for k in list(os.environ):
        if k.startswith("AI_"):
            monkeypatch.delenv(k, raising=False)
    ai.set_provider_override(None)
    yield
    ai.set_provider_override(None)


@pytest.fixture
def fake() -> ai.FakeProvider:
    p = ai.FakeProvider("<p>Rewritten plain-language draft.</p><script>alert(1)</script>")
    ai.set_provider_override(p)
    return p


@pytest.fixture
def ai_client(app_factory: Callable[..., TestClient], fake: ai.FakeProvider) -> Iterator[TestClient]:
    with app_factory(**AI_ON) as c:
        yield c


def _actions(client: TestClient, admin: dict[str, str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = client.get("/api/audit", headers=admin).json()["items"]
    return items


# ---- off by default -----------------------------------------------------------------------------


def test_ai_disabled_by_default(env: dict[str, str]) -> None:
    s = Settings()
    assert s.ai_enabled is False and s.ai_provider == "local" and s.ai_base_url.startswith("http://127.0.0.1")
    assert ai.status(s)["ai_features"] == "disabled" and ai.status(s)["provider"] is None
    with pytest.raises(ai.AIDisabledError):
        ai.get_provider(s)


def test_disabled_endpoints_refuse_and_never_call_model(client: TestClient, as_user, fake) -> None:  # type: ignore[no-untyped-def]
    alice = as_user("alice", "author")
    iid = create(client, alice)["id"]
    assert client.get("/api/ai/status", headers=alice).json()["ai_features"] == "disabled"
    assert client.post(f"/api/content/{iid}/ai/draft", headers=alice, json={}).status_code == 403
    assert client.post(f"/api/content/{iid}/ai/summary", headers=alice).status_code == 403
    assert fake.calls == []
    revs = client.get(f"/api/content/{iid}/revisions", headers=alice).json()
    assert [r["provenance"] for r in revs] == ["human"] and revs[0]["ai_label"] is None


def test_startup_log_and_openapi_state_ai_status(app_factory, fake, capsys) -> None:  # type: ignore[no-untyped-def]
    with app_factory(**AI_ON) as c:
        desc = c.get("/openapi.json").json()["info"]["description"]
    assert "AI features: ENABLED" in desc and ai.AI_LABEL in desc
    assert '"event": "ai_features=ENABLED provider=fake model=llama3.1 endpoint=local"' in capsys.readouterr().out
    with app_factory(ai_enabled="false") as c:
        assert "AI features: disabled" in c.get("/openapi.json").json()["info"]["description"]
    assert "ai_features=disabled" in capsys.readouterr().out


# ---- drafts, provenance, labels ----------------------------------------------------------------


def test_ai_draft_creates_labelled_draft_revision(ai_client: TestClient, as_user, fake) -> None:  # type: ignore[no-untyped-def]
    alice, admin = as_user("alice", "author"), as_user("root", "admin")
    iid = create(ai_client, alice)["id"]
    r = ai_client.post(f"/api/content/{iid}/ai/draft", headers=alice, json={"instruction": "simpler <b>words</b>"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "draft" and out["current_revision"] == 2 and out["ai_assisted"] is True
    rev = out["revision"]
    assert rev["provenance"] == "ai_assisted" and rev["ai_label"] == ai.AI_LABEL
    assert rev["ai_model"] == "fake:llama3.1" and rev["created_by"] == "alice"
    assert "<script>" not in rev["body"] and "Rewritten" in rev["body"]
    assert "simpler words" in fake.calls[0][1] and "Synthetic educational content" in fake.calls[0][1]
    ev = [e for e in _actions(ai_client, admin) if e["action"] == "content.ai_draft_created"]
    assert ev and ev[0]["details"]["provider"] == "fake" and ev[0]["actor_id"] == "alice"
    assert "Rewritten" not in str(ev[0]["details"])  # audit never stores content
    assert ai_client.get("/api/audit/verify", headers=admin).json()["valid"] is True


def test_provenance_cannot_be_set_by_client(ai_client: TestClient, as_user) -> None:  # type: ignore[no-untyped-def]
    alice = as_user("alice", "author")
    r = ai_client.post("/api/content", headers=alice, json={"title": "t", "body": "b", "provenance": "human"})
    assert r.status_code == 422
    iid = create(ai_client, alice)["id"]
    ai_client.post(f"/api/content/{iid}/ai/draft", headers=alice, json={})
    r = ai_client.put(f"/api/content/{iid}", headers=alice, json={"title": "t", "body": "human edit"})
    assert r.json()["revision"]["provenance"] == "human" and r.json()["ai_assisted"] is False
    revs = ai_client.get(f"/api/content/{iid}/revisions", headers=alice).json()
    assert [x["provenance"] for x in revs] == ["human", "ai_assisted", "human"]  # history keeps provenance


# ---- guardrails: cannot bypass approval or separation of duties -------------------------------------


def test_ai_output_is_never_live_without_approval_and_publish(ai_client: TestClient, as_user) -> None:  # type: ignore[no-untyped-def]
    alice, rev, pub = as_user("alice", "author"), as_user("rita", "reviewer"), as_user("pat", "publisher")
    iid = create(ai_client, alice, slug="ai-guard")["id"]
    to_state(ai_client, iid, alice, rev, pub)
    live_before = ai_client.get("/api/public/content/ai-guard").json()
    assert ai_client.post(f"/api/content/{iid}/ai/draft", headers=alice, json={}).status_code == 200
    # public still sees the human-approved revision
    assert ai_client.get("/api/public/content/ai-guard").json() == live_before
    # cannot publish an unapproved AI draft
    assert ai_client.post(f"/api/content/{iid}/publish", headers=pub).status_code == 409
    to_state(ai_client, iid, alice, as_user("ray", "reviewer"), as_user("pam", "publisher"))
    assert "Rewritten" in ai_client.get("/api/public/content/ai-guard").json()["body"]


def test_ai_requester_counts_as_author_for_sod(ai_client: TestClient, as_user) -> None:  # type: ignore[no-untyped-def]
    alice, admin, other = as_user("alice", "author"), as_user("root", "admin"), as_user("ops", "admin")
    iid = create(ai_client, alice)["id"]
    assert ai_client.post(f"/api/content/{iid}/ai/draft", headers=admin, json={}).status_code == 200
    ai_client.post(f"/api/content/{iid}/submit", headers=alice)
    assert ai_client.post(f"/api/content/{iid}/approve", headers=admin).status_code == 403
    assert ai_client.post(f"/api/content/{iid}/approve", headers=other).status_code == 200


@pytest.mark.parametrize("state", ["in_review", "approved"])
def test_ai_cannot_alter_content_under_review(ai_client: TestClient, as_user, fake, state) -> None:  # type: ignore[no-untyped-def]
    alice, rev = as_user("alice", "author"), as_user("rita", "reviewer")
    iid = create(ai_client, alice)["id"]
    to_state(ai_client, iid, alice, rev if state == "approved" else None)
    assert ai_client.post(f"/api/content/{iid}/ai/draft", headers=alice, json={}).status_code == 409
    assert fake.calls == []


def test_ai_draft_permissions(ai_client: TestClient, as_user, fake) -> None:  # type: ignore[no-untyped-def]
    alice, mallory = as_user("alice", "author"), as_user("mallory", "author")
    reviewer = as_user("rita", "reviewer")
    iid = create(ai_client, alice)["id"]
    assert ai_client.post(f"/api/content/{iid}/ai/draft", headers=mallory, json={}).status_code == 404
    assert ai_client.post(f"/api/content/{iid}/ai/draft", headers=reviewer, json={}).status_code == 403
    assert ai_client.post(f"/api/content/{iid}/ai/summary", headers=mallory).status_code == 404
    assert (
        ai_client.post(f"/api/content/{iid}/ai/draft", headers=as_user("a2", "author", "reviewer"), json={}).status_code
        == 403
    )
    assert fake.calls == []


def test_ai_summary_is_labelled_and_not_saved(ai_client: TestClient, as_user, fake) -> None:  # type: ignore[no-untyped-def]
    alice, reviewer, admin = as_user("alice", "author"), as_user("rita", "reviewer"), as_user("root", "admin")
    iid = create(ai_client, alice)["id"]
    fake.reply = "<b>Short</b> summary."
    r = ai_client.post(f"/api/content/{iid}/ai/summary", headers=reviewer)
    assert r.status_code == 200
    body = r.json()
    assert body == {
        "text": "Short summary.",
        "label": ai.AI_LABEL,
        "ai_generated": True,
        "status": "draft",
        "provider": "fake",
        "model": "llama3.1",
    }
    assert ai_client.get(f"/api/content/{iid}", headers=alice).json()["current_revision"] == 1
    assert any(e["action"] == "content.ai_summary_generated" for e in _actions(ai_client, admin))


def test_ai_status_endpoint(ai_client: TestClient, as_user) -> None:  # type: ignore[no-untyped-def]
    s = ai_client.get("/api/ai/status", headers=as_user("rita", "reviewer")).json()
    assert s["ai_features"] == "enabled" and s["provider"] == "fake" and s["label"] == ai.AI_LABEL
    assert ai_client.get("/api/ai/status", headers=as_user("x")).status_code == 403


def test_provider_errors_and_empty_output(ai_client: TestClient, as_user, fake) -> None:  # type: ignore[no-untyped-def]
    alice = as_user("alice", "author")
    iid = create(ai_client, alice)["id"]
    fake.reply = "<script>x</script>"
    assert ai_client.post(f"/api/content/{iid}/ai/draft", headers=alice, json={}).status_code == 502

    class Boom:
        name = "boom"

        def complete(self, system: str, prompt: str) -> str:
            raise ai.AIProviderError("down")

    ai.set_provider_override(Boom())
    assert ai_client.post(f"/api/content/{iid}/ai/draft", headers=alice, json={}).status_code == 502
    assert ai_client.post(f"/api/content/{iid}/ai/summary", headers=alice).status_code == 502
    assert ai_client.get(f"/api/content/{iid}", headers=alice).json()["current_revision"] == 1


def test_concurrent_edit_during_generation_is_rejected(ai_client: TestClient, as_user, fake) -> None:  # type: ignore[no-untyped-def]
    alice = as_user("alice", "author")
    iid = create(ai_client, alice)["id"]

    def reply(system: str, prompt: str) -> str:
        ai_client.put(f"/api/content/{iid}", headers=alice, json={"title": "t", "body": "concurrent"})
        return "late draft"

    class Racing:
        name = "racing"

        def complete(self, system: str, prompt: str) -> str:
            return reply(system, prompt)

    ai.set_provider_override(Racing())
    assert ai_client.post(f"/api/content/{iid}/ai/draft", headers=alice, json={}).status_code == 409


# ---- configuration -------------------------------------------------------------------------------


def test_hosted_provider_requires_baa_confirmation(env: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_ENABLED", "true")
    monkeypatch.setenv("AI_PROVIDER", "openai")
    get_settings.cache_clear()
    with pytest.raises(ConfigError, match="Business Associate Agreement"):
        get_settings()
    monkeypatch.setenv("AI_HOSTED_BAA_CONFIRMED", "true")
    get_settings.cache_clear()
    s = get_settings()
    assert s.ai_effective_base_url == "https://api.openai.com/v1" and not s.ai_endpoint_is_local
    assert "BAA required" in ai.status_log_line(s)


def test_config_validation(env: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="unknown AI_PROVIDER"):
        Settings(ai_enabled=True, ai_provider="nope")
    with pytest.raises(ValueError, match="fake is only permitted"):
        Settings(ai_enabled=True, ai_provider="fake", app_env="staging")
    with pytest.raises(ValueError, match="Business Associate"):
        Settings(ai_enabled=True, ai_base_url="http://ollama:11434/v1")
    s = Settings(ai_enabled=True, ai_base_url="http://ollama:11434/v1", ai_endpoint_on_premises=True)
    assert s.ai_endpoint_is_local and s.ai_effective_base_url == "http://ollama:11434/v1"
    s = Settings(ai_enabled=True, ai_provider="anthropic", ai_hosted_baa_confirmed=True)
    assert s.ai_effective_base_url == "https://api.anthropic.com/v1"
    assert isinstance(ai.get_provider(s), ai.AnthropicProvider)
    assert isinstance(ai.get_provider(Settings(ai_enabled=True)), ai.OpenAICompatibleProvider)
    assert isinstance(ai.get_provider(Settings(ai_enabled=True, ai_provider="fake")), ai.FakeProvider)


# ---- provider adapters (HTTP mocked; no network) ----------------------------------------------------


def _mock_post(monkeypatch: pytest.MonkeyPatch, status: int, payload: Any, seen: list[dict[str, Any]]) -> None:
    def post(url: str, **kw: Any) -> httpx.Response:
        seen.append({"url": url, **kw})
        return httpx.Response(status, json=payload, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)


def test_openai_compatible_adapter(env, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    seen: list[dict[str, Any]] = []
    _mock_post(monkeypatch, 200, {"choices": [{"message": {"content": "hi"}}]}, seen)
    monkeypatch.setenv("MY_KEY", "k-test")
    s = Settings(ai_enabled=True, ai_api_key_env="MY_KEY")
    assert ai.OpenAICompatibleProvider(s).complete("sys", "p") == "hi"
    assert seen[0]["url"] == "http://127.0.0.1:11434/v1/chat/completions"
    assert seen[0]["headers"] == {"Authorization": "Bearer k-test"} and seen[0]["follow_redirects"] is False
    _mock_post(monkeypatch, 500, {}, seen)
    with pytest.raises(ai.AIProviderError):
        ai.OpenAICompatibleProvider(Settings(ai_enabled=True)).complete("s", "p")
    _mock_post(monkeypatch, 200, {"nope": 1}, seen)
    with pytest.raises(ai.AIProviderError):
        ai.OpenAICompatibleProvider(Settings(ai_enabled=True)).complete("s", "p")


def test_anthropic_adapter(env, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    seen: list[dict[str, Any]] = []
    _mock_post(monkeypatch, 200, {"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}, seen)
    s = Settings(ai_enabled=True, ai_provider="anthropic", ai_hosted_baa_confirmed=True)
    assert ai.AnthropicProvider(s).complete("sys", "p") == "ab"
    assert seen[0]["url"] == "https://api.anthropic.com/v1/messages"
    _mock_post(monkeypatch, 401, {}, seen)
    with pytest.raises(ai.AIProviderError):
        ai.AnthropicProvider(s).complete("s", "p")


@pytest.mark.skipif(
    not os.environ.get("GUIDOPRESS_AI_LIVE_TEST"),
    reason="set GUIDOPRESS_AI_LIVE_TEST=1 and AI_* to run",
)
def test_live_model() -> None:  # pragma: no cover - opt-in only
    s = Settings(ai_enabled=True, app_env="test")
    assert ai.get_provider(s).complete(ai.SYSTEM_PROMPT, ai.build_prompt("summarize", "", "Flu", "Wash hands."))
