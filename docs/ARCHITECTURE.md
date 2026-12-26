# Architecture

Guidopress owns the lifecycle of patient-information content (authoring → review → approval →
publication → withdrawal), its immutable revision history, templates, and a tamper-evident audit log.
It deliberately does **not** own patient identity, care relationships, messages or clinical records;
consuming applications must enforce their own patient-level authorization.

## Context

```mermaid
flowchart LR
    subgraph Staff
      A[Author] & R[Reviewer] & P[Publisher] & AD[Admin]
    end
    IDP[(OIDC Identity Provider)]
    GW[TLS reverse proxy / API gateway]
    API[Guidopress API<br/>FastAPI + Uvicorn]
    DB[(PostgreSQL)]
    C[Consumer apps<br/>patient portal, etc.]

    Staff -- OIDC login --> IDP
    Staff -- Bearer JWT --> GW --> API
    API -- JWKS (cached, https) --> IDP
    API -- least-privilege role --> DB
    C -- public read API --> GW
```

## Request pipeline

```mermaid
flowchart TB
    In([HTTP request]) --> RC[RequestContext<br/>request id + PHI-free access log]
    RC --> SH[SecurityHeaders<br/>CSP, HSTS, nosniff, frame-ancestors]
    SH --> TH[TrustedHost]
    TH --> CORS[CORS allow-list]
    CORS --> BL[Body size limit<br/>declared + streamed]
    BL --> RL[Rate limit<br/>per client, public vs API]
    RL --> RT[Router + Pydantic validation]
    RT --> AU[current_actor<br/>JWT verify + role mapping]
    AU --> WF[Workflow state machine<br/>+ separation of duties]
    WF --> TX[(DB transaction:<br/>row lock, revision insert,<br/>audit append)]
```

## Modules

| Module | Responsibility |
|---|---|
| `guidopress/config.py` | Typed settings; validation that refuses unsafe configs (fail closed). Secrets from env or `/run/secrets`. |
| `guidopress/auth.py` | Bearer token verification (PyJWT, pinned asymmetric algs, JWKS cache), role mapping, dev identity (dev/test only). |
| `guidopress/workflow.py` | Transition table and separation-of-duties checks. |
| `guidopress/sanitize.py` | nh3 HTML allow-list, plain-text normaliser, slugify, LIKE escaping. |
| `guidopress/schemas.py` | Strict Pydantic request/response models. |
| `guidopress/models.py` | SQLAlchemy models, UTC datetime type, immutability guards. |
| `guidopress/audit.py` | Hash-chained audit append + verification. |
| `guidopress/middleware.py` | Pure-ASGI hardening middleware. |
| `guidopress/logging_config.py` | JSON logs with an allow-list of fields. |
| `guidopress/main.py` | App factory, routes. |
| `migrations/` | Alembic schema, PostgreSQL triggers and grants. |

## Workflow

```mermaid
stateDiagram-v2
    [*] --> draft: create (author)
    draft --> draft: edit → new revision
    draft --> in_review: submit (owner/admin)
    in_review --> approved: approve (reviewer ≠ author/submitter)
    in_review --> rejected: reject (reviewer ≠ author)
    rejected --> draft: edit → new revision
    approved --> published: publish (publisher ≠ approver*, ≠ author*)
    published --> withdrawn: withdraw (publisher)
    withdrawn --> draft: edit → new revision
```
`*` configurable, on by default.

A consumer that delivers content should record the `revision` number it served; revisions are immutable,
so that number identifies exactly what a patient saw.

## Audit chain

```mermaid
flowchart LR
    G["genesis<br/>000…0"] --> E1["#1 hash=H(1,…,prev=000…)"] --> E2["#2 hash=H(2,…,prev=H1)"] --> E3["#3 …"]
    HEAD[(audit_chain_head<br/>seq, last_hash)] -. locked FOR UPDATE on append .-> E3
```
