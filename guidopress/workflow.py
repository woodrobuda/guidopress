"""Explicit content state machine and separation-of-duties rules."""

from __future__ import annotations

from fastapi import HTTPException

from guidopress.auth import Actor
from guidopress.config import Settings
from guidopress.models import ContentItem, Status

TRANSITIONS: dict[str, dict[Status, frozenset[Status]]] = {
    "edit": {
        Status.draft: frozenset({Status.draft}),
        Status.rejected: frozenset({Status.draft}),
        Status.withdrawn: frozenset({Status.draft}),
        # Drafting an update to live content; the published revision stays visible until the update is
        # approved and published.
        Status.published: frozenset({Status.draft}),
    },
    "submit": {Status.draft: frozenset({Status.in_review})},
    "approve": {Status.in_review: frozenset({Status.approved})},
    "reject": {Status.in_review: frozenset({Status.rejected})},
    "publish": {Status.approved: frozenset({Status.published})},
    "withdraw": {Status.published: frozenset({Status.withdrawn})},
}

TARGET: dict[str, Status] = {
    "edit": Status.draft,
    "submit": Status.in_review,
    "approve": Status.approved,
    "reject": Status.rejected,
    "publish": Status.published,
    "withdraw": Status.withdrawn,
}


def ensure_transition(item: ContentItem, action: str) -> Status:
    current = Status(item.status)
    allowed = TRANSITIONS[action]
    if current not in allowed:
        raise HTTPException(409, f"Cannot {action} content in state '{current.value}'")
    return TARGET[action]


def _authors(item: ContentItem) -> set[str]:
    ids = {item.owner_id}
    ids.update(r.created_by for r in item.revisions)
    return ids


def check_can_approve(item: ContentItem, actor: Actor) -> None:
    # Applies to admins too: nobody approves content they wrote.
    if actor.user_id in _authors(item):
        raise HTTPException(403, "Separation of duties: authors cannot approve their own content")
    if item.submitted_by == actor.user_id:
        raise HTTPException(403, "Separation of duties: submitter cannot approve")


def check_can_reject(item: ContentItem, actor: Actor) -> None:
    if actor.user_id in _authors(item):
        raise HTTPException(403, "Separation of duties: authors cannot review their own content")
    if item.submitted_by == actor.user_id:
        raise HTTPException(403, "Separation of duties: submitter cannot review their own submission")


def check_can_publish(item: ContentItem, actor: Actor, settings: Settings) -> None:
    if settings.sod_reviewer_cannot_publish and item.approved_by == actor.user_id:
        raise HTTPException(403, "Separation of duties: the approver cannot also publish")
    if settings.sod_author_cannot_publish and actor.user_id in _authors(item):
        raise HTTPException(403, "Separation of duties: authors cannot publish their own content")
