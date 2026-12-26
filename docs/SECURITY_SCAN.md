# Security scan

Copyright 2026 Roy Woods. Research and non-clinical use only. Synthetic data only. Not a medical device.

This report covers the Rust port under `rust/`. Existing Python, secret, and container scans remain in `.github/workflows/security-scan.yml` and `.github/workflows/ci.yml`.

## Commands

```bash
cd rust
cargo audit
cargo deny check
cargo clippy --all-targets --all-features -- -D warnings
```

## Results (2026-12-19)

| Check | Result |
|---|---|
| `cargo audit` | No vulnerabilities reported after upgrading `rusqlite`/`libsqlite3-sys` and removing the `rsa` dev-dependency |
| `cargo deny check` | advisories ok, bans ok, licenses ok, sources ok |
| `cargo clippy --all-targets --all-features -- -D warnings` | clean |
| Parity `--check` | `0 gap / 0 fail` |

Duplicate crate versions (`syn`, `windows-*`) are warnings only.

## Controls carried into the Rust port

- Fail-closed production configuration
- HTML allow-list sanitisation on write
- Separation of duties, including admins
- Append-only revisions, recalls, and audit events (SQLite triggers)
- Hash-chained audit log with verification
- Security headers, body-size limit, rate limit
- AI off by default; `REPO_AI_DISABLED=1` always wins
- AI tools are read-only and never approve or publish
- Tests/CI set `GUIDOPRESS_TEST_NO_NETWORK=1`

## Residual notes

- Licensed under Apache-2.0 (`LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES`).
- JWKS fetch from a live IdP is not exercised in unit tests; tests use development identity.
- Production deployments should still terminate TLS and rate-limit at the gateway.
