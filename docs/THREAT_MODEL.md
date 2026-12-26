# Threat model (STRIDE)

## Assets
- Integrity of published patient-information content (wrong/malicious health guidance is a patient-safety risk)
- Integrity and completeness of revision history and audit trail
- Availability of the public read API
- Staff identities and role grants
- Confidentiality of unpublished drafts (low sensitivity, but not public)

Guidopress stores **no PHI** by design. Free-text fields (body, reasons, notes) could still receive PHI by
mistake; logs therefore never include bodies, query strings, or request payloads.

## Trust boundaries
1. Internet → TLS proxy/gateway → API
2. API → Identity Provider (JWKS over HTTPS)
3. API → PostgreSQL (private network, least-privilege role)
4. API → consumers (public read API; consumers render content)

## STRIDE analysis

| Threat | Example | Mitigations | Residual risk |
|---|---|---|---|
| **S**poofing | Forged JWT; `alg=none`; HS256 key-confusion using public key; replay of a token for another API; header-based dev identity in prod | Signature via JWKS, asymmetric algs pinned, JWK `alg` must match, required `exp/iat/iss/aud/sub`, `nbf` checked, small leeway; dev identity refused at startup outside dev/test; `APP_ENV` defaults to production | Stolen valid token usable until `exp` → keep IdP token lifetime short (≤ 10 min) |
| **S**poofing | Role escalation by IdP claim values like `"admin"` | Only values in `ROLE_MAPPING` count; DB grants keyed by issuer+subject | IdP admin compromise |
| **T**ampering | Editing published/approved content in place | State machine; edits only in draft/rejected/withdrawn and always create a new revision; approval bound to revision | — |
| **T**ampering | Altering history directly in the DB | ORM guards, PG triggers, app role lacks UPDATE/DELETE; audit hash chain + verify endpoint | DB superuser can rewrite chain consistently → anchor chain head externally (roadmap) |
| **T**ampering | Stored XSS through content body | nh3 allow-list, https/mailto only, `rel=noopener noreferrer nofollow`; plain-text fields stripped | Consumers must still output-encode |
| **T**ampering | Unreviewed update reaching patients | Edits to live content never change the served revision; only an approved, published revision replaces it | — |
| **T**ampering | Unsafe content stays visible while a fix is drafted | Recall hides the live revision immediately regardless of working status; recall records are append-only (ORM + PG trigger) and published in a feed | Consumers must poll the feed |
| **R**epudiation | "I didn't approve that" | Every transition writes an audit event with subject, revision, timestamp in the same transaction; approver/publisher recorded on item | Relies on IdP subject uniqueness |
| **I**nformation disclosure | Enumerating other authors' drafts | Non-visible items return 404; authors see only their own items | Reviewers/publishers see all drafts by design |
| **I**nformation disclosure | Stack traces, input echo, logs with PHI | Generic 500 body; validation errors without input; JSON logs with field allow-list, route templates instead of raw paths, no query strings | — |
| **I**nformation disclosure | Clickjacking / MIME sniffing / referrer leaks | CSP `default-src 'none'; frame-ancestors 'none'`, XFO DENY, nosniff, `Referrer-Policy: no-referrer`, HSTS | — |
| **D**enial of service | Huge bodies, wildcard search, unbounded lists, request floods, JWKS refetch storms | Body limit (declared and streamed), `q` escaped and length-limited, pagination ≤ 100, rate limits, JWKS refetch throttle and TTL cache, request timeouts | In-process limiter is per replica → add gateway limits |
| **E**levation of privilege | Author approving/publishing own work; approver publishing; admin bypass | SoD checks for everyone incl. admins; submitter cannot approve | Collusion between two people (inherent) |
| **E**levation of privilege | Container escape / file tampering | Non-root UID, read-only root FS, `cap_drop: ALL`, `no-new-privileges`, code owned by root | Host/kernel vulnerabilities |
| **E**levation of privilege | Supply-chain compromise | Hash-pinned deps, digest-pinned images, SHA-pinned Actions, pip-audit, CodeQL, Dependabot | Upstream zero-days |

## Out of scope
IdP configuration, TLS termination, network policy and backups are the deployer's responsibility; see
[DEPLOYMENT.md](DEPLOYMENT.md).
