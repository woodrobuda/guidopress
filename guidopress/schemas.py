from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from guidopress.sanitize import clean_html, is_valid_slug, plain_text, slugify
from guidopress.staff_assist import AI_LABEL, PROVENANCE_AI

MAX_BODY = 200_000
MAX_META_KEYS = 32


def _validate_metadata(v: dict[str, Any]) -> dict[str, Any]:
    if len(v) > MAX_META_KEYS:
        raise ValueError(f"metadata may contain at most {MAX_META_KEYS} keys")
    out: dict[str, Any] = {}
    for k, val in v.items():
        if not isinstance(k, str) or not (1 <= len(k) <= 64) or not k.replace("_", "").replace("-", "").isalnum():
            raise ValueError("metadata keys must be 1-64 chars of [A-Za-z0-9_-]")
        if isinstance(val, str):
            if len(val) > 1000:
                raise ValueError("metadata string values are limited to 1000 chars")
            val = plain_text(val)
        elif not isinstance(val, int | float | bool) and val is not None:
            raise ValueError("metadata values must be scalars")
        out[k] = val
    return out


def _validate_audience(v: list[str]) -> list[str]:
    cleaned: list[str] = []
    for a in v:
        s = plain_text(a)
        if not (1 <= len(s) <= 60):
            raise ValueError("audience labels must be 1-60 characters")
        if s not in cleaned:
            cleaned.append(s)
    return cleaned


class _ContentFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=240)
    body: str = Field(min_length=1, max_length=MAX_BODY)
    topic: str = Field(default="", max_length=120)
    audience: list[str] = Field(default_factory=list, max_length=20)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("title", "topic")
    @classmethod
    def _plain(cls, v: str) -> str:
        return plain_text(v)

    @field_validator("title")
    @classmethod
    def _nonempty(cls, v: str) -> str:
        if not v:
            raise ValueError("title must contain text")
        return v

    @field_validator("body")
    @classmethod
    def _html(cls, v: str) -> str:
        cleaned = clean_html(v)
        if not cleaned:
            raise ValueError("body is empty after sanitisation")
        return cleaned

    @field_validator("audience")
    @classmethod
    def _aud(cls, v: list[str]) -> list[str]:
        return _validate_audience(v)

    @field_validator("metadata")
    @classmethod
    def _meta(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _validate_metadata(v)


class ContentCreate(_ContentFields):
    slug: str | None = Field(default=None, max_length=180)
    template_id: int | None = Field(default=None, ge=1)
    change_note: str = Field(default="Initial draft", max_length=500)

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not is_valid_slug(v):
            raise ValueError("slug must be 2-180 chars of lowercase a-z, 0-9 and single hyphens")
        return v

    @field_validator("change_note")
    @classmethod
    def _note(cls, v: str) -> str:
        return plain_text(v)

    def resolved_slug(self) -> str:
        return self.slug or slugify(self.title)


class ContentUpdate(_ContentFields):
    change_note: str = Field(default="Updated draft", max_length=500)

    @field_validator("change_note")
    @classmethod
    def _note(cls, v: str) -> str:
        return plain_text(v)


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _plain(cls, v: str) -> str:
        v = plain_text(v)
        if not v:
            raise ValueError("reason must contain text")
        return v


class TemplateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    metadata_schema: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name", "description")
    @classmethod
    def _plain(cls, v: str) -> str:
        return plain_text(v)

    @field_validator("metadata_schema")
    @classmethod
    def _meta(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _validate_metadata(v)


class RevisionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    revision_number: int
    title: str
    body: str
    metadata_json: dict[str, Any]
    change_note: str
    created_by: str
    created_at: datetime
    provenance: str = "human"
    ai_model: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def ai_label(self) -> str | None:
        return AI_LABEL if self.provenance == PROVENANCE_AI else None


class ContentOut(BaseModel):
    id: int
    slug: str
    status: str
    owner_id: str
    topic: str
    audience: list[str]
    current_revision: int
    approved_revision: int | None
    published_revision: int | None
    approved_by: str | None
    created_at: datetime
    updated_at: datetime
    revision: RevisionOut
    is_live: bool = False
    review_due_at: datetime | None = None
    last_reviewed_at: datetime | None = None
    needs_rereview: bool = False
    published_at: datetime | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def ai_assisted(self) -> bool:
        return self.revision.provenance == PROVENANCE_AI


class MeOut(BaseModel):
    user_id: str
    roles: list[str]


class PublicContentOut(BaseModel):
    slug: str
    title: str
    topic: str
    audience: list[str]
    revision: int
    body: str
    metadata: dict[str, Any]
    published_at: datetime | None
    last_reviewed_at: datetime | None = None


class TemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: str
    metadata_schema: dict[str, Any]
    is_active: bool


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    seq: int
    actor_id: str
    action: str
    object_type: str
    object_id: str
    details: dict[str, Any]
    created_at: datetime
    prev_hash: str
    hash: str


class AuditVerifyOut(BaseModel):
    valid: bool
    events_checked: int
    first_invalid_seq: int | None = None


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class RecallOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    slug: str
    revision: int
    reason: str
    recalled_at: datetime


class ReviewQueueOut(BaseModel):
    id: int
    slug: str
    published_revision: int | None
    review_due_at: datetime | None
    needs_rereview: bool
    rereview_reason: str | None
    overdue: bool


class AIDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    instruction: str = Field(default="", max_length=1000)

    @field_validator("instruction")
    @classmethod
    def _plain(cls, v: str) -> str:
        return plain_text(v)


class AIStatusOut(BaseModel):
    ai_features: Literal["enabled", "disabled"]
    enabled: bool
    provider: str | None
    model: str | None
    endpoint_is_local: bool
    label: str
    notice: str


class AISummaryOut(BaseModel):
    text: str
    label: str = AI_LABEL
    ai_generated: Literal[True] = True
    status: Literal["draft"] = "draft"
    provider: str
    model: str
