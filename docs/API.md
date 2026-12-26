# API reference

All authenticated endpoints require `Authorization: Bearer <JWT>` (see README → Security model).
JSON in/out. Timestamps are ISO-8601 UTC. List endpoints return:

```json
{"items": [...], "total": 42, "limit": 50, "offset": 0}
```
`limit` 1–100, `offset` ≥ 0.

## Content (staff)

| Method & path | Roles | Notes |
|---|---|---|
| `POST /api/content` | author | Create draft (revision 1). `slug` optional (derived from title). |
| `GET /api/content?status=&limit=&offset=` | author (own), reviewer, publisher | Ordered by `updated_at` desc. |
| `GET /api/content/{id}` | owner, reviewer, publisher | 404 if not visible. |
| `GET /api/content/{id}/revisions` | owner, reviewer, publisher | Full immutable history. |
| `PUT /api/content/{id}` | owner or admin | Allowed from `draft`, `rejected`, `withdrawn`, `published`; creates a new revision; resets to `draft`. Editing live content does **not** change what the public API serves: the previously published revision stays live until the update is approved and published. |
| `POST /api/content/{id}/submit` | owner or admin | `draft` → `in_review`. |
| `POST /api/content/{id}/approve` | reviewer | `in_review` → `approved`. SoD applies. |
| `POST /api/content/{id}/reject` | reviewer | Body `{"reason": "..."}`. `in_review` → `rejected`. |
| `POST /api/content/{id}/publish` | publisher | `approved` → `published`. SoD applies. |
| `POST /api/content/{id}/withdraw` | publisher | Body `{"reason": "..."}`. Requires live content; hides it from the public API. `published` → `withdrawn` (a pending update keeps its working status). |
| `POST /api/content/{id}/recall` | reviewer or publisher | Body `{"reason": "..."}`. **Safety withdrawal:** hides the live revision immediately (even with an update in progress), writes an append-only recall record, and lists it in `GET /api/public/recalls`. |
| `POST /api/content/{id}/source-changed` | author (own), reviewer, publisher | Body `{"reason": "..."}`. Flags the item for clinical re-review; content stays live. |
| `POST /api/content/{id}/periodic-review` | reviewer (not an author) | Attests the live revision is still accurate; restarts the review cycle and clears the re-review flag. |
| `GET /api/review-queue` | reviewer | Live items whose review is due (`review_due_at` passed) or flagged for re-review. |

### Create / update body
```json
{
  "slug": "heart-health-basics",
  "title": "Heart health basics",
  "body": "<p>Synthetic <strong>example</strong> text.</p>",
  "topic": "cardiology",
  "audience": ["patient", "carer"],
  "template_id": 1,
  "metadata": {"reading_level": "plain", "review_months": 12},
  "change_note": "Initial draft"
}
```
(`slug`, `template_id` only on create.)

### Content response
```json
{
  "id": 1, "slug": "heart-health-basics", "status": "draft", "owner_id": "a1b2…",
  "topic": "cardiology", "audience": ["patient"], "current_revision": 1,
  "approved_revision": null, "published_revision": null, "approved_by": null,
  "created_at": "2026-10-31T18:00:00Z", "updated_at": "2026-10-31T18:00:00Z",
  "revision": {"revision_number": 1, "title": "…", "body": "…", "metadata_json": {}, "change_note": "…",
               "created_by": "a1b2…", "created_at": "…"}
}
```

## Templates

| Method & path | Roles |
|---|---|
| `GET /api/templates` | any recognised role |
| `POST /api/templates` `{"name","description","metadata_schema"}` | admin |

## Public read API (no auth, rate limited)

| Method & path | Notes |
|---|---|
| `GET /api/public/content?q=&topic=&limit=&offset=` | Published items only; `q` (≤ 100 chars) matched literally against published title/body. |
| `GET /api/public/content/{slug}` | 404 unless live. Includes `last_reviewed_at`. |
| `GET /api/public/recalls?since=&limit=` | Safety recalls `{slug, revision, reason, recalled_at}`, oldest first. `since` must be timezone-aware. Consumers (staffmissive) poll this to hide recalled content and alert care teams. |

Response item:
```json
{"slug": "…", "title": "…", "topic": "…", "audience": ["patient"], "revision": 2,
 "body": "<p>…</p>", "metadata": {}, "published_at": "…"}
```
Consumers should store `revision` with any delivery record.

## AI assistance (optional; disabled unless `AI_ENABLED=true`, see [AI.md](AI.md))

| Method | Path | Role | Notes |
|---|---|---|---|
| GET | `/api/ai/status` | author/reviewer/publisher/admin | `ai_features` enabled/disabled, provider, model, `endpoint_is_local`, label |
| POST | `/api/content/{id}/ai/draft` | owner author or admin | Body `{"instruction": str}`. Creates a draft revision with `provenance: "ai_assisted"`; 403 when AI is disabled, 409 if not editable, 502 on model error |
| POST | `/api/content/{id}/ai/summary` | anyone who can view the item | Returns `{text, label, ai_generated: true, status: "draft", provider, model}`; not stored |

Revisions include `provenance` (`human`/`ai_assisted`), `ai_model` and `ai_label`; items include `ai_assisted`.

## Audit (admin)

| Method & path | Notes |
|---|---|
| `GET /api/audit?limit=&offset=` | Newest first; includes `seq`, `prev_hash`, `hash`. |
| `GET /api/audit/verify` | `{"valid": true, "events_checked": 123, "first_invalid_seq": null}` |

## Operational

`GET /health` (liveness), `GET /ready` (DB check; 503 when unavailable). OpenAPI at `/docs` in development/test only.

## Errors
See [DESIGN.md → Error semantics](DESIGN.md#error-semantics).
