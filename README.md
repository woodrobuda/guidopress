# Guidopress

Guidopress is a security-hardened API for writing, reviewing, approving and publishing **patient-information
content** (leaflets, condition guides, after-care notes). It has a strict editorial workflow, revisions that
can't be changed after they're written, separation of duties, and a hash-chained audit log that shows tampering.

> Synthetic content only. This repository has no patient data (PHI), and none should ever be added.

**Non-clinical / research use only.** Guidopress is provided for research, educational, and non-clinical evaluation only. It is not a medical device and must not be used for clinical care or to store, process, or transmit real patient or protected health information (PHI). Use synthetic data only.

**License:** Apache License, Version 2.0 (`LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES`). Copyright 2026 Roy Woods.

```
draft ──submit──▶ in_review ──approve──▶ approved ──publish──▶ published ──withdraw──▶ withdrawn
  ▲                   │                                                               │
  └──── edit ◀──── rejected ◀──reject──┘                    edit (new revision) ◀──────┘
```

- **Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL (SQLite for local dev/tests)
- **Identity:** OIDC bearer tokens checked against the IdP's JWKS; roles are mapped on the server
- **Roles:** `author`, `reviewer`, `publisher`, `admin`

## AI features (optional, OFF by default)

Guidopress is **AI-enabled**: an operator can turn on AI drafting and summaries with `AI_ENABLED=true`
(local model by default). AI output is only ever saved as a **draft revision labelled
"AI-drafted — review before publishing"** with `ai_assisted` provenance, and it must still be submitted,
approved and published by humans under separation of duties. Hosted model providers require a BAA before
any PHI is sent. The startup log, the OpenAPI description, `GET /api/ai/status`, and the web UI overview
all state whether AI is on. See [docs/AI.md](docs/AI.md).

This is separate from the optional read-only MCP server and web chat ([docs/AI_ACCESS.md](docs/AI_ACCESS.md)),
which has its own kill switch (`REPO_AI_ENABLED` / `REPO_AI_DISABLED`).

## Quick start (local development)

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install --require-hashes -r requirements.txt -r requirements-dev.txt
cp .env.example .env              # APP_ENV=development, ALLOW_DEV_IDENTITY=true, SQLite
alembic upgrade head
uvicorn --factory guidopress.main:create_app --reload
```

In development (and only there) you can send dev identity headers in place of a token:

```bash
curl -X POST localhost:8000/api/content \
  -H 'X-Dev-User: alice' -H 'X-Dev-Role: author' -H 'Content-Type: application/json' \
  -d '{"title":"Hydration basics","body":"<p>Synthetic example.</p>","topic":"wellness"}'
