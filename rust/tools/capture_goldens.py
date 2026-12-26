# Copyright 2026 Roy Woods
"""Capture deterministic golden outputs from the frozen Python reference.

Synthetic fixtures only. No real PHI. Does not copy sensitive files.
Run from the repository root with the Python reference environment:

    PYTHONPATH=. python rust/tools/capture_goldens.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "rust" / "goldens"
FIXTURES = ROOT / "rust" / "fixtures"


def dump(name: str, payload: object) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")


def capture_sanitize() -> None:
    from guidopress.sanitize import clean_html, escape_like, is_valid_slug, plain_text, slugify

    fixtures = json.loads((FIXTURES / "synthetic.json").read_text(encoding="utf-8"))
    cases = []
    for sample in fixtures["sanitize_samples"]:
        cases.append(
            {
                "input": sample,
                "clean_html": clean_html(sample),
                "plain_text": plain_text(sample),
                "slugify": slugify(sample),
                "is_valid_slug": is_valid_slug(sample) if len(sample) <= 180 else False,
            }
        )
    dump(
        "sanitize.json",
        {
            "cases": cases,
            "escape_like": [{"input": s, "output": escape_like(s)} for s in fixtures["escape_like_samples"]],
            "slug_checks": [
                {"input": s, "valid": is_valid_slug(s), "slugify": slugify(s)} for s in fixtures["slug_samples"]
            ],
        },
    )


def capture_audit() -> None:
    from guidopress.audit import GENESIS, compute_hash

    created = datetime(2026, 10, 31, 18, 0, 0, 123456, tzinfo=UTC)
    cases = [
        {
            "seq": 1,
            "actor_id": "dev:alice",
            "action": "content.created",
            "object_type": "content",
            "object_id": "1",
            "details": {"revision": 1},
            "created_at": created.isoformat(timespec="microseconds"),
            "prev_hash": GENESIS,
        },
        {
            "seq": 2,
            "actor_id": "dev:alice",
            "action": "content.submitted",
            "object_type": "content",
            "object_id": "1",
            "details": {"revision": 1},
            "created_at": created.isoformat(timespec="microseconds"),
            "prev_hash": "abc",
        },
        {
            "seq": 1,
            "actor_id": "dev:alice",
            "action": "content.created",
            "object_type": "content",
            "object_id": "1",
            "details": {"reason": "synthetic cafe note", "revision": 1},
            "created_at": created.isoformat(timespec="microseconds"),
            "prev_hash": GENESIS,
        },
        {
            "seq": 3,
            "actor_id": "dev:bob",
            "action": "content.approved",
            "object_type": "content",
            "object_id": "1",
            "details": {"revision": 1, "roles": ["reviewer"]},
            "created_at": created.isoformat(timespec="microseconds"),
            "prev_hash": GENESIS,
        },
    ]
    out = []
    for case in cases:
        digest = compute_hash(
            seq=case["seq"],
            actor_id=case["actor_id"],
            action=case["action"],
            object_type=case["object_type"],
            object_id=case["object_id"],
            details=case["details"],
            created_at=created,
            prev_hash=case["prev_hash"],
        )
        out.append({**case, "hash": digest})
    dump("audit_hash.json", {"genesis": GENESIS, "cases": out})


def capture_workflow() -> None:
    from guidopress.models import Status
    from guidopress.workflow import TARGET, TRANSITIONS

    dump(
        "workflow.json",
        {
            "transitions": {
                action: {status.value: sorted(t.value for t in targets) for status, targets in mapping.items()}
                for action, mapping in TRANSITIONS.items()
            },
            "target": {k: v.value for k, v in TARGET.items()},
            "statuses": [s.value for s in Status],
            "review_cycle_days": {
                "1": round(1 * 365.25 / 12),
                "6": round(6 * 365.25 / 12),
                "12": round(12 * 365.25 / 12),
            },
        },
    )


def capture_killswitch() -> None:
    from guidopress.ai.killswitch import DISABLED_MESSAGE, EXIT_DISABLED, ai_enabled

    envs = [
        {},
        {"REPO_AI_ENABLED": "1"},
        {"REPO_AI_ENABLED": "1", "REPO_AI_DISABLED": "1"},
        {"REPO_AI_ENABLED": "true"},
        {"REPO_AI_ENABLED": "yes"},
        {"REPO_AI_ENABLED": "on"},
        {"REPO_AI_ENABLED": "TRUE"},
        {"REPO_AI_ENABLED": "enabled"},
        {"REPO_AI_ENABLED": "0"},
        {"REPO_AI_ENABLED": "1", "REPO_AI_DISABLED": "unexpected"},
        {"REPO_AI_ENABLED": "1", "REPO_AI_DISABLED": "0"},
        {"REPO_AI_ENABLED": "1", "REPO_AI_DISABLED": "false"},
        {"REPO_AI_ENABLED": "1", "REPO_AI_DISABLED": "no"},
        {"REPO_AI_ENABLED": "1", "REPO_AI_DISABLED": "off"},
        {"REPO_AI_ENABLED": "1", "REPO_AI_DISABLED": "yes"},
        {
            "REPO_AI_ENABLED": "1",
            "REPO_AI_DISABLED": "1",
            "REPO_AI_BASE_URL": "https://api.example.org/v1",
            "REPO_AI_MODEL": "configured-model",
            "REPO_AI_API_KEY": "sk-configured-not-real",
        },
    ]
    dump(
        "killswitch.json",
        {
            "exit_disabled": EXIT_DISABLED,
            "disabled_message": DISABLED_MESSAGE,
            "cases": [{"env": env, "enabled": ai_enabled(env)} for env in envs],
        },
    )


def capture_staff_assist() -> None:
    from guidopress.config import Settings
    from guidopress.staff_assist import AI_LABEL, SYSTEM_PROMPT, build_prompt, status

    os.environ["APP_ENV"] = "test"
    os.environ["ALLOW_DEV_IDENTITY"] = "true"
    disabled = Settings(ai_enabled=False)
    enabled = Settings(ai_enabled=True, ai_provider="fake")
    dump(
        "staff_assist.json",
        {
            "label": AI_LABEL,
            "system_prompt": SYSTEM_PROMPT,
            "prompts": [
                {
                    "task": "draft",
                    "instruction": "",
                    "title": "Hydration basics",
                    "body": "<p>Synthetic example.</p>",
                    "output": build_prompt("draft", "", "Hydration basics", "<p>Synthetic example.</p>"),
                },
                {
                    "task": "draft",
                    "instruction": "Use shorter sentences.",
                    "title": "Hydration basics",
                    "body": "<p>Synthetic example.</p>",
                    "output": build_prompt(
                        "draft", "Use shorter sentences.", "Hydration basics", "<p>Synthetic example.</p>"
                    ),
                },
                {
                    "task": "summarize",
                    "instruction": "",
                    "title": "Hydration basics",
                    "body": "<p>Synthetic example.</p>",
                    "output": build_prompt("summarize", "", "Hydration basics", "<p>Synthetic example.</p>"),
                },
            ],
            "status_disabled": status(disabled),
            "status_enabled_fake": status(enabled),
        },
    )


def capture_schemas() -> None:
    from pydantic import ValidationError

    from guidopress.schemas import ContentCreate, ContentUpdate, ReasonIn, TemplateCreate

    fixtures = json.loads((FIXTURES / "synthetic.json").read_text(encoding="utf-8"))
    accepted = []
    rejected = []
    for payload in fixtures["schema_accept"]:
        model = ContentCreate.model_validate(payload)
        accepted.append(
            {
                "input": payload,
                "title": model.title,
                "body": model.body,
                "topic": model.topic,
                "audience": model.audience,
                "metadata": model.metadata,
                "slug": model.resolved_slug(),
                "change_note": model.change_note,
            }
        )
    for payload in fixtures["schema_reject"]:
        try:
            ContentCreate.model_validate(payload)
            rejected.append({"input": payload, "ok": True})
        except ValidationError:
            rejected.append({"input": payload, "ok": False})
    update = ContentUpdate.model_validate({"title": "<b>Heart</b> health", "body": "<p>Hi</p><script>x</script>"})
    reason_ok = ReasonIn.model_validate({"reason": "  outdated leaflet  "})
    try:
        ReasonIn.model_validate({"reason": "<b></b>"})
        reason_empty_ok = True
    except ValidationError:
        reason_empty_ok = False
    template = TemplateCreate.model_validate({"name": "Leaflet", "metadata_schema": {"level": "<b>plain</b>"}})
    dump(
        "schemas.json",
        {
            "accepted": accepted,
            "rejected": rejected,
            "update": {"title": update.title, "body": update.body, "change_note": update.change_note},
            "reason_ok": reason_ok.reason,
            "reason_empty_rejected": not reason_empty_ok,
            "template": {
                "name": template.name,
                "description": template.description,
                "metadata_schema": template.metadata_schema,
            },
        },
    )


def _strip(obj: object) -> object:
    drop = {
        "created_at",
        "updated_at",
        "submitted_at",
        "approved_at",
        "published_at",
        "review_due_at",
        "last_reviewed_at",
        "recalled_at",
        "hash",
        "prev_hash",
    }
    if isinstance(obj, dict):
        return {k: _strip(v) for k, v in obj.items() if k not in drop}
    if isinstance(obj, list):
        return [_strip(v) for v in obj]
    return obj


def capture_api_workflow() -> None:
    """Drive the frozen Python API through a synthetic editorial workflow."""
    tmp = Path(tempfile.mkdtemp(prefix="guidopress-goldens-"))
    db = tmp / "goldens.db"
    env = {
        "APP_ENV": "test",
        "ALLOW_DEV_IDENTITY": "true",
        "DATABASE_URL": f"sqlite:///{db}",
        "RATE_LIMIT_PER_MINUTE": "100000",
        "RATE_LIMIT_PUBLIC_PER_MINUTE": "100000",
        "AI_ENABLED": "false",
    }
    for k, v in env.items():
        os.environ[k] = v
    os.chdir(tmp)

    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient

    from guidopress.auth import set_jwks_cache
    from guidopress.config import get_settings
    from guidopress.db import get_engine, get_sessionmaker

    get_settings.cache_clear()
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    set_jwks_cache(None)

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.attributes["database_url"] = env["DATABASE_URL"]
    cfg.attributes["skip_logging"] = True
    command.upgrade(cfg, "head")

    from guidopress.main import create_app

    def headers(user: str, role: str) -> dict[str, str]:
        return {"X-Dev-User": user, "X-Dev-Role": role}

    author, reviewer, publisher, admin = (
        headers("alice", "author"),
        headers("bob", "reviewer"),
        headers("carol", "publisher"),
        headers("root", "admin"),
    )
    steps: list[dict[str, object]] = []
    with TestClient(create_app()) as client:
        created = client.post(
            "/api/content",
            headers=author,
            json={
                "slug": "heart-health-basics",
                "title": "Heart health basics",
                "body": "<p>Synthetic educational content for testing only.</p>",
                "topic": "wellness",
                "audience": ["patient"],
                "metadata": {"reading_level": "plain"},
            },
        )
        steps.append({"name": "create", "status": created.status_code, "body": _strip(created.json())})
        item_id = created.json()["id"]
        submitted = client.post(f"/api/content/{item_id}/submit", headers=author)
        steps.append({"name": "submit", "status": submitted.status_code, "body": _strip(submitted.json())})
        own_approve = client.post(f"/api/content/{item_id}/approve", headers=author)
        steps.append({"name": "author_approve_denied", "status": own_approve.status_code, "detail": own_approve.json()})
        approved = client.post(f"/api/content/{item_id}/approve", headers=reviewer)
        steps.append({"name": "approve", "status": approved.status_code, "body": _strip(approved.json())})
        published = client.post(f"/api/content/{item_id}/publish", headers=publisher)
        steps.append({"name": "publish", "status": published.status_code, "body": _strip(published.json())})
        public = client.get("/api/public/content/heart-health-basics")
        steps.append({"name": "public_get", "status": public.status_code, "body": _strip(public.json())})
        edited = client.put(
            f"/api/content/{item_id}",
            headers=author,
            json={"title": "Heart health basics", "body": "<p>Updated synthetic educational content.</p>"},
        )
        steps.append({"name": "edit_live", "status": edited.status_code, "body": _strip(edited.json())})
        still_live = client.get("/api/public/content/heart-health-basics")
        steps.append({"name": "public_still_rev1", "status": still_live.status_code, "body": _strip(still_live.json())})
        withdrawn = client.post(f"/api/content/{item_id}/withdraw", headers=publisher, json={"reason": "outdated"})
        steps.append({"name": "withdraw", "status": withdrawn.status_code, "body": _strip(withdrawn.json())})
        hidden = client.get("/api/public/content/heart-health-basics")
        steps.append({"name": "public_hidden", "status": hidden.status_code, "detail": hidden.json()})
        audit = client.get("/api/audit/verify", headers=admin)
        steps.append({"name": "audit_verify", "status": audit.status_code, "body": audit.json()})
        actions = [e["action"] for e in reversed(client.get("/api/audit", headers=admin).json()["items"])]
        steps.append({"name": "audit_actions", "actions": actions})
        health = client.get("/health")
        steps.append({"name": "health", "status": health.status_code, "body": health.json()})
        me = client.get("/api/me", headers=author)
        steps.append({"name": "me", "status": me.status_code, "body": me.json()})
        ai_status = client.get("/api/ai/status", headers=author)
        steps.append({"name": "ai_status_disabled", "status": ai_status.status_code, "body": ai_status.json()})
    dump("api_workflow.json", {"disclaimer": "synthetic fixtures only", "steps": steps})


def main() -> None:
    capture_sanitize()
    capture_audit()
    capture_workflow()
    capture_killswitch()
    capture_staff_assist()
    capture_schemas()
    capture_api_workflow()


if __name__ == "__main__":
    main()
