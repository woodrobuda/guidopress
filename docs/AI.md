# AI features (optional, OFF by default)

> **Guidopress is AI-enabled software. AI is disabled unless an operator sets `AI_ENABLED=true`.**
> Everything the AI produces is a **draft** labelled **"AI-drafted — review before publishing"** and still
> goes through the normal submit → approve → publish workflow with separation of duties.

## What it does
| Endpoint | Who | Result |
|---|---|---|
| `GET /api/ai/status` | author / reviewer / publisher / admin | `ai_features: enabled/disabled`, provider, model, whether the endpoint is local, the label text |
| `POST /api/content/{id}/ai/draft` `{"instruction": "..."}` | the item's owner (author) or admin | A **new draft revision** written by the model from the current revision, with `provenance: "ai_assisted"`, `ai_model`, and `ai_label` set |
| `POST /api/content/{id}/ai/summary` | anyone who can view the item | A staff-only summary (`ai_generated: true`, `status: "draft"`, `label`). Not saved, never patient-visible |

Provenance is visible on every revision (`GET /api/content/{id}/revisions` → `provenance`, `ai_model`,
`ai_label`) and on items (`ContentOut.ai_assisted`). Provenance is set server-side only; clients cannot set it.
Revisions stay append-only, so the provenance history is permanent.

## What it never does
- Never submits, approves, rejects, publishes, withdraws or recalls content. It has no tools.
- Never bypasses separation of duties: the person who asks for an AI draft is recorded as that revision's
  author (`created_by`), so they cannot approve or publish it.
- Never touches content that is `in_review` or `approved` (same state rules as a manual edit), and never
  changes what patients see: a published item keeps showing its last human-approved revision until the AI
  draft is reviewed, approved and published.
- Never stores model output in logs or the audit log. Audit events (`content.ai_draft_created`,
  `content.ai_summary_generated`) record who, which item/revision, provider, model and whether the endpoint is local.
- Never hardcodes API keys.

## How to enable
1. Run a local model, e.g. `ollama serve` and `ollama pull llama3.1` (or llama.cpp `llama-server`, vLLM).
2. Set in the environment / `.env` (see `.env.example`, section "AI features"):
   ```
   AI_ENABLED=true
   AI_PROVIDER=local
   AI_BASE_URL=http://127.0.0.1:11434/v1
   AI_MODEL=llama3.1
   ```
3. Restart. The startup log prints `ai_features=ENABLED provider=... model=... endpoint=local` (or
   `ai_features=disabled ...`), the OpenAPI description shows **AI features: ENABLED**, and
   `GET /api/ai/status` reports it.

If the model runs elsewhere on your own network (e.g. a `ollama` container), set `AI_BASE_URL` to it and
`AI_ENDPOINT_ON_PREMISES=true`.

## Hosted providers — BAA required
> ⚠️ **Patient-information drafts may contain PHI. Do not send them to a hosted model provider unless a
> HIPAA Business Associate Agreement (BAA) with that provider is in place** and the provider's zero-retention /
> no-training terms apply.

The app refuses to start with a non-local endpoint unless `AI_HOSTED_BAA_CONFIRMED=true` is set.

| `AI_PROVIDER` | Endpoint | Key |
|---|---|---|
| `local` (default) | `AI_BASE_URL` (default `http://127.0.0.1:11434/v1`) | none |
| `openai-compatible` | `AI_BASE_URL` | env var named by `AI_API_KEY_ENV` |
| `openai` | `https://api.openai.com/v1` (override with `AI_BASE_URL`, e.g. Azure OpenAI) | env var named by `AI_API_KEY_ENV` |
| `anthropic` | `https://api.anthropic.com/v1` | env var named by `AI_API_KEY_ENV` |
| `fake` | deterministic stub; development/test only | none |

`AI_API_KEY_ENV` holds the **name** of the variable with the key (e.g. `AI_API_KEY_ENV=OPENAI_API_KEY`), so the
key itself can come from your secret store. `AI_TIMEOUT_SECONDS` defaults to 60.

## Data handling
- Sent to the model: the current revision's title and body and the author's instruction. Nothing else (no user
  identities, audit data or other items).
- Model output is sanitised with the same HTML allow-list as human edits (drafts) or reduced to plain text (summaries).
- With a local endpoint, nothing leaves your infrastructure.

## Tests
`tests/test_ai_staff_assist.py` uses a deterministic fake provider and mocked HTTP. A live test runs only with
`GUIDOPRESS_AI_LIVE_TEST=1` and `AI_*` settings pointing at a model.

## Relationship to the read-only AI access layer

Optional drafting (this document) is separate from the read-only MCP server and web chat in [AI_ACCESS.md](AI_ACCESS.md), which is gated by `REPO_AI_ENABLED` / `REPO_AI_DISABLED`. This feature is gated by `AI_ENABLED` (off by default). Implementation lives in `guidopress/staff_assist.py` alongside (not instead of) the existing `guidopress.ai` package.
