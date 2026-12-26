# Parity report

Copyright 2026 Roy Woods. Research and non-clinical use only. Synthetic data only. Not a medical device.

## Method

1. The Python tree on `main` (`ca483cd73cdeaecb3ce38b645093daab7d3932a0`) is the frozen reference.
2. `rust/tools/capture_goldens.py` imported that reference and wrote deterministic outputs from synthetic fixtures in `rust/fixtures/synthetic.json`. No real PHI was used. Existing UI screenshots were not copied into goldens.
3. The Rust port re-runs the same functions and compares them with `guidopress-parity --check`.

## Golden sets

| File | What it covers |
|---|---|
| `sanitize.json` | `clean_html`, `plain_text`, `slugify`, `is_valid_slug`, `escape_like` |
| `audit_hash.json` | Canonical JSON + SHA-256 audit hashes, including sorted keys and microsecond timestamps |
| `workflow.json` | Transition table, targets, review-cycle day counts |
| `killswitch.json` | `REPO_AI_ENABLED` / `REPO_AI_DISABLED` matrix |
| `staff_assist.json` | AI label, system prompt, draft/summary prompts, status payloads |
| `schemas.json` | Accepted and rejected create/update/reason/template payloads |
| `api_workflow.json` | Synthetic create → submit → approve → publish → edit live → withdraw, with timestamps and hashes stripped |

## Result

```
parity: 160 checks, 0 gap / 0 fail
```

Command: `cd rust && cargo run --all-features --bin guidopress-parity -- --check`

## Scope notes

- HTTP workflow goldens omit timestamps and audit hashes because those values are generated at runtime. Hash canonicalisation is covered separately in `audit_hash.json`.
- The Rust HTTP tests replay the same synthetic editorial path as the Python API tests.
- Advisory AI features added in the Rust port (revision comparison, completeness/readability, draft wording, SoD overview) are covered by Rust tests. They are read-only and do not change the frozen Python reference.
