# Guidopress web UI: developer specification

Copyright 2026 Roy Woods. Research and non-clinical use only. Synthetic data only.

## 1. Scope and clean-room statement

An author / review / publish web UI over the existing Guidopress FastAPI API and its OIDC roles. The UI is a separate Starlette application (`guidopress.ui`) that runs as its own process on loopback. Added API: `GET /api/me` (the caller's user id and roles) and `published_at` in `ContentOut`; nothing else in the API changed.

The UI was designed new on top of the existing API. No layouts, screen dumps or form definitions from CPI (.frx/BMP), A-Frame, Sapphire or VB forms were copied or consulted for layout; the visual design is the shared "Woods UI" design system used by all seven repositories.

## 2. Architecture

`guidopress/ui/kit.py` is the shared ASGI UI kit (sessions, CSRF, security headers, rate limit, error mapping, Jinja2 rendering) used by guidopress and staffmissive. `guidopress/ui/app.py` defines the pages. Each request calls the API in-process through `httpx.ASGITransport` with the user's bearer token (or development headers in dev), so authentication, roles, ownership checks, separation of duties, validation and audit are the API's. Item bodies are rendered with the API's own `clean_html` sanitizer. API errors map to UI responses: 401 ends the session, 403/404 show generic text (separation-of-duties messages are shown), 400/409/422 show the API's message.

## 3. Files

| Path | Purpose |
|---|---|
| guidopress/ui/app.py | Pages and `create_ui_app()` |
| guidopress/ui/kit.py | Shared ASGI UI kit |
| guidopress/ui/__main__.py | `python -m guidopress.ui` (loopback default, TLS / proxy / host checks) |
| guidopress/ui/templates/*.html | Jinja2 templates (autoescape, StrictUndefined) |
| guidopress/ui/static/ui.css | Shared design system |
| requirements-ui.in, requirements-ui.txt | UI-only dependency (Jinja2), hash-pinned and constrained by requirements.txt; the production image and requirements.txt are unchanged |
| tests/test_web_ui.py | Pages, flows, role and ownership negatives, CSRF, headers, logs |
| docs/USER_MANUAL.md, docs/USER_MANUAL.docx, docs/images/ui/ | End-user manual and screenshots |

## 4. Pages and routes

| Method | Path | Minimum role | API used | Purpose |
|---|---|---|---|---|
| GET | / | any | GET /api/me, /api/content, /api/review-queue | Overview |
| GET | /content?status= | author/reviewer/publisher | GET /api/content | List |
| GET/POST | /content/new | author | GET /api/templates, POST /api/content | New draft |
| GET | /content/{id} | per API | GET /api/content/{id}, /revisions | Detail and actions |
| GET | /content/{id}/preview | per API | GET /api/content/{id} | Reader preview |
| GET/POST | /content/{id}/edit | author (owner) | PUT /api/content/{id} | Edit |
| POST | /content/{id}/{action} | per action | POST /api/content/{id}/{action} | submit, approve, reject, publish, withdraw, recall, source-changed, periodic-review |
| GET | /review | reviewer | GET /api/content?status=in_review, /api/review-queue | Review queue |
| GET | /publish | publisher | GET /api/content | Publishing queue |
| GET | /calendar?month= | any content role | GET /api/content | Calendar |
| GET | /audit | admin | GET /api/audit, /api/audit/verify | Audit log |

## 5. Running

```bash
pip install -r requirements.txt -r requirements-ui.txt
python -m guidopress.ui            # 127.0.0.1:8100
python -m guidopress.ui --host 0.0.0.0 --behind-tls-proxy --allowed-host cms.example.internal
```

## 6. Security controls

| Control | Implementation |
|---|---|
| Authentication | Paste an OIDC access token (validated by the API on every call) or, only when the API allows a development identity and is not in production, a development identity |
| Token handling | The access token is held server-side in the session and sent to the API in-process; it never reaches the browser after sign-in |
| Sessions | In-memory, random id rotated at sign-in, idle 15 min, absolute 8 h; an API 401 (expired or revoked token) ends the session |
| Cookie | `ui_session`, `HttpOnly; SameSite=Strict; Path=/`, plus `Secure` with TLS or `--behind-tls-proxy` |
| Authorization | Every page calls the existing API as the user, so role checks, object-level authorization, separation of duties and audit are the API's; the UI adds role checks for page access |
| CSRF | Per-session token on every POST (`hmac.compare_digest`) plus `Sec-Fetch-Site`/`Origin` checks |
| XSS | Jinja2 autoescape for every template; `StrictUndefined`; no JavaScript; strict CSP |
| Headers | CSP `default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`, nosniff, DENY, no-referrer, no-store, COOP, CORP, Permissions-Policy, HSTS with TLS |
| Input | urlencoded forms only (manual parser, no multipart dependency), 256 KB cap, 200 fields max |
| Abuse | Sign-in limited to 10 attempts per minute per client address |
| Host | Host header allow-list (loopback by default, `--allowed-host` to add) |
| Bind | 127.0.0.1 by default; non-loopback needs TLS (`--tls-cert/--tls-key`) or `--behind-tls-proxy`, and `--allowed-host` |
| Logging | `webui.access`: method, route template and status only; httpx request logging is lowered to WARNING so record ids in API paths are not logged |
| Errors | Generic messages; validation and conflict messages from the API are shown escaped |

## 7. Design system and accessibility

* One local stylesheet (`ui.css`): CSS custom properties, light and dark themes via `prefers-color-scheme`, system font stack, no web fonts, images or remote assets.
* Colour pairs meet WCAG 2.1 AA contrast (4.5:1 text, 3:1 UI components); visible `:focus-visible` outline; skip link; landmarks (`header`, `nav`, `main`, `footer`); every input has a `<label>`; tables have captions and `scope` on header cells; status is never conveyed by colour alone.
* Responsive: wrapping app bar, cards and grids collapse to one column, wide tables scroll inside `.table-wrap`; `prefers-reduced-motion` honoured; print styles hide navigation and forms.
* No JavaScript framework and no JavaScript at all, so the CSP has no `script-src`.

## 8. Testing

`pytest` runs the existing suite plus `tests/test_web_ui.py`: every page per role, the author → reviewer → publisher flow, reject without reason refused, separation of duties, author IDOR on another author's item (404), role negatives (403), CSRF and cross-site refusal, security headers, escaping of stored values, sign-out and log hygiene. Coverage gate unchanged.

## 9. Extending the UI

Add a handler with `kit.page(path, handler, methods)`, call the API only through `ctx.api.call`, use the `confirm` macro and `require_confirmation` for consequential actions and add a role negative and an IDOR test.

## 10. AI kill switch

The web UI does not use AI. It never imports or calls the optional AI access layer, and it works the same whether AI access is enabled or disabled. The AI kill switch is unchanged: AI access is **off unless `REPO_AI_ENABLED=1`**, and **`REPO_AI_DISABLED=1` always turns it off**, even when a model URL, model name or API key is configured. With AI disabled, every page and workflow in this manual works exactly as described. See [AI_ACCESS.md](AI_ACCESS.md).

## 11. Residual risks and known gaps

* Sign-in is token paste rather than a browser OIDC authorization-code flow; tokens expire per the IdP.
* Sessions are in memory and single-process.
* Approve and publish are confirmation-only because the API has no reason field for them.
* Jinja2 is a new, UI-only dependency (pinned with hashes).

## 12. User documentation

The end-user manual is [USER_MANUAL.md](USER_MANUAL.md); `USER_MANUAL.docx` is generated from it with the screenshots embedded. Screenshots live in `docs/images/ui/`.

---

Copyright 2026 Roy Woods.
