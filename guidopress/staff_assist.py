# Copyright 2026 Roy Woods
"""Optional AI drafting assistance. OFF by default (AI_ENABLED=false).

The AI only drafts or summarises text for an author. Anything it produces is saved as a normal
*draft* revision marked with AI provenance, so it must still be submitted, approved and published
by humans under the existing separation-of-duties rules. The AI has no tools and cannot change
workflow state. See docs/AI.md.

Lives at ``guidopress.staff_assist`` Named ``staff_assist`` so it does not shadow the existing
``guidopress.ai`` package (MCP access layer + kill switch). See also docs/AI.md.
"""

from __future__ import annotations

import os
from typing import Any, Protocol

import httpx

from guidopress.config import Settings

AI_LABEL = "AI-drafted \u2014 review before publishing"
PROVENANCE_HUMAN = "human"
PROVENANCE_AI = "ai_assisted"

SYSTEM_PROMPT = (
    "You help a patient-information author draft plain-language health education content. "
    "Write clear, accurate, non-alarming text at roughly a 6th-8th grade reading level. Do not give "
    "individual medical advice, do not invent statistics or citations, and say when a clinician should "
    "be consulted. Your output is a draft that qualified humans will review and approve. "
    "Return only the requested text."
)


class AIDisabledError(RuntimeError):
    """AI features are disabled (the default)."""


class AIProviderError(RuntimeError):
    """The configured model endpoint failed or returned an unusable response."""


class Provider(Protocol):
    name: str

    def complete(self, system: str, prompt: str) -> str: ...


class FakeProvider:
    """Deterministic provider for tests and demos (AI_PROVIDER=fake; never in production)."""

    name = "fake"

    def __init__(self, reply: str = "Plain-language draft.") -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        self.calls.append((system, prompt))
        return self.reply


def _api_key(settings: Settings) -> str:
    return os.environ.get(settings.ai_api_key_env, "") if settings.ai_api_key_env else ""


class OpenAICompatibleProvider:
    """Any /v1/chat/completions server: Ollama, llama.cpp, vLLM (local) or a hosted service."""

    name = "openai-compatible"

    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def complete(self, system: str, prompt: str) -> str:
        key = _api_key(self.s)
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        body = {
            "model": self.s.ai_model,
            "temperature": 0.2,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        }
        try:
            r = httpx.post(
                self.s.ai_effective_base_url.rstrip("/") + "/chat/completions",
                json=body,
                headers=headers,
                timeout=self.s.ai_timeout_seconds,
                follow_redirects=False,
            )
            r.raise_for_status()
            data: dict[str, Any] = r.json()
            return str(data["choices"][0]["message"]["content"])
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise AIProviderError("model endpoint error") from exc


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def complete(self, system: str, prompt: str) -> str:
        try:
            r = httpx.post(
                self.s.ai_effective_base_url.rstrip("/") + "/messages",
                json={
                    "model": self.s.ai_model,
                    "max_tokens": 2000,
                    "system": system,
                    "messages": [{"role": "user", "content": prompt}],
                },
                headers={"x-api-key": _api_key(self.s), "anthropic-version": "2023-06-01"},
                timeout=self.s.ai_timeout_seconds,
                follow_redirects=False,
            )
            r.raise_for_status()
            data: dict[str, Any] = r.json()
            return "".join(str(b.get("text", "")) for b in data["content"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError) as exc:
            raise AIProviderError("model endpoint error") from exc


_override: Provider | None = None


def set_provider_override(provider: Provider | None) -> None:
    """Test hook: inject a provider (e.g. FakeProvider)."""
    global _override
    _override = provider


def get_provider(settings: Settings) -> Provider:
    if not settings.ai_enabled:
        raise AIDisabledError("AI features are disabled")
    if _override is not None:
        return _override
    if settings.ai_provider == "fake":
        return FakeProvider()
    if settings.ai_provider == "anthropic":
        return AnthropicProvider(settings)
    return OpenAICompatibleProvider(settings)


def status(settings: Settings) -> dict[str, Any]:
    return {
        "ai_features": "enabled" if settings.ai_enabled else "disabled",
        "enabled": settings.ai_enabled,
        "provider": settings.ai_provider if settings.ai_enabled else None,
        "model": settings.ai_model if settings.ai_enabled else None,
        "endpoint_is_local": settings.ai_endpoint_is_local,
        "label": AI_LABEL,
        "notice": (
            "AI output is saved only as a draft revision with ai_assisted provenance and must pass "
            "human review, approval and publication (separation of duties applies)."
        ),
    }


def status_log_line(settings: Settings) -> str:
    if not settings.ai_enabled:
        return "ai_features=disabled (default; set AI_ENABLED=true to opt in)"
    where = "local" if settings.ai_endpoint_is_local else "hosted (BAA required for PHI)"
    return f"ai_features=ENABLED provider={settings.ai_provider} model={settings.ai_model} endpoint={where}"


def build_prompt(task: str, instruction: str, title: str, body: str) -> str:
    if task == "summarize":
        head = "Write a short plain-language summary (3-5 sentences) of this patient-information article."
    else:
        head = "Revise this patient-information article as a draft. Return only the new article body."
    extra = f"\nAuthor instruction: {instruction}" if instruction else ""
    return f"{head}{extra}\n\nTitle: {title}\n\nArticle:\n{body}"
