# Security Policy

## Reporting a vulnerability

Please **do not** open a public issue. Report privately via GitHub's
"Report a vulnerability" (Security → Advisories) on this repository, or contact the
repository owner directly. Include affected version/commit, reproduction steps and impact.

We aim to acknowledge within 3 business days and to provide a remediation plan within 14 days.

## Scope

In scope: the Guidopress API code, migrations, container image and CI configuration in this repository.
Out of scope: the identity provider, hosting platform and consuming applications.

## Data handling

This repository and its tests use **synthetic content only**. Never commit real patient data (PHI),
credentials, tokens or production configuration. Report any accidental disclosure immediately.

## Supported versions

Only the latest `main` is supported while the project is pre-release.

See [docs/SECURITY_HARDENING.md](docs/SECURITY_HARDENING.md) and [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).
