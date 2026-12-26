# Security hardening

## Authentication (`guidopress/auth.py`)
- `Authorization: Bearer <JWT>` only. Token length capped at 8 KiB.
- Header `alg` must be in `OIDC_ALGORITHMS` (asymmetric only: RS/PS/ES/EdDSA; `none` and `HS*` are rejected by config validation).
- Key looked up by `kid` in a cached JWKS (`OIDC_JWKS_CACHE_SECONDS`, default 600 s). Unknown `kid` triggers at most one refetch per 30 s. Fetch failures keep last-known-good keys. Keys with `use=enc` are ignored. If the JWK declares `alg`, it must equal the header.
- Claims: `iss`, `aud`, `exp`, `iat`, subject required; `nbf` verified; leeway `OIDC_LEEWAY_SECONDS` (≤ 120, default 30).
- Every verification failure → 401 (never 500).
- Roles: values at `OIDC_ROLES_CLAIM` (dotted path, list or space-separated string) mapped via `ROLE_MAPPING`; unmapped values ignored. Plus `role_assignments` rows for the configured issuer.
- Dev identity (`X-Dev-User`/`X-Dev-Role`): only when `ALLOW_DEV_IDENTITY=true` **and** `APP_ENV` ∈ {development, test}; any other combination raises `ConfigError` at startup. A Bearer token always takes precedence. Dev subjects are prefixed `dev:`.

## Configuration fail-closed rules (`guidopress/config.py`)
In `APP_ENV=production` (the default) the service refuses to start unless: dev identity off; OIDC issuer, audience and **https** JWKS URL set; no `*` CORS origin; non-SQLite DB. OpenAPI docs are disabled in production.

## Authorization
- Role checks per endpoint; admin is a superset role.
- Separation of duties (also for admins): approver ∉ {owner, revision authors, submitter}; reviewers can't reject their own content; publisher ≠ approver (`SOD_REVIEWER_CANNOT_PUBLISH`) and ∉ authors (`SOD_AUTHOR_CANNOT_PUBLISH`).
- Object-level: authors only see/edit their own items; invisible items are 404.

## Input handling
- Pydantic models with `extra="forbid"`, strict lengths (title 240, body 200 000, topic 120, reason/note 500, ≤ 20 audience labels, ≤ 32 scalar metadata keys).
- `body` → nh3 allow-list (no scripts, styles, event handlers, iframes, forms, comments; links https/mailto only with `rel="noopener noreferrer nofollow"`).
- Plain-text fields: tags stripped, entities decoded once, `<`/`>` removed, control chars removed, whitespace collapsed.
- Slugs: `^[a-z0-9]+(?:-[a-z0-9]+)*$`, 2–180 chars, enforced on body and path; auto-generated with Unicode → ASCII folding.
- Search: LIKE metacharacters escaped; `q` ≤ 100 chars; only published revisions searched.

## HTTP layer (`guidopress/middleware.py`)
- Headers: `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'` (relaxed only for `/docs` in dev), `Strict-Transport-Security: max-age=63072000; includeSubDomains; preload` (non-dev), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, `Cross-Origin-Resource-Policy`, `Cache-Control: no-store`; `Server` header removed.
- CORS: explicit origin list, no credentials, limited methods/headers. Disabled when list is empty.
- TrustedHost allow-list (`TRUSTED_HOSTS`).
- Request body limit (`MAX_REQUEST_BYTES`, default 512 KiB) on declared length and streamed bytes.
- Rate limiting per client IP: API and public buckets separately; 429 with `Retry-After`. Per-process; add gateway limits in production.
- Errors: 500 → `{"detail":"Internal server error"}`; validation errors don't echo input.

## Logging
JSON lines with an allow-list of fields: timestamp, level, logger, event, request id, method, **route template** (e.g. `/api/public/content/{slug}`), status, duration. Never logged: bodies, query strings, tokens, headers, exception messages/tracebacks (only exception type). Uvicorn's access log is disabled in favour of this.

## Data layer
- Alembic migrations only. Timestamps are timezone-aware UTC everywhere.
- Revisions and audit events: ORM guards + PostgreSQL triggers (UPDATE/DELETE/TRUNCATE) + no UPDATE/DELETE grants for runtime role.
- Audit hash chain; `GET /api/audit/verify` (admin) recomputes it.

### Least-privilege PostgreSQL roles
| Role | Privileges | Used by |
|---|---|---|
| `postgres` (superuser) | everything | bootstrap only; password in a secret; never used by the app |
| `guidopress_migrator` | owns schema objects, `CREATE` on schema | one-shot `migrate` job |
| `guidopress_app` | `SELECT, INSERT, UPDATE` on items/templates/chain head; `SELECT, INSERT` on revisions & audit; `SELECT` on role_assignments; no DDL, no DELETE/TRUNCATE | API |

`REVOKE ALL ON SCHEMA public FROM PUBLIC` and DB `CONNECT` limited to the two roles. Use TLS (`sslmode=verify-full`) to the database in production.

## Container
Digest-pinned `python:3.12-slim-bookworm`, multi-stage, hash-checked install, non-root UID 10001, code owned by root (not writable), compatible with `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges`, healthcheck, `--no-server-header`.

## Supply chain / CI
Hash-pinned requirements (pip-tools); SHA-pinned GitHub Actions with `permissions: contents: read`; ruff, mypy `--strict`, bandit, pip-audit `--strict`, pytest with coverage gate (90%), CodeQL (python + actions, security-extended), PostgreSQL migration + append-only check; Dependabot for pip, Actions, Docker, compose.

## Operational checklist
- Short-lived access tokens (≤ 10 min) at the IdP; audience dedicated to this API.
- TLS everywhere; HSTS at the edge too.
- Gateway rate limits and WAF in front of `/api/public`.
- Schedule `/api/audit/verify` and alert on `valid=false`; export chain head to WORM storage.
- Backups encrypted; restore rehearsed.
