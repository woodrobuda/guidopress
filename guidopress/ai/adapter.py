# Copyright 2026 Roy Woods
"""Guidopress adapter for the read-only AI layer.

Guidopress publishes patient-information content through draft -> review -> approve -> publish. The AI layer can
search and explain content and the review workload; it can never create, edit, submit, approve, publish,
withdraw or recall anything. Sessions use a read-only connection (PostgreSQL ``postgresql_readonly``, SQLite
``PRAGMA query_only``) and are always rolled back. Authentication reuses Guidopress's OIDC bearer tokens and roles.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Engine, create_engine, event, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from guidopress.auth import get_jwks_cache, map_roles, verify_token
from guidopress.config import get_settings
from guidopress.models import ContentItem, ContentRecall, ContentRevision, ContentTemplate, RoleAssignment
from guidopress.roles import VALID_ROLES, Role
from guidopress.sanitize import escape_like

from .killswitch import require_enabled
from .runtime import AdapterSpec, Runtime, build_runtime
from .security import PrincipalResolver
from .tools import Principal, Tool, ToolError

MAX_BODY_CHARS = 20_000
LIMIT = {"type": "integer", "minimum": 1, "maximum": 50, "default": 10}
ITEM_ID = {"type": "integer", "minimum": 1, "maximum": 2_147_483_647}
ANALYST_ROLES = frozenset({Role.reviewer.value, Role.publisher.value, Role.admin.value})
SYSTEM_PROMPT = """\
Application: Guidopress, a patient-information content publishing service (draft -> in_review -> approved -> \
published; withdrawn/recalled content is no longer live). Published content is patient-facing; drafts are internal. \
Help people find and understand content and the review workload. You cannot create, edit, submit, approve, reject, \
publish, withdraw or recall content; when a change would help, describe it with propose_change.
"""
HOW_TO_APPLY = (
    "An author edits the draft in Guidopress (PUT /api/content/{id}); a reviewer approves and a publisher publishes "
    "it under separation of duties. Nothing was changed by the AI."
)


def readonly_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _query_only(dbapi_conn: Any, _record: Any) -> None:
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA query_only=ON")
            cur.close()

        return engine
    if url.startswith("postgresql"):
        return create_engine(url, pool_pre_ping=True).execution_options(postgresql_readonly=True)
    raise ValueError("GUIDOPRESS_AI_DATABASE_URL must be a sqlite or postgresql URL")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _rev(item: ContentItem, number: int | None) -> ContentRevision | None:
    return next((r for r in item.revisions if r.revision_number == number), None)


class GuidopressTools:
    def __init__(self, engine: Engine, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.engine = engine
        self.clock = clock

    @contextmanager
    def session(self) -> Iterator[Session]:
        db = Session(self.engine, autoflush=False)
        try:
            yield db
        except SQLAlchemyError as exc:
            raise ToolError(f"database query failed ({type(exc).__name__})") from exc
        finally:
            db.rollback()
            db.close()

    def _item(self, db: Session, item_id: int) -> ContentItem:
        stmt = select(ContentItem).options(selectinload(ContentItem.revisions)).where(ContentItem.id == item_id)
        item = db.scalars(stmt).first()
        if item is None:
            raise LookupError("unknown content item")
        return item

    def content_summary(self, _args: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        with self.session() as db:
            by_status = dict(db.execute(select(ContentItem.status, func.count()).group_by(ContentItem.status)).all())
            live = db.scalar(select(func.count()).where(ContentItem.is_live.is_(True)))
            rereview = db.scalar(select(func.count()).where(ContentItem.needs_rereview.is_(True)))
            overdue = db.scalar(
                select(func.count()).where(ContentItem.is_live.is_(True), ContentItem.review_due_at <= now)
            )
            recalls = db.scalar(select(func.count()).select_from(ContentRecall))
            topics = db.execute(
                select(ContentItem.topic, func.count())
                .where(ContentItem.is_live.is_(True))
                .group_by(ContentItem.topic)
                .order_by(func.count().desc())
                .limit(20)
            ).all()
        return {
            "items_by_status": {str(k): int(v) for k, v in by_status.items()},
            "live": live,
            "needs_rereview": rereview,
            "review_overdue": overdue,
            "recalls": recalls,
            "live_topics": {str(t): int(n) for t, n in topics},
        }

    def search_published(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        with self.session() as db:
            stmt = (
                select(ContentItem, ContentRevision)
                .join(
                    ContentRevision,
                    (ContentRevision.item_id == ContentItem.id)
                    & (ContentRevision.revision_number == ContentItem.published_revision),
                )
                .where(ContentItem.is_live.is_(True))
            )
            if args["topic"]:
                stmt = stmt.where(ContentItem.topic == args["topic"])
            query = args["query"].strip()
            if query:
                pattern = f"%{escape_like(query)}%"
                stmt = stmt.where(
                    or_(
                        ContentRevision.title.ilike(pattern, escape="\\"),
                        ContentRevision.body.ilike(pattern, escape="\\"),
                    )
                )
            rows = db.execute(stmt.order_by(ContentItem.published_at.desc()).limit(args["limit"])).all()
            return [
                {
                    "slug": item.slug,
                    "title": rev.title,
                    "topic": item.topic,
                    "audience": list(item.audience or []),
                    "revision": rev.revision_number,
                    "published_at": _iso(item.published_at),
                    "excerpt": rev.body[:280],
                }
                for item, rev in rows
            ]

    def get_published(self, args: dict[str, Any]) -> dict[str, Any]:
        with self.session() as db:
            item = db.scalars(
                select(ContentItem)
                .options(selectinload(ContentItem.revisions))
                .where(ContentItem.slug == args["slug"], ContentItem.is_live.is_(True))
            ).first()
            rev = _rev(item, item.published_revision) if item else None
            if item is None or rev is None:
                raise LookupError("no live content with that slug")
            return {
                "slug": item.slug,
                "title": rev.title,
                "topic": item.topic,
                "audience": list(item.audience or []),
                "revision": rev.revision_number,
                "published_at": _iso(item.published_at),
                "last_reviewed_at": _iso(item.last_reviewed_at),
                "review_due_at": _iso(item.review_due_at),
                "body": rev.body[:MAX_BODY_CHARS],
                "truncated": len(rev.body) > MAX_BODY_CHARS,
            }

    def list_templates(self, _args: dict[str, Any]) -> list[dict[str, Any]]:
        with self.session() as db:
            rows = db.scalars(
                select(ContentTemplate).where(ContentTemplate.is_active).order_by(ContentTemplate.name).limit(200)
            ).all()
            return [{"name": t.name, "description": t.description, "metadata_schema": t.metadata_schema} for t in rows]

    def recent_recalls(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        with self.session() as db:
            rows = db.scalars(select(ContentRecall).order_by(ContentRecall.recalled_at.desc()).limit(args["limit"]))
            return [
                {"slug": r.slug, "revision": r.revision, "reason": r.reason, "recalled_at": _iso(r.recalled_at)}
                for r in rows
            ]

    def review_workload(self, args: dict[str, Any]) -> dict[str, Any]:
        now = self.clock()
        with self.session() as db:
            pending = db.scalars(
                select(ContentItem)
                .where(ContentItem.status.in_(("in_review", "approved")))
                .order_by(ContentItem.submitted_at, ContentItem.id)
                .limit(args["limit"])
            ).all()
            due = db.scalars(
                select(ContentItem)
                .where(
                    ContentItem.is_live.is_(True),
                    or_(ContentItem.needs_rereview.is_(True), ContentItem.review_due_at <= now),
                )
                .order_by(ContentItem.review_due_at, ContentItem.id)
                .limit(args["limit"])
            ).all()
            return {
                "awaiting_decision": [
                    {"id": i.id, "slug": i.slug, "status": i.status, "submitted_at": _iso(i.submitted_at)}
                    for i in pending
                ],
                "periodic_or_rereview": [
                    {
                        "id": i.id,
                        "slug": i.slug,
                        "review_due_at": _iso(i.review_due_at),
                        "overdue": i.review_due_at is not None and i.review_due_at <= now,
                        "needs_rereview": i.needs_rereview,
                        "rereview_reason": i.rereview_reason,
                    }
                    for i in due
                ],
            }

    def content_status(self, args: dict[str, Any]) -> dict[str, Any]:
        with self.session() as db:
            item = self._item(db, args["item_id"])
            return {
                "id": item.id,
                "slug": item.slug,
                "status": item.status,
                "topic": item.topic,
                "is_live": item.is_live,
                "current_revision": item.current_revision,
                "approved_revision": item.approved_revision,
                "published_revision": item.published_revision,
                "needs_rereview": item.needs_rereview,
                "review_due_at": _iso(item.review_due_at),
                "revisions": [
                    {
                        "revision": r.revision_number,
                        "title": r.title,
                        "change_note": r.change_note,
                        "created_at": _iso(r.created_at),
                        "chars": len(r.body),
                    }
                    for r in item.revisions
                ],
            }

    def get_revision(self, args: dict[str, Any]) -> dict[str, Any]:
        with self.session() as db:
            item = self._item(db, args["item_id"])
            number = args["revision"] or item.current_revision
            rev = _rev(item, number)
            if rev is None:
                raise LookupError("unknown revision")
            return {
                "id": item.id,
                "slug": item.slug,
                "revision": rev.revision_number,
                "title": rev.title,
                "metadata": rev.metadata_json,
                "change_note": rev.change_note,
                "body": rev.body[:MAX_BODY_CHARS],
                "truncated": len(rev.body) > MAX_BODY_CHARS,
            }

    def tools(self) -> list[Tool]:
        obj = "object"
        none: dict[str, Any] = {"type": obj, "properties": {}, "additionalProperties": False}
        item_args = {"item_id": ITEM_ID}
        return [
            Tool(
                "content_summary",
                "Counts by status, live items, re-review/overdue reviews, recalls, topics.",
                self.content_summary,
                none,
            ),
            Tool(
                "search_published",
                "Search live (patient-facing) content by text and/or topic.",
                self.search_published,
                {
                    "type": obj,
                    "properties": {
                        "query": {"type": "string", "maxLength": 100, "default": ""},
                        "topic": {"type": "string", "maxLength": 120, "default": ""},
                        "limit": LIMIT,
                    },
                    "additionalProperties": False,
                },
            ),
            Tool(
                "get_published",
                "The live revision of one content item by slug.",
                self.get_published,
                {
                    "type": obj,
                    "properties": {"slug": {"type": "string", "minLength": 1, "maxLength": 180}},
                    "required": ["slug"],
                    "additionalProperties": False,
                },
            ),
            Tool("list_templates", "Active content templates and their metadata schemas.", self.list_templates, none),
            Tool(
                "recent_recalls",
                "Recent safety recalls (public recall feed).",
                self.recent_recalls,
                {"type": obj, "properties": {"limit": LIMIT}, "additionalProperties": False},
            ),
            Tool(
                "review_workload",
                "Items awaiting a review/publish decision and live items due for re-review.",
                self.review_workload,
                {"type": obj, "properties": {"limit": LIMIT}, "additionalProperties": False},
                min_role="analyst",
            ),
            Tool(
                "content_status",
                "Workflow state and revision history (titles, notes) of one item.",
                self.content_status,
                {"type": obj, "properties": item_args, "required": ["item_id"], "additionalProperties": False},
                min_role="analyst",
            ),
            Tool(
                "get_revision",
                "One revision (draft or published) of an item; revision 0 = current.",
                self.get_revision,
                {
                    "type": obj,
                    "properties": {
                        **item_args,
                        "revision": {"type": "integer", "minimum": 0, "maximum": 100_000, "default": 0},
                    },
                    "required": ["item_id"],
                    "additionalProperties": False,
                },
                min_role="analyst",
            ),
        ]


def oidc_resolver(engine: Engine) -> PrincipalResolver:
    """Reuse Guidopress's OIDC bearer tokens: reviewer/publisher/admin -> analyst, author -> viewer."""

    def resolve(token: str, channel: str) -> Principal | None:
        settings = get_settings()
        if not token or len(token) > 8192 or not settings.oidc_jwks_url:
            return None
        try:
            claims = verify_token(token, settings, get_jwks_cache(settings))
        except HTTPException:
            return None
        subject = claims.get(settings.oidc_subject_claim)
        if not isinstance(subject, str) or not subject or len(subject) > 255:
            return None
        roles = set(map_roles(claims, settings))
        with Session(engine) as db:
            roles |= set(
                db.scalars(
                    select(RoleAssignment.role).where(
                        RoleAssignment.issuer == settings.oidc_issuer, RoleAssignment.subject == subject
                    )
                )
            )
            db.rollback()
        roles &= VALID_ROLES
        if not roles:
            return None
        return Principal(f"oidc:{subject}", "analyst" if roles & ANALYST_ROLES else "viewer", channel)

    return resolve


def build(env: Mapping[str, str] | None = None) -> Runtime:
    source_env = dict(os.environ if env is None else env)
    require_enabled(source_env)  # kill switch: nothing (database, auth, model) is touched while AI is off
    engine = readonly_engine(source_env.get("GUIDOPRESS_AI_DATABASE_URL") or get_settings().database_url)
    spec = AdapterSpec(
        app_name="guidopress",
        tools=GuidopressTools(engine).tools(),
        system_prompt=SYSTEM_PROMPT,
        how_to_apply=HOW_TO_APPLY,
        extra_sensitive_keys=("owner_id", "submitted_by", "approved_by", "published_by", "recalled_by", "created_by"),
        principal_resolver=oidc_resolver(engine),
    )
    return build_runtime(spec, source_env)
