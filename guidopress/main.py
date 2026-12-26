"""Guidopress: patient-information content publishing API."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from starlette.middleware.trustedhost import TrustedHostMiddleware

from guidopress import audit as audit_log
from guidopress import staff_assist, workflow
from guidopress.auth import Actor, current_actor, require
from guidopress.config import get_settings
from guidopress.db import get_db
from guidopress.logging_config import configure_logging
from guidopress.middleware import (
    BodySizeLimitMiddleware,
    RateLimiter,
    RateLimitMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from guidopress.models import ContentItem, ContentRecall, ContentRevision, ContentTemplate, Status, utcnow
from guidopress.roles import Role
from guidopress.sanitize import clean_html, escape_like, is_valid_slug, plain_text
from guidopress.schemas import (
    MAX_BODY,
    AIDraftIn,
    AIStatusOut,
    AISummaryOut,
    AuditOut,
    AuditVerifyOut,
    ContentCreate,
    ContentOut,
    ContentUpdate,
    MeOut,
    Page,
    PublicContentOut,
    ReasonIn,
    RecallOut,
    ReviewQueueOut,
    RevisionOut,
    TemplateCreate,
    TemplateOut,
)

log = logging.getLogger("guidopress")

DB = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(current_actor)]
ItemId = Annotated[int, Path(ge=1, le=2**31 - 1)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100_000)]
SlugPath = Annotated[str, Path(min_length=2, max_length=180, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]


def create_app() -> FastAPI:
    settings = get_settings()  # raises ConfigError (fail closed) on unsafe config
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if settings.allow_dev_identity:
            log.warning("dev_identity_enabled")
        (log.warning if settings.ai_enabled else log.info)(staff_assist.status_log_line(settings))
        yield

    app = FastAPI(
        title="Guidopress API",
        version="1.0.0",
        description=(
            "Patient-information content authoring, review, approval and publication service.\n\n"
            + (
                f"**AI features: ENABLED** ({settings.ai_provider}). AI output is saved only as draft "
                f"revisions labelled '{staff_assist.AI_LABEL}' and must pass human review and approval."
                if settings.ai_enabled
                else "AI features: disabled (operator opt-in via AI_ENABLED; see docs/AI.md)."
            )
        ),
        lifespan=lifespan,
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        debug=False,
    )
    app.state.api_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.state.public_limiter = RateLimiter(settings.rate_limit_public_per_minute)

    # Order: last added runs first.
    app.add_middleware(RateLimitMiddleware, api_limiter=app.state.api_limiter, public_limiter=app.state.public_limiter)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    if settings.cors_allow_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_allow_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT"],
            allow_headers=["Authorization", "Content-Type"],
            max_age=600,
        )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.app_env.value not in ("development", "test"))
    app.add_middleware(RequestContextMiddleware)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Echo locations and messages only, never the submitted input values.
        errors = [
            {"loc": list(e.get("loc", [])), "msg": e.get("msg", ""), "type": e.get("type", "")} for e in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.error(
            "unhandled_exception", exc_info=exc, extra={"request_id": request.scope.get("state", {}).get("request_id")}
        )
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    _register_routes(app)
    return app


def _load_item(db: Session, item_id: int, for_update: bool = False) -> ContentItem:
    stmt = select(ContentItem).options(selectinload(ContentItem.revisions)).where(ContentItem.id == item_id)
    if for_update:
        stmt = stmt.with_for_update()
    item = db.scalars(stmt).first()
    if item is None:
        raise HTTPException(404, "Content item not found")
    return item


def _serialize(item: ContentItem) -> ContentOut:
    rev = next((r for r in item.revisions if r.revision_number == item.current_revision), None)
    if rev is None:
        raise RuntimeError("current revision missing")
    return ContentOut(
        id=item.id,
        slug=item.slug,
        status=item.status,
        owner_id=item.owner_id,
        topic=item.topic,
        audience=list(item.audience or []),
        current_revision=item.current_revision,
        approved_revision=item.approved_revision,
        published_revision=item.published_revision,
        approved_by=item.approved_by,
        created_at=item.created_at,
        updated_at=item.updated_at,
        revision=RevisionOut.model_validate(rev),
        is_live=item.is_live,
        review_due_at=item.review_due_at,
        last_reviewed_at=item.last_reviewed_at,
        needs_rereview=item.needs_rereview,
        published_at=item.published_at,
    )


def _public(item: ContentItem) -> PublicContentOut | None:
    if not item.is_live:
        return None
    rev = next((r for r in item.revisions if r.revision_number == item.published_revision), None)
    if rev is None:
        return None
    return PublicContentOut(
        slug=item.slug,
        title=rev.title,
        topic=item.topic,
        audience=list(item.audience or []),
        revision=rev.revision_number,
        body=rev.body,
        metadata=rev.metadata_json,
        published_at=item.published_at,
        last_reviewed_at=item.last_reviewed_at,
    )


def _add_months(ts: datetime, months: int) -> datetime:
    # Calendar-agnostic approximation is fine for a review reminder; keep it deterministic.
    return ts + timedelta(days=round(months * 365.25 / 12))


def _roles(actor: Actor) -> list[str]:
    return sorted(actor.roles)


def _can_view(actor: Actor, item: ContentItem) -> bool:
    if actor.has(Role.reviewer, Role.publisher):
        return True
    return Role.author in actor.roles and item.owner_id == actor.user_id


def _audit(db: Session, actor: Actor, action: str, item: ContentItem, **details: object) -> None:
    audit_log.append(db, actor.user_id, action, "content", str(item.id), dict(details))


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Conflicting change; retry") from exc


def _register_routes(app: FastAPI) -> None:  # noqa: C901 - route table
    settings = get_settings()

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", include_in_schema=False)
    def ready(db: DB) -> JSONResponse:
        try:
            db.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse(status_code=503, content={"status": "unavailable"})
        return JSONResponse(content={"status": "ready"})

    @app.post("/api/content", response_model=ContentOut, status_code=201)
    def create_content(payload: ContentCreate, actor: CurrentActor, db: DB) -> ContentOut:
        require(actor, Role.author)
        slug = payload.resolved_slug()
        if not is_valid_slug(slug):
            raise HTTPException(422, "Could not derive a valid slug; supply one explicitly")
        if db.scalar(select(ContentItem.id).where(ContentItem.slug == slug)) is not None:
            raise HTTPException(409, "Slug already exists")
        if (
            payload.template_id is not None
            and db.scalar(
                select(ContentTemplate.id).where(ContentTemplate.id == payload.template_id, ContentTemplate.is_active)
            )
            is None
        ):
            raise HTTPException(422, "Active template not found")
        item = ContentItem(
            slug=slug,
            owner_id=actor.user_id,
            topic=payload.topic,
            audience=payload.audience,
            template_id=payload.template_id,
            status=Status.draft.value,
            current_revision=1,
        )
        db.add(item)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "Slug already exists") from exc
        db.add(
            ContentRevision(
                item_id=item.id,
                revision_number=1,
                title=payload.title,
                body=payload.body,
                metadata_json=payload.metadata,
                change_note=payload.change_note,
                created_by=actor.user_id,
            )
        )
        _audit(db, actor, "content.created", item, revision=1)
        _commit(db)
        return _serialize(_load_item(db, item.id))

    @app.get("/api/content", response_model=Page[ContentOut])
    def list_content(
        actor: CurrentActor, db: DB, limit: Limit = 50, offset: Offset = 0, status: Status | None = None
    ) -> Page[ContentOut]:
        if not actor.has(Role.author, Role.reviewer, Role.publisher):
            raise HTTPException(403, "Insufficient role")
        stmt = select(ContentItem)
        if not actor.has(Role.reviewer, Role.publisher):
            stmt = stmt.where(ContentItem.owner_id == actor.user_id)
        if status is not None:
            stmt = stmt.where(ContentItem.status == status.value)
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = db.scalars(
            stmt.options(selectinload(ContentItem.revisions))
            .order_by(ContentItem.updated_at.desc(), ContentItem.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return Page[ContentOut](items=[_serialize(x) for x in rows], total=total, limit=limit, offset=offset)

    @app.get("/api/content/{item_id}", response_model=ContentOut)
    def get_content(item_id: ItemId, actor: CurrentActor, db: DB) -> ContentOut:
        item = _load_item(db, item_id)
        if not _can_view(actor, item):
            raise HTTPException(404, "Content item not found")  # do not reveal existence
        return _serialize(item)

    @app.get("/api/content/{item_id}/revisions", response_model=list[RevisionOut])
    def list_revisions(item_id: ItemId, actor: CurrentActor, db: DB) -> list[RevisionOut]:
        item = _load_item(db, item_id)
        if not _can_view(actor, item):
            raise HTTPException(404, "Content item not found")
        return [RevisionOut.model_validate(r) for r in item.revisions]

    @app.put("/api/content/{item_id}", response_model=ContentOut)
    def update_content(item_id: ItemId, payload: ContentUpdate, actor: CurrentActor, db: DB) -> ContentOut:
        require(actor, Role.author)
        item = _load_item(db, item_id, for_update=True)
        if item.owner_id != actor.user_id and not actor.is_admin:
            if not _can_view(actor, item):
                raise HTTPException(404, "Content item not found")
            raise HTTPException(403, "Only the owner or an admin can edit this item")
        target = workflow.ensure_transition(item, "edit")
        item.current_revision += 1
        item.status = target.value
        item.submitted_at = item.submitted_by = None
        item.approved_by = item.approved_at = item.approved_revision = None
        item.topic, item.audience = payload.topic, payload.audience
        db.add(
            ContentRevision(
                item_id=item.id,
                revision_number=item.current_revision,
                title=payload.title,
                body=payload.body,
                metadata_json=payload.metadata,
                change_note=payload.change_note,
                created_by=actor.user_id,
            )
        )
        _audit(
            db,
            actor,
            "content.revised",
            item,
            revision=item.current_revision,
            live_revision=item.published_revision if item.is_live else None,
        )
        _commit(db)
        return _serialize(_load_item(db, item.id))

    @app.post("/api/content/{item_id}/submit", response_model=ContentOut)
    def submit(item_id: ItemId, actor: CurrentActor, db: DB) -> ContentOut:
        require(actor, Role.author)
        item = _load_item(db, item_id, for_update=True)
        if item.owner_id != actor.user_id and not actor.is_admin:
            if not _can_view(actor, item):
                raise HTTPException(404, "Content item not found")
            raise HTTPException(403, "Not the content owner")
        item.status = workflow.ensure_transition(item, "submit").value
        item.submitted_at, item.submitted_by = utcnow(), actor.user_id
        _audit(db, actor, "content.submitted", item, revision=item.current_revision)
        _commit(db)
        return _serialize(_load_item(db, item.id))

    @app.post("/api/content/{item_id}/approve", response_model=ContentOut)
    def approve(item_id: ItemId, actor: CurrentActor, db: DB) -> ContentOut:
        require(actor, Role.reviewer)
        item = _load_item(db, item_id, for_update=True)
        target = workflow.ensure_transition(item, "approve")
        workflow.check_can_approve(item, actor)
        item.status = target.value
        item.approved_by, item.approved_at, item.approved_revision = actor.user_id, utcnow(), item.current_revision
        _audit(db, actor, "content.approved", item, revision=item.current_revision, roles=_roles(actor))
        _commit(db)
        return _serialize(_load_item(db, item.id))

    @app.post("/api/content/{item_id}/reject", response_model=ContentOut)
    def reject(item_id: ItemId, payload: ReasonIn, actor: CurrentActor, db: DB) -> ContentOut:
        require(actor, Role.reviewer)
        item = _load_item(db, item_id, for_update=True)
        target = workflow.ensure_transition(item, "reject")
        workflow.check_can_reject(item, actor)
        item.status = target.value
        item.approved_by = item.approved_at = item.approved_revision = None
        _audit(db, actor, "content.rejected", item, revision=item.current_revision, reason=payload.reason)
        _commit(db)
        return _serialize(_load_item(db, item.id))

    @app.post("/api/content/{item_id}/publish", response_model=ContentOut)
    def publish(item_id: ItemId, actor: CurrentActor, db: DB) -> ContentOut:
        require(actor, Role.publisher)
        item = _load_item(db, item_id, for_update=True)
        target = workflow.ensure_transition(item, "publish")
        workflow.check_can_publish(item, actor, settings)
        if item.approved_revision is None or item.approved_revision != item.current_revision:
            raise HTTPException(409, "Approved revision does not match current revision")
        now = utcnow()
        item.status = target.value
        item.published_revision = item.approved_revision
        item.published_by, item.published_at = actor.user_id, now
        item.is_live = True
        # Approval of this revision counts as its clinical review; restart the review cycle.
        item.last_reviewed_at, item.last_reviewed_by = item.approved_at, item.approved_by
        item.review_due_at = _add_months(now, settings.review_cycle_months)
        item.needs_rereview, item.rereview_reason = False, None
        _audit(
            db,
            actor,
            "content.published",
            item,
            revision=item.published_revision,
            approved_by=item.approved_by,
            roles=_roles(actor),
        )
        _commit(db)
        return _serialize(_load_item(db, item.id))

    @app.post("/api/content/{item_id}/withdraw", response_model=ContentOut)
    def withdraw(item_id: ItemId, payload: ReasonIn, actor: CurrentActor, db: DB) -> ContentOut:
        require(actor, Role.publisher)
        item = _load_item(db, item_id, for_update=True)
        if not item.is_live:
            raise HTTPException(409, f"Cannot withdraw content in state '{item.status}'")
        if item.status == Status.published.value:
            item.status = workflow.ensure_transition(item, "withdraw").value
        item.is_live = False
        _audit(db, actor, "content.withdrawn", item, revision=item.published_revision, reason=payload.reason)
        _commit(db)
        return _serialize(_load_item(db, item.id))

    @app.post("/api/content/{item_id}/recall", response_model=ContentOut)
    def recall(item_id: ItemId, payload: ReasonIn, actor: CurrentActor, db: DB) -> ContentOut:
        """Safety withdrawal: hide the live revision immediately and publish a recall notice."""
        require(actor, Role.reviewer, Role.publisher)
        item = _load_item(db, item_id, for_update=True)
        if item.published_revision is None:
            raise HTTPException(409, "Only published content can be recalled")
        if item.status == Status.published.value:
            item.status = Status.withdrawn.value
        item.is_live = False
        db.add(
            ContentRecall(
                item_id=item.id,
                slug=item.slug,
                revision=item.published_revision,
                reason=payload.reason,
                recalled_by=actor.user_id,
            )
        )
        _audit(
            db,
            actor,
            "content.recalled",
            item,
            revision=item.published_revision,
            reason=payload.reason,
            roles=_roles(actor),
        )
        _commit(db)
        return _serialize(_load_item(db, item.id))

    @app.post("/api/content/{item_id}/source-changed", response_model=ContentOut)
    def source_changed(item_id: ItemId, payload: ReasonIn, actor: CurrentActor, db: DB) -> ContentOut:
        """A cited source changed: flag the item for clinical re-review (content stays live)."""
        require(actor, Role.author, Role.reviewer, Role.publisher)
        item = _load_item(db, item_id, for_update=True)
        if not _can_view(actor, item):
            raise HTTPException(404, "Content item not found")
        item.needs_rereview, item.rereview_reason = True, payload.reason
        _audit(db, actor, "content.source_changed", item, revision=item.published_revision, reason=payload.reason)
        _commit(db)
        return _serialize(_load_item(db, item.id))

    @app.post("/api/content/{item_id}/periodic-review", response_model=ContentOut)
    def periodic_review(item_id: ItemId, actor: CurrentActor, db: DB) -> ContentOut:
        """Reviewer attests the live revision is still accurate; restarts the review cycle."""
        require(actor, Role.reviewer)
        item = _load_item(db, item_id, for_update=True)
        if not item.is_live:
            raise HTTPException(409, "Only live content can be re-reviewed")
        workflow.check_can_reject(item, actor)  # same SoD as review: authors cannot review their own content
        now = utcnow()
        item.last_reviewed_at, item.last_reviewed_by = now, actor.user_id
        item.review_due_at = _add_months(now, settings.review_cycle_months)
        item.needs_rereview, item.rereview_reason = False, None
        _audit(db, actor, "content.periodic_review", item, revision=item.published_revision, roles=_roles(actor))
        _commit(db)
        return _serialize(_load_item(db, item.id))

    # ---- AI assistance (OFF by default; drafts only, never changes workflow state) ----------------

    def _ai_provider() -> staff_assist.Provider:
        try:
            return staff_assist.get_provider(settings)
        except staff_assist.AIDisabledError as exc:
            raise HTTPException(403, "AI features are disabled for this deployment") from exc

    def _ai_complete(provider: staff_assist.Provider, prompt: str) -> str:
        try:
            return provider.complete(staff_assist.SYSTEM_PROMPT, prompt)
        except staff_assist.AIProviderError as exc:
            raise HTTPException(502, "AI model endpoint unavailable") from exc

    @app.get("/api/ai/status", response_model=AIStatusOut)
    def ai_status(actor: CurrentActor) -> AIStatusOut:
        if not actor.has(Role.author, Role.reviewer, Role.publisher):
            raise HTTPException(403, "Insufficient role")
        return AIStatusOut.model_validate(staff_assist.status(settings))

    @app.post("/api/content/{item_id}/ai/draft", response_model=ContentOut)
    def ai_draft(item_id: ItemId, payload: AIDraftIn, actor: CurrentActor, db: DB) -> ContentOut:
        """Create a NEW draft revision from an AI suggestion. Same permissions and state rules as a manual
        edit; the result is a draft with ai_assisted provenance that still needs submit/approve/publish."""
        require(actor, Role.author)
        provider = _ai_provider()
        item = _load_item(db, item_id)
        if item.owner_id != actor.user_id and not actor.is_admin:
            if not _can_view(actor, item):
                raise HTTPException(404, "Content item not found")
            raise HTTPException(403, "Only the owner or an admin can edit this item")
        workflow.ensure_transition(item, "edit")
        base_rev = item.current_revision
        rev = next(r for r in item.revisions if r.revision_number == base_rev)
        title = rev.title
        text_out = clean_html(
            _ai_complete(provider, staff_assist.build_prompt("draft", payload.instruction, title, rev.body))
        )
        if not text_out:
            raise HTTPException(502, "AI model returned no usable text")
        db.rollback()  # release the read snapshot; re-check under lock
        item = _load_item(db, item_id, for_update=True)
        if item.current_revision != base_rev:
            raise HTTPException(409, "Content changed while the AI draft was generated; retry")
        target = workflow.ensure_transition(item, "edit")
        item.current_revision += 1
        item.status = target.value
        item.submitted_at = item.submitted_by = None
        item.approved_by = item.approved_at = item.approved_revision = None
        db.add(
            ContentRevision(
                item_id=item.id,
                revision_number=item.current_revision,
                title=title,
                body=text_out[:MAX_BODY],
                metadata_json=dict(rev.metadata_json or {}),
                change_note=f"{staff_assist.AI_LABEL} (requested by {actor.user_id})"[:500],
                created_by=actor.user_id,
                provenance=staff_assist.PROVENANCE_AI,
                ai_model=f"{provider.name}:{settings.ai_model}"[:200],
            )
        )
        _audit(
            db,
            actor,
            "content.ai_draft_created",
            item,
            revision=item.current_revision,
            base_revision=base_rev,
            provider=provider.name,
            model=settings.ai_model,
            endpoint_is_local=settings.ai_endpoint_is_local,
        )
        _commit(db)
        return _serialize(_load_item(db, item.id))

    @app.post("/api/content/{item_id}/ai/summary", response_model=AISummaryOut)
    def ai_summary(item_id: ItemId, actor: CurrentActor, db: DB) -> AISummaryOut:
        """Return an AI summary of the current revision for staff. Not saved and not patient-visible."""
        provider = _ai_provider()
        item = _load_item(db, item_id)
        if not _can_view(actor, item):
            raise HTTPException(404, "Content item not found")
        rev = next(r for r in item.revisions if r.revision_number == item.current_revision)
        summary = plain_text(_ai_complete(provider, staff_assist.build_prompt("summarize", "", rev.title, rev.body)))
        _audit(
            db,
            actor,
            "content.ai_summary_generated",
            item,
            revision=item.current_revision,
            provider=provider.name,
            model=settings.ai_model,
            endpoint_is_local=settings.ai_endpoint_is_local,
        )
        _commit(db)
        return AISummaryOut(text=summary, provider=provider.name, model=settings.ai_model)

    @app.get("/api/review-queue", response_model=list[ReviewQueueOut])
    def review_queue(actor: CurrentActor, db: DB) -> list[ReviewQueueOut]:
        require(actor, Role.reviewer)
        now = utcnow()
        rows = db.scalars(
            select(ContentItem)
            .where(
                ContentItem.is_live.is_(True),
                or_(ContentItem.needs_rereview.is_(True), ContentItem.review_due_at <= now),
            )
            .order_by(ContentItem.review_due_at, ContentItem.id)
        ).all()
        return [
            ReviewQueueOut(
                id=x.id,
                slug=x.slug,
                published_revision=x.published_revision,
                review_due_at=x.review_due_at,
                needs_rereview=x.needs_rereview,
                rereview_reason=x.rereview_reason,
                overdue=x.review_due_at is not None and x.review_due_at <= now,
            )
            for x in rows
        ]

    @app.get("/api/public/recalls", response_model=list[RecallOut])
    def public_recalls(
        db: DB, since: Annotated[datetime | None, Query()] = None, limit: Limit = 100
    ) -> list[ContentRecall]:
        stmt = select(ContentRecall)
        if since is not None:
            if since.tzinfo is None:
                raise HTTPException(422, "since must include a timezone")
            stmt = stmt.where(ContentRecall.recalled_at > since)
        return list(db.scalars(stmt.order_by(ContentRecall.recalled_at, ContentRecall.id).limit(limit)).all())

    @app.get("/api/public/content", response_model=Page[PublicContentOut])
    def public_search(
        db: DB,
        q: Annotated[str | None, Query(max_length=100)] = None,
        topic: Annotated[str | None, Query(max_length=120)] = None,
        limit: Limit = 20,
        offset: Offset = 0,
    ) -> Page[PublicContentOut]:
        stmt = (
            select(ContentItem)
            .join(
                ContentRevision,
                (ContentRevision.item_id == ContentItem.id)
                & (ContentRevision.revision_number == ContentItem.published_revision),
            )
            .where(ContentItem.is_live.is_(True))
        )
        if topic:
            stmt = stmt.where(ContentItem.topic == topic)
        if q and q.strip():
            pattern = f"%{escape_like(q.strip())}%"
            stmt = stmt.where(
                or_(ContentRevision.title.ilike(pattern, escape="\\"), ContentRevision.body.ilike(pattern, escape="\\"))
            )
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = db.scalars(
            stmt.options(selectinload(ContentItem.revisions))
            .order_by(ContentItem.published_at.desc(), ContentItem.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        items = [p for p in (_public(x) for x in rows) if p is not None]
        return Page[PublicContentOut](items=items, total=total, limit=limit, offset=offset)

    @app.get("/api/public/content/{slug}", response_model=PublicContentOut)
    def public_item(slug: SlugPath, db: DB) -> PublicContentOut:
        item = db.scalars(
            select(ContentItem)
            .options(selectinload(ContentItem.revisions))
            .where(ContentItem.slug == slug, ContentItem.is_live.is_(True))
        ).first()
        out = _public(item) if item else None
        if out is None:
            raise HTTPException(404, "Published content not found")
        return out

    @app.get("/api/me", response_model=MeOut)
    def me(actor: CurrentActor) -> MeOut:
        """The caller's identity and effective roles (used by the web UI to tailor navigation)."""
        return MeOut(user_id=actor.user_id, roles=sorted(actor.roles))

    @app.get("/api/templates", response_model=list[TemplateOut])
    def templates(actor: CurrentActor, db: DB) -> list[ContentTemplate]:
        if not actor.roles:
            raise HTTPException(403, "Insufficient role")
        return list(
            db.scalars(
                select(ContentTemplate).where(ContentTemplate.is_active).order_by(ContentTemplate.name).limit(500)
            )
        )

    @app.post("/api/templates", response_model=TemplateOut, status_code=201)
    def create_template(payload: TemplateCreate, actor: CurrentActor, db: DB) -> ContentTemplate:
        require(actor, Role.admin)
        if db.scalar(select(ContentTemplate.id).where(ContentTemplate.name == payload.name)) is not None:
            raise HTTPException(409, "Template already exists")
        obj = ContentTemplate(
            name=payload.name, description=payload.description, metadata_schema=payload.metadata_schema, is_active=True
        )
        db.add(obj)
        db.flush()
        audit_log.append(db, actor.user_id, "template.created", "template", str(obj.id))
        _commit(db)
        return obj

    @app.get("/api/audit", response_model=Page[AuditOut])
    def audit_events(actor: CurrentActor, db: DB, limit: Limit = 100, offset: Offset = 0) -> Page[AuditOut]:
        require(actor, Role.admin)
        from guidopress.models import AuditEvent

        total = db.scalar(select(func.count(AuditEvent.id))) or 0
        rows = db.scalars(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(limit).offset(offset)).all()
        return Page[AuditOut](items=[AuditOut.model_validate(r) for r in rows], total=total, limit=limit, offset=offset)

    @app.get("/api/audit/verify", response_model=AuditVerifyOut)
    def audit_verify(actor: CurrentActor, db: DB) -> AuditVerifyOut:
        require(actor, Role.admin)
        valid, n, bad = audit_log.verify(db)
        return AuditVerifyOut(valid=valid, events_checked=n, first_invalid_seq=bad)