```

API docs: http://127.0.0.1:8000/docs (served in development/test only).

### Checks



```bash
pytest --cov                       # tests + coverage
ruff check . && ruff format --check .
mypy                               # strict
bandit -c pyproject.toml -r guidopress migrations
pip-audit -r requirements.txt
```

## Configuration

Settings are read from the environment or from `/run/secrets/<name>`. Main settings:

| Variable | Purpose |
|---|---|
| `APP_ENV` | `development` / `test` / `staging` / `production` (**default `production`**) |
| `DATABASE_URL` | SQLAlchemy URL; put it in a secret |
| `OIDC_ISSUER`, `OIDC_AUDIENCE`, `OIDC_JWKS_URL` | Required in production |
| `OIDC_ALGORITHMS` | Allowed signing algorithms (asymmetric only), default `["RS256"]` |
| `OIDC_ROLES_CLAIM`, `ROLE_MAPPING` | Where IdP roles/groups are found, and how they map to app roles |
| `SOD_REVIEWER_CANNOT_PUBLISH`, `SOD_AUTHOR_CANNOT_PUBLISH` | Separation-of-duties switches (default on) |
| `CORS_ALLOW_ORIGINS`, `TRUSTED_HOSTS`, `MAX_REQUEST_BYTES`, `RATE_LIMIT_*` | HTTP hardening |

The full table is in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Security model (summary)

- **Authentication.** Every staff request needs a JWT signed by the configured IdP. Guidopress checks the signature against a cached JWKS with pinned asymmetric algorithms (`none` and `HS*` are never accepted). It enforces `iss`, `aud`, `exp`, `nbf` and `iat`.
- **Authorization.** Roles come only from server-side mapping of IdP claim values (`ROLE_MAPPING`) or from DB grants keyed by issuer and subject. A raw `"admin"` value in a token grants nothing. Authors only see their own items; items a caller can't see return 404.
- **Separation of duties** applies to admins too. Nobody approves or rejects content they wrote or submitted. By default the approver can't publish, and neither can an author.
- **Integrity.** Revisions are append-only, enforced in the ORM, by PostgreSQL triggers, and by DB grants. Approval is tied to a specific revision. Each audit event is SHA-256 chained to the one before it, and `GET /api/audit/verify` finds edits, deletions and truncation.
- **Input.** Strict Pydantic schemas with size limits. Content bodies are cleaned with an nh3 HTML allow-list, other fields are stored as plain text, slugs are safe, and search escapes LIKE wildcards.
- **HTTP.** CSP `default-src 'none'; frame-ancestors 'none'`, HSTS, nosniff, `Referrer-Policy: no-referrer`, an exact CORS allow-list, a trusted-host list, body size limits and rate limiting. Errors never include stack traces.
- **Logging.** JSON logs built from an allow-list of fields. Bodies, query strings and tokens are never logged.
- **Fail closed.** The process won't start if production config is unsafe, for example dev identity turned on, OIDC missing, a JWKS URL without https, a wildcard CORS origin, or SQLite.
- **Supply chain.** Dependencies are hash-pinned, the base image is pinned by digest, Actions are pinned by SHA, and CI runs ruff, mypy, bandit, pip-audit, CodeQL and Dependabot.

More detail: [SECURITY.md](SECURITY.md) · [docs/SECURITY_HARDENING.md](docs/SECURITY_HARDENING.md) · [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md)

## Web UI

A server-rendered web UI for the existing API (no JavaScript, strict CSP, CSRF-protected, loopback by
default). Install the UI-only dependency and run it next to the API:

```bash
pip install -r requirements.txt -r requirements-ui.txt
python -m guidopress.ui          # http://127.0.0.1:8100
```

[User manual](docs/USER_MANUAL.md) ([DOCX](docs/USER_MANUAL.docx)) · [Web UI developer spec](docs/WEB_UI.md)

## Documentation

| Doc | Contents |
|---|---|
| [ARCHITECTURE](docs/ARCHITECTURE.md) | Components, request pipeline, workflow and audit diagrams |
| [DESIGN](docs/DESIGN.md) | Decisions, data model, error semantics |
| [API](docs/API.md) | Endpoints, roles, payloads |
| [THREAT_MODEL](docs/THREAT_MODEL.md) | STRIDE analysis |
| [SECURITY_HARDENING](docs/SECURITY_HARDENING.md) | Every control, with its configuration |
| [DEPLOYMENT](docs/DEPLOYMENT.md) | Container, compose, DB roles, migrations, k8s notes |
| [BUGS_FIXED](docs/BUGS_FIXED.md) | Analysis of the starter code and its fixes |
| [ROADMAP](docs/ROADMAP.md) | Next increments |
| [AI](docs/AI.md) | Optional AI drafting: what it does and never does, enabling, providers, BAA, data handling |
| [PROVENANCE](docs/PROVENANCE.md) | Origin, synthetic-data, and Apache-2.0 licensing notes |
| [AI_ACCESS](docs/AI_ACCESS.md) | Read-only AI access: MCP server + web chat (`python -m guidopress.ai`), backend setup, security model |

**AI kill switch.** AI access is off unless `REPO_AI_ENABLED=1` is set, and `REPO_AI_DISABLED=1` always forces it off, even when a model, URL or API key is configured. When it is off, the AI command exits (code 3) before touching the database or any model, no MCP tools or chat routes exist, and the application runs normally without the AI dependencies. To remove AI entirely, see [Remove AI access entirely](docs/AI_ACCESS.md#remove-ai-access-entirely).

## License

Copyright 2026 Roy Woods. Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE), [NOTICE](NOTICE), and [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES).
