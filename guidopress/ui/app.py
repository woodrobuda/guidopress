# Copyright 2026 Roy Woods
"""guidopress web UI: drafts, editing, submission, review queue, approve/reject, publish, preview, calendar.

Every action goes through the existing JSON API as the signed-in user, so OIDC roles, the "authors only see
their own items" rule, separation of duties and the hash-chained audit log apply exactly as for API clients.
The UI does not import the AI layer and works the same whether ``REPO_AI_*`` is enabled or not.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from markupsafe import Markup
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.types import ASGIApp

from guidopress.config import get_settings
from guidopress.sanitize import clean_html
from guidopress.ui.kit import (
    LOOPBACK_HOSTS,
    ApiClient,
    Ctx,
    LoginMode,
    NavItem,
    UIConfig,
    UIError,
    UIKit,
    UIUser,
    redirect,
    require_confirmation,
)

HERE = Path(__file__).resolve().parent
EDITABLE = {"draft", "rejected", "withdrawn", "published"}
STATUSES = ("draft", "in_review", "rejected", "approved", "published", "withdrawn")
MAX_LIST = 1000


def _authoring(u: UIUser) -> bool:
    return u.has("author", "admin")


def _reviewing(u: UIUser) -> bool:
    return u.has("reviewer", "admin")


def _publishing(u: UIUser) -> bool:
    return u.has("publisher", "admin")


NAV = (
    NavItem("/", "Overview", lambda u: True),
    NavItem("/content", "Content", lambda u: u.has("author", "reviewer", "publisher", "admin")),
    NavItem("/content/new", "New draft", _authoring),
    NavItem("/review", "Review queue", _reviewing),
    NavItem("/publish", "Publishing", _publishing),
    NavItem("/calendar", "Calendar", lambda u: u.has("author", "reviewer", "publisher", "admin")),
    NavItem("/audit", "Audit", lambda u: u.has("admin")),
)


async def whoami(api: ApiClient) -> UIUser:
    me = await api.call("GET", "/api/me")
    return UIUser(user_id=str(me["user_id"]), roles=frozenset(me["roles"]))


def _dev_headers(form: Mapping[str, str]) -> dict[str, str]:
    return {"x-dev-user": form.get("user", "").strip()[:255], "x-dev-role": form.get("role", "").strip()[:255]}


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _preview(body: str) -> Markup:
    # Bodies are allow-list sanitised by the API on write; sanitise again on output (defence in depth).
    return Markup(clean_html(body))  # noqa: S704  # nosec B704


async def _all_content(api: ApiClient, status: str | None = None) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    while len(items) < MAX_LIST:
        page = await api.call("GET", "/api/content", params={"limit": 100, "offset": len(items), "status": status})
        items += page["items"]
        if len(items) >= page["total"] or not page["items"]:
            break
    return items


def _payload(form: Mapping[str, str]) -> dict[str, Any]:
    audience = [a.strip() for a in form.get("audience", "").split(",") if a.strip()]
    data: dict[str, Any] = {
        "title": form.get("title", ""),
        "body": form.get("body", ""),
        "topic": form.get("topic", ""),
        "audience": audience,
    }
    if form.get("change_note", "").strip():
        data["change_note"] = form["change_note"]
    return data


# ---------------------------------------------------------------------------------------------------- pages
async def overview(ctx: Ctx) -> Response:
    counts: dict[str, int] = {}
    if ctx.user.has("author", "reviewer", "publisher", "admin"):
        for status in STATUSES:
            page = await ctx.api.call("GET", "/api/content", params={"limit": 1, "status": status})
            counts[status] = page["total"]
    due = len(await ctx.api.call("GET", "/api/review-queue")) if _reviewing(ctx.user) else None
    return ctx.render("overview.html", "Overview", counts=counts, due=due)


async def content_list(ctx: Ctx) -> Response:
    status = ctx.request.query_params.get("status") or None
    if status is not None and status not in STATUSES:
        raise UIError(400, "Unknown status filter.")
    items = await _all_content(ctx.api, status)
    return ctx.render("content_list.html", "Content", items=items, status_filter=status or "", statuses=STATUSES)


async def content_new(ctx: Ctx) -> Response:
    templates = await ctx.api.call("GET", "/api/templates")
    if ctx.request.method == "POST":
        data = _payload(ctx.form)
        if ctx.form.get("slug", "").strip():
            data["slug"] = ctx.form["slug"].strip()
        if ctx.form.get("template_id", "").isdigit():
            data["template_id"] = int(ctx.form["template_id"])
        item = await ctx.api.call("POST", "/api/content", json=data)
        ctx.flash("Draft created.", "ok")
        return redirect(f"/content/{item['id']}")
    return ctx.render("content_form.html", "New draft", item=None, templates=templates)


async def content_view(ctx: Ctx) -> Response:
    item_id = ctx.path_int("item_id")
    item = await ctx.api.call("GET", f"/api/content/{item_id}")
    revisions = await ctx.api.call("GET", f"/api/content/{item_id}/revisions")
    u = ctx.user
    owner = item["owner_id"] == u.user_id or u.has("admin")
    actions = {
        "edit": _authoring(u) and owner and item["status"] in EDITABLE,
        "submit": _authoring(u) and owner and item["status"] == "draft",
        "review": _reviewing(u) and item["status"] == "in_review",
        "publish": _publishing(u) and item["status"] == "approved",
        "withdraw": _publishing(u) and item["is_live"],
        "recall": u.has("reviewer", "publisher", "admin")
        and item["published_revision"] is not None
        and item["is_live"],
        "periodic": _reviewing(u) and item["is_live"],
        "source": item["is_live"] and not item["needs_rereview"],
    }
    return ctx.render(
        "content_view.html",
        item["revision"]["title"],
        item=item,
        revisions=list(reversed(revisions)),
        actions=actions,
        preview=_preview(item["revision"]["body"]),
    )


async def content_preview(ctx: Ctx) -> Response:
    item_id = ctx.path_int("item_id")
    item = await ctx.api.call("GET", f"/api/content/{item_id}")
    return ctx.render(
        "content_preview.html",
        "Preview: " + item["revision"]["title"],
        item=item,
        preview=_preview(item["revision"]["body"]),
    )


async def content_edit(ctx: Ctx) -> Response:
    item_id = ctx.path_int("item_id")
    item = await ctx.api.call("GET", f"/api/content/{item_id}")
    if ctx.request.method == "POST":
        await ctx.api.call("PUT", f"/api/content/{item_id}", json=_payload(ctx.form))
        ctx.flash("Saved as a new draft revision.", "ok")
        return redirect(f"/content/{item_id}")
    if not (_authoring(ctx.user) and (item["owner_id"] == ctx.user.user_id or ctx.user.has("admin"))):
        raise UIError(403, "Only the owner or an admin can edit this item.")
    return ctx.render("content_form.html", "Edit draft", item=item, templates=[])


ACTIONS: dict[str, tuple[str, bool | None, str]] = {
    # action: (API path suffix, reason: True=required / False=confirm only / None=no confirmation, message)
    "submit": ("submit", None, "Submitted for review."),
    "approve": ("approve", False, "Approved. A publisher can now publish it."),
    "reject": ("reject", True, "Rejected and returned to the author."),
    "publish": ("publish", False, "Published."),
    "withdraw": ("withdraw", True, "Withdrawn from the public site."),
    "recall": ("recall", True, "Recalled. A recall notice was published."),
    "source-changed": ("source-changed", True, "Flagged for clinical re-review."),
    "periodic-review": ("periodic-review", False, "Periodic review recorded; the review cycle restarted."),
}


async def content_action(ctx: Ctx) -> Response:
    item_id = ctx.path_int("item_id")
    action = ctx.request.path_params["action"]
    if action not in ACTIONS:
        raise UIError(404, "Unknown action.")
    suffix, needs_reason, message = ACTIONS[action]
    body: dict[str, str] | None = None
    if needs_reason is not None:
        reason = require_confirmation(ctx.form, reason_required=needs_reason)
        if needs_reason:
            body = {"reason": reason}
    await ctx.api.call("POST", f"/api/content/{item_id}/{suffix}", json=body)
    ctx.flash(message, "ok")
    return redirect(f"/content/{item_id}")


async def review_queue(ctx: Ctx) -> Response:
    if not _reviewing(ctx.user):
        raise UIError(403, "Your role does not allow this page or action.")
    pending = await _all_content(ctx.api, "in_review")
    periodic = await ctx.api.call("GET", "/api/review-queue")
    return ctx.render("review_queue.html", "Review queue", pending=pending, periodic=periodic)


async def publish_queue(ctx: Ctx) -> Response:
    if not _publishing(ctx.user):
        raise UIError(403, "Your role does not allow this page or action.")
    approved = await _all_content(ctx.api, "approved")
    live = [i for i in await _all_content(ctx.api, "published") if i["is_live"]]
    return ctx.render("publish_queue.html", "Publishing", approved=approved, live=live)


def _month(value: str | None) -> date:
    if not value:
        today = datetime.now(UTC).date()
        return today.replace(day=1)
    try:
        parsed = datetime.strptime(value, "%Y-%m").date()
    except ValueError as exc:
        raise UIError(400, "Use a month in the form YYYY-MM.") from exc
    if not 2000 <= parsed.year <= 2100:
        raise UIError(400, "Use a month between 2000 and 2100.")
    return parsed


async def publication_calendar(ctx: Ctx) -> Response:
    first = _month(ctx.request.query_params.get("month"))
    items = await _all_content(ctx.api)
    events: dict[int, list[dict[str, Any]]] = {}
    for item in items:
        for kind, key in (("published", "published_at"), ("review due", "review_due_at")):
            when = _parse_dt(item.get(key))
            if when and when.year == first.year and when.month == first.month:
                events.setdefault(when.day, []).append({"kind": kind, "item": item})
    weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(first.year, first.month)
    prev_m = date(first.year - (first.month == 1), (first.month - 2) % 12 + 1, 1)
    next_m = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    return ctx.render(
        "calendar.html",
        "Publication calendar",
        month=first,
        weeks=weeks,
        events=events,
        prev=prev_m.strftime("%Y-%m"),
        next=next_m.strftime("%Y-%m"),
        days=("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    )


async def audit(ctx: Ctx) -> Response:
    page = await ctx.api.call("GET", "/api/audit", params={"limit": 100})
    verify = await ctx.api.call("GET", "/api/audit/verify")
    return ctx.render("audit.html", "Audit log", events=page["items"], total=page["total"], verify=verify)


def create_ui_app(
    api_app: ASGIApp | None = None, allowed_hosts: frozenset[str] = LOOPBACK_HOSTS, secure_cookies: bool = False
) -> Starlette:
    settings = get_settings()
    if api_app is None:
        from guidopress.main import create_app

        api_app = create_app()
    kit = UIKit(
        UIConfig(
            title="Guidopress",
            api_app=api_app,
            template_dir=HERE / "templates",
            static_css=HERE / "static" / "ui.css",
            whoami=whoami,
            login=LoginMode(
                dev_enabled=settings.allow_dev_identity and not settings.is_production,
                dev_fields=(("user", "User id"), ("role", "Role(s), comma separated")),
                dev_headers=_dev_headers,
            ),
            nav=NAV,
            banner="Synthetic data only. Patient education content workflow; not clinical advice.",
            allowed_hosts=allowed_hosts,
            secure_cookies=secure_cookies,
        )
    )
    kit.page("/", overview)
    kit.page("/content", content_list)
    kit.page("/content/new", content_new, ("GET", "POST"))
    kit.page("/content/{item_id}", content_view)
    kit.page("/content/{item_id}/preview", content_preview)
    kit.page("/content/{item_id}/edit", content_edit, ("GET", "POST"))
    kit.page("/content/{item_id}/{action}", content_action, ("POST",), name="/content/{item_id}/action")
    kit.page("/review", review_queue)
    kit.page("/publish", publish_queue)
    kit.page("/calendar", publication_calendar)
    kit.page("/audit", audit)
    return kit.build()
