# Roadmap

## Done (v1.0.0)
- Verified OIDC/JWKS identity, server-side role mapping (claim mapping + DB grants), fail-closed config
- Explicit workflow state machine; separation of duties; revision-bound approval
- Immutable revisions and hash-chained audit log; PostgreSQL append-only triggers and least-privilege roles
- HTML sanitisation, strict input validation, safe slugs, escaped search, pagination
- Security headers, CORS allow-list, body size limit, rate limiting, PHI-free structured logs
- Alembic migrations; hardened container; CI (ruff, mypy, bandit, pip-audit, pytest, CodeQL, Postgres migration check); Dependabot

## Next
1. Distributed rate limiting (Redis or gateway) and per-subject quotas.
2. Admin API for `role_assignments` (with audit and SoD on self-grants).
3. Optimistic concurrency (`If-Match`/ETag on revisions) for editor UIs.
4. PostgreSQL full-text search (tsvector + GIN) instead of `ILIKE`.
5. Periodic external anchoring of the audit chain head (e.g. signed checkpoint to WORM storage).
6. Scheduled review/expiry dates and reviewer notifications.
7. Locale/translation workflow; audience-rule evaluation.
8. Accessibility/readability checks and content preview.
9. Attachments via object storage with malware scanning.
10. OpenTelemetry tracing (with PHI-safe attribute allow-list); SBOM + image signing (cosign) in CI.
11. External penetration test, privacy/DPIA review, backup/restore rehearsal.
