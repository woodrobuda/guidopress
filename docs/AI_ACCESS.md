# AI access layer: user manual and developer spec

Copyright 2026 Roy Woods

Guidopress has a **read-only, advisory** AI access layer: an MCP server (for agents such as Claude Desktop,
Cursor or any MCP client) and a small web chat UI. Both use the same tool layer. They can **look things up and
explain them, never change them**. When a change would help, the assistant returns a *proposal* that a human has to
review and apply through the normal Guidopress workflow. 

The model backend can be any OpenAI-compatible endpoint, including local models (Ollama, vLLM, LM Studio). It is
**off by default**, and no keys are stored in this repository. The whole AI layer has a hard kill switch: it is
**disabled unless `REPO_AI_ENABLED=1`**, and `REPO_AI_DISABLED=1` always turns it off completely (see
[Turn AI on or off](#turn-ai-on-or-off-kill-switch)).

## Part 1: User manual

### Turn AI on or off (kill switch)

AI access is **disabled unless you turn it on**. One master switch controls the whole layer: the MCP server, the web
chat and the model backend.

| Variable | Default | Effect |
|---|---|---|
| `REPO_AI_ENABLED` | unset = **off** | Only `1`, `true`, `yes` or `on` turns AI access on. Anything else, or unset, means off. |
| `REPO_AI_DISABLED` | unset | Emergency override. Any value except `0`/`false`/`no`/`off` forces AI **off**, even when `REPO_AI_ENABLED=1` and a model URL, model name or API key are configured. |

When AI is off:

* `python -m guidopress.ai mcp|web|tools|hash-token` prints `AI access is disabled ...` and exits with code **3** before it opens
  the database, checks tokens, imports the MCP SDK, starts a web server or creates a model client.
* The MCP server never starts, so no MCP tools are registered. The web chat never starts, so `/api/chat` and
  `/api/tools` do not exist. The main application never mounts AI routes.
* No model client is constructed, so no outbound model call is possible. A configured `REPO_AI_BASE_URL`,
  `REPO_AI_MODEL` or API key can never re-enable AI.
* The application itself runs normally. It never imports the AI layer and does not need the AI dependencies.

To turn AI off: `export REPO_AI_DISABLED=1` (or unset `REPO_AI_ENABLED`) and stop or restart any running AI
process. The switch is read when a process starts. To keep AI off for a whole service or container, set
`REPO_AI_DISABLED=1` in its environment; it wins over anything else.

To turn AI on: `export REPO_AI_ENABLED=1`. The MCP server then works without a model; the web chat also needs
`REPO_AI_BASE_URL` and `REPO_AI_MODEL` (see below).

### Remove AI access entirely

1. **Uninstall the optional dependencies.** The application never needs them. `requirements.txt` (and therefore
   the Docker image) does not contain them; they are only in `requirements-ai.txt`.

   ```bash
   python -m pip uninstall -y mcp mcp-types        # or rebuild the venv without requirements-ai.txt
   ```

2. **Delete the module** (the application does not import it; `tests/test_ai_kill_switch.py` enforces that):

   ```bash
   git rm -r guidopress/ai tests/test_ai_core.py tests/test_ai_adapter.py tests/test_ai_kill_switch.py requirements-ai.in requirements-ai.txt docs/AI_ACCESS.md
   ```

   Then remove `requirements-ai.txt` from `.github/workflows/ci.yml`, the `collect_ignore` line in
   `tests/conftest.py` and the AI line of `README.md`.

### Install

```bash
python -m venv .venv && . .venv/bin/activate
python -m pip install --require-hashes -r requirements.txt -r requirements-ai.txt   # app + optional AI deps (mcp), hash-locked
# Use the same environment as the API (APP_ENV, DATABASE_URL, OIDC_* settings).
```

### Tools

| Tool | Minimum role | What it returns |
|---|---|---|
| `content_status` | analyst | Workflow state and revision history (titles, notes) of one item. |
| `content_summary` | viewer | Counts by status, live items, re-review/overdue reviews, recalls, topics. |
| `get_published` | viewer | The live revision of one content item by slug. |
| `get_revision` | analyst | One revision (draft or published) of an item; revision 0 = current. |
| `list_templates` | viewer | Active content templates and their metadata schemas. |
| `recent_recalls` | viewer | Recent safety recalls (public recall feed). |
| `review_workload` | analyst | Items awaiting a review/publish decision and live items due for re-review. |
| `search_published` | viewer | Search live (patient-facing) content by text and/or topic. |
| `propose_change` | viewer | Records a suggested change as a proposal (`proposed_not_applied`); nothing is changed. Chat only. |

Roles: **viewer** sees aggregate and reference tools; **analyst** also sees record-level tools. Guidopress's own OIDC bearer tokens work as-is: they are verified exactly like the API does (issuer, audience, JWKS, pinned algorithms) and roles come from the IdP claim mapping plus server-side role assignments; `reviewer`/`publisher`/`admin` → analyst, `author` → viewer, no role → refused. Additional AI-only tokens can be listed in `REPO_AI_TOKENS`.

List the tools with `REPO_AI_ENABLED=1 python -m guidopress.ai tools`.

### Run the MCP server (stdio, for a local agent)

```bash
export REPO_AI_ENABLED=1                # AI access is off unless this is set
export GUIDOPRESS_AI_DATABASE_URL=postgresql+psycopg://guidopress_reader@db/guidopress
export REPO_AI_MCP_ROLE=viewer            # or analyst
export REPO_AI_MCP_PRINCIPAL=alice        # recorded in the audit log
export REPO_AI_AUDIT_LOG=/var/log/guidopress/ai-audit.jsonl
python -m guidopress.ai mcp
```

Example MCP client entry (Claude Desktop / Cursor `mcpServers`):

```json
{
  "mcpServers": {
    "guidopress": {
      "command": "/path/to/.venv/bin/python",
      "args": ["-m", "guidopress.ai", "mcp"],
      "env": {"REPO_AI_ENABLED": "1", "GUIDOPRESS_AI_DATABASE_URL": "postgresql+psycopg://guidopress_reader@db/guidopress", "REPO_AI_MCP_ROLE": "viewer",
              "REPO_AI_AUDIT_LOG": "/var/log/guidopress/ai-audit.jsonl"}
    }
  }
}
```

The MCP server does not need a model backend: the client's own model calls the tools.

### Run the MCP server over HTTP (optional)

```bash
export REPO_AI_ENABLED=1
python -m guidopress.ai hash-token --principal alice --role analyst   # prints a token once + a REPO_AI_TOKENS entry
export REPO_AI_TOKENS='alice:analyst:<sha256 printed above>'
python -m guidopress.ai mcp --transport http --port 8766          # http://127.0.0.1:8766/mcp, Bearer token required
```

### Run the web chat

```bash
export REPO_AI_TOKENS='alice:viewer:<sha256>'      # and/or reuse application tokens, see Roles above
export REPO_AI_ENABLED=1
export REPO_AI_BASE_URL=http://127.0.0.1:11434/v1  # see backend examples below
export REPO_AI_MODEL=llama3.1:8b
python -m guidopress.ai web                                          # http://127.0.0.1:8765
```

Open the page, paste your token, and ask questions such as *"What do we publish about heart health?"* or *"What is waiting for review and what is overdue?"*. The page has a direct tool panel that
works even when no model backend is configured.

Both servers bind to `127.0.0.1` by default. Binding to any other address needs `--allow-remote-bind`; put a TLS
reverse proxy in front if you do.

### Configure the model backend

| Variable | Default | Meaning |
|---|---|---|
| `REPO_AI_ENABLED` | off | Master kill switch (see [Turn AI on or off](#turn-ai-on-or-off-kill-switch)). Must be `1` for anything AI to run. |
| `REPO_AI_DISABLED` | unset | Forces AI off; beats `REPO_AI_ENABLED` and any backend setting. |
| `REPO_AI_BASE_URL` | none | OpenAI-compatible base URL (the part before `/chat/completions`). |
| `REPO_AI_MODEL` | none | Model name. |
| `REPO_AI_API_KEY` | none | Bearer key, if the backend needs one. Never commit it. |
| `REPO_AI_API_KEY_ENV` | `REPO_AI_API_KEY` | Name of a different variable that holds the key. |
| `REPO_AI_ALLOW_REMOTE_BACKEND` | off | Must be `1` for a non-local host; such hosts must use HTTPS. |
| `REPO_AI_TIMEOUT` / `REPO_AI_MAX_TOKENS` | 60 / 800 | Request timeout (seconds) and response token cap. |

Local model examples:

```bash
# Ollama
ollama pull llama3.1:8b
export REPO_AI_ENABLED=1 REPO_AI_BASE_URL=http://127.0.0.1:11434/v1 REPO_AI_MODEL=llama3.1:8b
# vLLM
vllm serve Qwen/Qwen2.5-7B-Instruct --host 127.0.0.1 --port 8000
export REPO_AI_ENABLED=1 REPO_AI_BASE_URL=http://127.0.0.1:8000/v1 REPO_AI_MODEL=Qwen/Qwen2.5-7B-Instruct
# LM Studio (start the local server in the app)
export REPO_AI_ENABLED=1 REPO_AI_BASE_URL=http://127.0.0.1:1234/v1 REPO_AI_MODEL=<model id shown in LM Studio>
```

Hosted endpoint (only after confirming that sending this data there is allowed):

```bash
export REPO_AI_ENABLED=1 REPO_AI_ALLOW_REMOTE_BACKEND=1
export REPO_AI_BASE_URL=https://api.example.com/v1 REPO_AI_MODEL=<model>
export REPO_AI_API_KEY_ENV=MY_SECRET_MANAGER_VAR   # key read from that variable at runtime
```

### Other settings

| Variable | Default | Meaning |
|---|---|---|
| `GUIDOPRESS_AI_DATABASE_URL` | `DATABASE_URL` | Database the AI layer reads. Defaults to the API's `DATABASE_URL`; point it at a read-only PostgreSQL role for defence in depth. |
| `REPO_AI_TOKENS` | none | `principal:role:sha256,...` from `hash-token`. Required for the web chat and MCP over HTTP. |
| `REPO_AI_MCP_ROLE` / `REPO_AI_MCP_PRINCIPAL` | viewer / `local:$USER` | Identity for stdio MCP. |
| `REPO_AI_AUDIT_LOG` | none (in memory) | JSONL audit log path (created with mode 0600). |
| `REPO_AI_AUDIT_KEY` | random per process | HMAC key for argument digests; set it to compare digests across restarts. |
| `REPO_AI_RATE_LIMIT` | 30 | Requests per minute, per client address and per principal. |
| `REPO_AI_REDACT` | 1 | Redaction of outputs and prompts. Leave on. |

## Part 2: Developer spec

### Architecture

```
guidopress/ai/
  tools.py        Tool, ToolRegistry, roles, read-only guard, argument validation
  redaction.py    Redactor (sensitive keys + SSN/ID/card/email/phone/secret patterns)
  audit.py        AuditLog: hash-chained JSONL, HMAC of arguments, never values
  security.py     TokenStore, RateLimiter, bind checks
  backend.py      OpenAI-compatible client (stdlib http.client), off by default
  agent.py        Assistant: bounded tool loop + propose_change
  runtime.py      wires an adapter into registry, audit, tokens, limiter, backend
  mcp_server.py   MCP server (python `mcp` SDK): stdio and streamable HTTP
  web.py          Starlette web chat + JSON API
  cli.py          `mcp`, `web`, `tools`, `hash-token` (checks the kill switch first)
  killswitch.py   master switch: REPO_AI_ENABLED (default off), REPO_AI_DISABLED (always wins); stdlib only
  adapter.py      Guidopress-specific read-only tools
```

Every module except the adapter is vendored from the shared core `repo_ai_assistant 0.1.0` and kept identical across
the repositories; change it in all of them together. The `mcp` SDK and its dependencies are an optional extra
(`requirements-ai.txt`, hash-locked; the production `requirements.txt` and the Docker image do not include them); the application itself does not depend on them.

Request path: client → auth (bearer token) → rate limit → `ToolRegistry.call` (role check → argument validation →
handler → JSON → redaction → audit record) → response. The chat path runs the same calls inside a loop of at most six
model steps.

### Security model

* **Kill switch, off by default.** `killswitch.ai_enabled()` is checked by the CLI before anything else, by the
  adapter before it opens the database, by `build_runtime` before any tool or backend is built (an injected backend
  is refused too), by the MCP server and web app factories, and by the model client before it connects. A
  hand-built `Runtime` defaults to disabled. Unknown `REPO_AI_DISABLED` values count as "off" (fail closed).
* **Read-only by construction.** Tools must declare `read_only=True`; names that look like writes (create, update,
  delete, merge, link, send, publish, approve, ...) are rejected when the registry is built; MCP tools carry
  `readOnlyHint`. Sessions use a read-only connection (PostgreSQL `postgresql_readonly`, SQLite `PRAGMA query_only`) and are always rolled back. AI reads therefore do not add rows to Guidopress's `audit_events` chain; they are recorded in the AI audit log instead.
* **Advisory only.** The only "action" is `propose_change`, which stores nothing and returns
  `proposed_not_applied` with `requires_human_approval: true`.
* **Authentication.** Web chat and MCP over HTTP require a bearer token (stdio MCP inherits the local user).
  Guidopress's own OIDC bearer tokens work as-is: they are verified exactly like the API does (issuer, audience, JWKS, pinned algorithms) and roles come from the IdP claim mapping plus server-side role assignments; `reviewer`/`publisher`/`admin` → analyst, `author` → viewer, no role → refused. Additional AI-only tokens can be listed in `REPO_AI_TOKENS`. Tokens are compared by SHA-256; raw tokens are never stored or logged.
* **Least data.** Viewers only see live (patient-facing) content, templates and the public recall feed; draft text and review workload are analyst-only. Staff identifiers (owner, approver, publisher) are not returned. A redactor masks sensitive keys and SSN/9-digit ID/card/e-mail/phone/secret
  patterns in every tool result and in user prompts and history before they reach the model.
* **Audit.** Every tool call (allowed, denied, failed) writes: timestamp, actor, role, channel, tool, argument
  *names*, HMAC of the arguments, outcome and duration. Entries are hash-chained (`AuditLog.verify_chain`). Argument
  values, results, record values, SSNs, credentials and passwords are never written.
* **Network.** Localhost bind by default, `TrustedHost` checks, strict CSP (no inline script, `textContent`
  rendering), 32 kB request cap, per-IP and per-principal rate limits. The model backend is off by default; non-local
  backends need HTTPS plus an explicit opt-in; URLs with credentials are refused; backend error bodies are not echoed.

### Threat notes and residual risks

* **Prompt injection** through free text stored in records: tools return little free text, the model cannot
  write, and proposals require a human; a model can still be misled into a wrong *explanation*.
* **Data egress:** with a hosted backend, tool results (already masked) leave the machine. Prefer local models.
* **Plain HTTP to private-network backends** is allowed (for LAN model servers); use HTTPS where possible.
* **Masking is heuristic** (initials, patterns); unusual identifiers in free text may slip through.
* **Rate limits are in memory** and per process; use a reverse proxy for shared deployments.
* **Remote bind** (`--allow-remote-bind`) disables the loopback host allow-list; only use behind TLS and a proxy.
* **Drafts reach the model** when an analyst asks about them; use a local backend for unpublished content.

### Tests

`tests/test_ai_core.py` (shared core) and `tests/test_ai_adapter.py` cover read-only enforcement (write-named tools
rejected, database bytes unchanged), auth (401/403, role checks, OIDC token reuse), redaction, the audit chain
and tamper detection, backend configuration guards and a fake OpenAI-compatible server (no real API calls), the web
API and the MCP server in-process.

`tests/test_ai_kill_switch.py` proves the kill switch: AI is off by default; `REPO_AI_DISABLED` beats
`REPO_AI_ENABLED` and a configured backend URL, model and API key; every CLI subcommand exits with code 3 without
building the adapter; `build_runtime`, the MCP server and the web app refuse to start (no tools, no routes); no
socket or HTTP connection is attempted and a mocked model client receives zero calls; and the application imports and
the disabled CLI work with the MCP SDK blocked. `tests/test_ai_adapter.py` also checks that the adapter refuses
before it opens the database. Without the `ai` dependencies, `tests/conftest.py` skips only the SDK-based AI tests.
