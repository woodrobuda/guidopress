# Guidopress Rust developer spec

Copyright 2026 Roy Woods. Research and non-clinical use only. Synthetic data only. Not a medical device.

## Purpose

`rust/` is a functional port of the frozen Python Guidopress service. The Python tree (`guidopress/`, `tests/`, `migrations/`, and Python dependency files) is the reference and must stay unchanged. Golden outputs in `rust/goldens/` were captured from that reference on synthetic fixtures only.

## Layout

| Path | Role |
|---|---|
| `rust/src/sanitize.rs` | HTML allow-list, plain text, slugs, LIKE escaping |
| `rust/src/workflow.rs` | Transition table and separation of duties |
| `rust/src/audit.rs` | SHA-256 hash chain with Python-compatible canonical JSON |
| `rust/src/schemas.rs` | Strict request validation |
| `rust/src/auth.rs` | Dev identity and OIDC JWT verification |
| `rust/src/api.rs` | Axum HTTP API |
| `rust/src/staff_assist.rs` | Optional drafting prompts and fake provider |
| `rust/src/advisory.rs` | Revision comparison, completeness, readability, SoD overview |
| `rust/src/ai/` | Kill switch, read-only tools, MCP stdio, local web chat |
| `rust/src/parity.rs` | Golden checker |
| `rust/goldens/` | Deterministic Python reference outputs |
| `rust/fixtures/synthetic.json` | Synthetic fixtures only |

## Runtime

```bash
cd rust
cargo run --bin guidopress
APP_ENV=test ALLOW_DEV_IDENTITY=true DATABASE_URL=sqlite:///./guidopress.db cargo run --bin guidopress
```

The process fails closed on unsafe production configuration, matching the Python reference: no dev identity, OIDC required, HTTPS JWKS, no wildcard CORS, no SQLite.

SQLite schema in `rust/schema/sqlite.sql` matches Alembic head `0003`, including append-only triggers for revisions, audit events, and recalls.

## API parity

The Rust API implements the staff content lifecycle, public read/search/recalls, templates, `/api/me`, audit list/verify, health/ready, and security headers. Error codes follow the Python reference: 401, 403, 404 (including hidden items), 409, 413, 422.

## AI layer

Compiled only with `--features ai`. Runtime enablement also requires `REPO_AI_ENABLED=1`. `REPO_AI_DISABLED=1` always wins. Default is fully disabled.

- MCP read tools: content items, revisions, workflow state, review workload, audit-chain verification, scoped to viewer/analyst.
- Optional local web chat UI on loopback.
- Revision comparison summary for reviewers.
- Completeness and readability check against required sections and a reading-level target.
- Draft wording delivered only as a draft to an editor; nothing is saved.
- Review-workload and SoD overview for approvers; never approves or publishes.

Tests and CI set `GUIDOPRESS_TEST_NO_NETWORK=1` and use mock/fake providers. No outbound model calls.

## Checks

```bash
cd rust
cargo fmt --all -- --check
cargo clippy --all-targets --all-features -- -D warnings
cargo test --all-features
cargo run --all-features --bin guidopress-parity -- --check
cargo audit
cargo deny check
```

Parity `--check` must print `0 gap / 0 fail`.

## Python freeze

CI runs `git diff --quiet <base_sha> HEAD -- <python_paths>` with `fetch-depth: 0`.
