from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    false,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

from guidopress.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Always stores/returns timezone-aware UTC datetimes (SQLite drops tzinfo otherwise)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetimes are not accepted; use timezone-aware UTC")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class Status(StrEnum):
    draft = "draft"
    in_review = "in_review"
    rejected = "rejected"
    approved = "approved"
    published = "published"
    withdrawn = "withdrawn"


class ImmutableRecordError(RuntimeError):
    pass


class ContentTemplate(Base):
    __tablename__ = "content_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    description: Mapped[str] = mapped_column(String(500), default="")
    metadata_schema: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ContentItem(Base):
    __tablename__ = "content_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(180), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(30), default=Status.draft.value, index=True)
    owner_id: Mapped[str] = mapped_column(String(255), index=True)
    topic: Mapped[str] = mapped_column(String(120), default="", index=True)
    audience: Mapped[list[str]] = mapped_column(JSON, default=list)
    template_id: Mapped[int | None] = mapped_column(ForeignKey("content_templates.id"), nullable=True)
    current_revision: Mapped[int] = mapped_column(Integer, default=1)
    published_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow, index=True)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    submitted_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    approved_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # Patient-visible state is separate from the working-copy status: while an update is drafted and reviewed,
    # patients keep seeing the previously published revision. Withdrawal and safety recall clear it at once.
    is_live: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True)
    # Periodic review cycle and re-review on cited-source change.
    review_due_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True, index=True)
    last_reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_reviewed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    needs_rereview: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    rereview_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    revisions: Mapped[list[ContentRevision]] = relationship(
        back_populates="item", order_by="ContentRevision.revision_number", passive_deletes="all"
    )


class ContentRevision(Base):
    """Immutable once written (enforced by ORM listeners and, on PostgreSQL, a trigger)."""

    __tablename__ = "content_revisions"
    __table_args__ = (UniqueConstraint("item_id", "revision_number", name="uq_revision_item_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("content_items.id", ondelete="RESTRICT"), index=True)
    revision_number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(240))
    body: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    change_note: Mapped[str] = mapped_column(String(500), default="")
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # Provenance: "human" or "ai_assisted". Set server-side only; never accepted from API input.
    provenance: Mapped[str] = mapped_column(String(30), default="human", server_default="human")
    ai_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    item: Mapped[ContentItem] = relationship(back_populates="revisions")


class RoleAssignment(Base):
    """Server-side role grants keyed by (issuer, subject). Complements IdP claim mapping."""

    __tablename__ = "role_assignments"
    __table_args__ = (UniqueConstraint("issuer", "subject", "role", name="uq_role_assignment"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    issuer: Mapped[str] = mapped_column(String(500))
    subject: Mapped[str] = mapped_column(String(255), index=True)
    role: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class AuditEvent(Base):
    """Append-only, hash-chained audit record."""

    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    actor_id: Mapped[str] = mapped_column(String(255), index=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    object_type: Mapped[str] = mapped_column(String(80))
    object_id: Mapped[str] = mapped_column(String(80))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)


class AuditChainHead(Base):
    """Single-row table locked FOR UPDATE to serialise audit appends."""

    __tablename__ = "audit_chain_head"
    id: Mapped[int] = mapped_column(primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    last_hash: Mapped[str] = mapped_column(String(64))


def _block(kind: str):  # type: ignore[no-untyped-def]
    def _raise(mapper, connection, target):  # type: ignore[no-untyped-def]
        raise ImmutableRecordError(f"{target.__class__.__name__} records are immutable ({kind} blocked)")

    return _raise


class ContentRecall(Base):
    """Append-only record of a safety withdrawal (recall). Published in the public recall feed."""

    __tablename__ = "content_recalls"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("content_items.id", ondelete="RESTRICT"), index=True)
    slug: Mapped[str] = mapped_column(String(180), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(500))
    recalled_by: Mapped[str] = mapped_column(String(255))
    recalled_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


for _cls in (ContentRevision, AuditEvent, ContentRecall):
    event.listen(_cls, "before_update", _block("update"))
    event.listen(_cls, "before_delete", _block("delete"))
