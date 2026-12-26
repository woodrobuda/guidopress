# Design decisions and data model

## Key decisions

| Decision | Rationale |
|---|---|
| Keep Python/FastAPI + SQLAlchemy 2 | Continuity with the starter; strong typing via Pydantic; mature security libraries. |
| App factory (`create_app`) + `uvicorn --factory` | Configuration is validated when the process starts, so unsafe config aborts startup rather than serving. |
| OIDC bearer tokens validated locally against JWKS | No session state; standard IdPs (Entra ID, Keycloak, Okta, Auth0). Asymmetric algorithms only, pinned in config; the JWK's declared `alg` must match the header. |
| Roles mapped server-side | Token claim values are only honoured if present in `ROLE_MAPPING` (IdP group → app role). DB `role_assignments` keyed by **(issuer, subject)** add grants. Raw `"admin"` in a token grants nothing. |
| Explicit transition table | Reviewable in one place; every action checks it; invalid transitions → 409. |
| Separation of duties applies to admins | Admin is a superset of roles, not an exemption from four-eyes rules. |
| Approval bound to revision | `approved_revision` must equal `current_revision` at publish time. |
| Live revision separate from working status | `is_live` controls what the public API serves. An update to live content is drafted, reviewed and approved while patients keep the prior approved revision; only publish swaps it. |
| Safety recall | A recall hides live content at once, is recorded append-only (`content_recalls`), and is exposed in a public feed so consumers can hide pinned copies and alert care teams. |
| Review cycle | Publishing sets `review_due_at` (`REVIEW_CYCLE_MONTHS`, default 12). A cited-source change flags re-review. Reviews and approvals are audited with the actor's roles. Existing published items are flagged for re-review by migration 0002. |
| Revisions are append-only | ORM guards, DB triggers (PostgreSQL) and DB grants enforce it at three layers. |
| Hash-chained audit log in the same transaction | Audit cannot be skipped by a successful state change; chain detects edits/deletes/truncation. A single chain-head row serialises appends. |
| Sanitise on write (nh3 allow-list) | Stored content is safe for any consumer; consumers should still output-encode plain-text fields. |
| Pagination envelope | Bounded responses; `total` for UIs. |
| Pure-ASGI middleware | Works for streaming bodies; minimal overhead; no reliance on `BaseHTTPMiddleware`. |
| In-process rate limiter | Zero-dependency baseline; documented that production should also limit at the gateway (per-replica limits). |
| Alembic only (no `create_all`) | Reviewable, reversible schema changes; DB-specific hardening lives in migrations. |

## Data model

```mermaid
erDiagram
    content_templates ||--o{ content_items : "optional template"
    content_items ||--|{ content_revisions : "has (append-only)"
    content_templates {
      int id PK
      string name UK
      string description
      json metadata_schema
      bool is_active
      timestamptz created_at
    }
    content_items {
      int id PK
      string slug UK
      string status
      string owner_id
      string topic
      json audience
      int template_id FK
      int current_revision
      int approved_revision
      int published_revision
      string submitted_by
      string approved_by
      string published_by
      timestamptz created_at
      timestamptz updated_at
      timestamptz submitted_at
      timestamptz approved_at
      timestamptz published_at
    }
    content_revisions {
      int id PK
      int item_id FK "ON DELETE RESTRICT"
      int revision_number "UK with item_id"
      string title
      text body "sanitised HTML"
      json metadata_json
      string change_note
      string created_by
      timestamptz created_at
    }
    audit_events {
      int id PK
      int seq UK
      string actor_id
      string action
      string object_type
      string object_id
      json details
      timestamptz created_at
      string prev_hash
      string hash UK
    }
    audit_chain_head {
      int id PK "always 1"
      int seq
      string last_hash
    }
    role_assignments {
      int id PK
      string issuer
      string subject
      string role
      timestamptz created_at
    }
```

## Identity values

`owner_id`, `created_by`, `approved_by` etc. hold the token subject (`sub` by default; configurable via
`OIDC_SUBJECT_CLAIM`). Dev-mode identities are prefixed `dev:` so they can never collide with real subjects.

## Audit hash

`hash = SHA-256(canonical_json({seq, actor_id, action, object_type, object_id, details, created_at(ISO, µs), prev_hash}))`
with sorted keys and compact separators. Audit `details` never contain content bodies; only revision
numbers and short reasons.

## Error semantics

| Status | Meaning |
|---|---|
| 401 | Missing/invalid/expired token (with `WWW-Authenticate: Bearer`) |
| 403 | Authenticated but role or SoD rule forbids the action |
| 404 | Not found **or** not visible to caller |
| 409 | Invalid state transition, conflict (slug, concurrent revision) |
| 413 / 429 | Body too large / rate limited |
| 422 | Validation error (no input echo) |
| 503 | Identity provider not configured / DB not ready |
