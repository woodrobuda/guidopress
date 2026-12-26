# Guidopress user manual

Copyright 2026 Roy Woods. Research and non-clinical use only. Synthetic data only. Not a medical device.

> All names, record numbers, messages and other values in this manual and its screenshots are synthetic examples generated for demonstration. They do not describe real people.

This manual covers the Guidopress web UI and the Rust port under `rust/`. The API is described in [API.md](API.md). The Python tree remains the frozen reference implementation.

## Rust port (optional)

The Rust port serves the same editorial workflow over HTTP. It is research software for synthetic data only.

```bash
cd rust
cargo run --bin guidopress                  # http://127.0.0.1:8000
cargo run --all-features --bin guidopress-parity -- --check
```

Development identity headers work only when `APP_ENV` is `development` or `test` and `ALLOW_DEV_IDENTITY=true`:

```bash
curl -X POST localhost:8000/api/content \
  -H 'X-Dev-User: alice' -H 'X-Dev-Role: author' -H 'Content-Type: application/json' \
  -d '{"title":"Hydration basics","body":"<p>Synthetic example.</p>","topic":"wellness"}'
```

Role and workflow rules are the same as the Python reference: authors draft and submit, reviewers approve or reject, publishers publish or withdraw, and nobody approves or publishes their own work.

Optional AI is compiled with `--features ai` and stays off unless `REPO_AI_ENABLED=1`. `REPO_AI_DISABLED=1` always wins. See section 7.

## Contents

1. Getting started and sign-in
2. Navigation
3. Role-based use cases
4. Workflow use cases
5. Errors and troubleshooting
6. Security and privacy
7. AI kill switch
8. Glossary

## 1. Getting started and sign-in

Guidopress's web UI is the authoring, review and publishing workspace for patient-education content.
It runs next to the Guidopress API and calls it in-process, so every permission and separation-of-duties
rule is enforced by the API exactly as for any other client. Your operator starts it with:

```bash
pip install -r requirements.txt -r requirements-ui.txt    # UI adds only Jinja2 (hash-pinned)
python -m guidopress.ui                                        # http://127.0.0.1:8100 (this computer only)
```

1. Open the address your operator gives you (by default `http://127.0.0.1:8100`).
2. Paste the **OIDC access token** issued to you by your organisation's identity provider and choose
   **Sign in**. Your roles (author, reviewer, publisher, admin) come from the token's role claim and from
   role assignments in Guidopress; the UI shows them next to your name.
3. Demo and test installations only: when the API allows the development identity (never in production),
   the sign-in page also offers **Development identity** with a user id and comma-separated roles.
4. Choose **Sign out** when you finish. Sessions end after 15 minutes idle, after 8 hours, or as soon as
   the API rejects your token (for example when it expires).

![Figure: Sign-in page](images/ui/01-login.png)

## 2. Navigation

The top bar shows the product name, the pages your role can use, who you are signed in as, and **Sign out**. A yellow banner reminds you that the system holds synthetic data only. Pages adapt to narrow screens and follow your system's light or dark setting. Press Tab once on any page to reveal a **Skip to content** link.

| Menu item | What it shows | Who sees it |
|---|---|---|
| Overview | Counts by status and shortcuts for your roles | All roles |
| Content | Content you may see, filtered by status; open an item for details, actions and history | author (own items), reviewer, publisher, admin |
| New draft | Create a draft, optionally from a template | author, admin |
| Review queue | Items waiting for clinical review, and live items due for periodic review | reviewer, admin |
| Publishing | Approved items ready to publish, and live items | publisher, admin |
| Calendar | Publication and review-due dates by month | author, reviewer, publisher, admin |
| Audit | The tamper-evident audit log with chain verification | admin |

![Figure: Overview for an author](images/ui/02-author-overview.png)

## 3. Role-based use cases

Roles are assigned outside the UI by an administrator. The UI enforces the same rules as the API on the server: hidden menu items are a convenience, not the protection.

| Action | author | reviewer | publisher | admin |
|---|---|---|---|---|
| See content | own only | all | all | all |
| Create / edit / submit draft | own | no | no | yes |
| Approve (confirmation) | no | yes, not own | no | yes, not own |
| Reject (reason) | no | yes, not own | no | yes, not own |
| Publish (confirmation) | no | no | yes, not own approval | yes, not own approval |
| Withdraw (reason) | no | no | yes | yes |
| Recall (reason) | no | yes | yes | yes |
| Periodic review (confirmation) | no | yes | no | yes |
| Flag source changed (reason) | own | yes | yes | yes |
| Audit log | no | no | no | yes |

### Author

**Can see**

- Your own content items only (other authors' items are "Not found")
- Reader preview of your items
- The calendar

**Can do**

- Create drafts, edit drafts and rejected items, and submit them for review
- Flag live content whose source changed, with a reason

**Denied**

- Reviewing, approving, publishing (pages hidden; the API answers 403)
- Approving or publishing your own content even if you also hold reviewer or publisher roles (separation of duties)
- The audit log

![Figure: An author opening the review queue is refused](images/ui/23-author-review-forbidden.png)

### Reviewer

**Can see**

- All content, the review queue and the calendar

**Can do**

- Approve an item in review (explicit confirmation)
- Reject it back to the author with a required reason
- Record a periodic review of live content (confirmation)
- Recall live content with a reason (a recall notice is published)
- Flag source changes

**Denied**

- Approving or rejecting content you wrote or submitted (separation of duties)
- Publishing
- The audit log

![Figure: Separation of duties: a user with author and reviewer roles cannot approve their own content](images/ui/21c-sod-approve-denied.png)

### Publisher

**Can see**

- All content, the publishing queue and the calendar

**Can do**

- Publish the approved revision (confirmation)
- Withdraw live content with a reason
- Recall live content with a reason
- Flag source changes

**Denied**

- Publishing content you approved or wrote (separation of duties)
- Approving or rejecting
- The audit log

![Figure: Publishing queue](images/ui/17-publisher-queue.png)

### Administrator

**Can see**

- Everything, including the audit log and its hash-chain verification

**Can do**

- All of the above, still subject to the API's separation-of-duties rules

**Denied**

- Nothing beyond the separation-of-duties rules

![Figure: Audit log](images/ui/24-admin-audit.png)

## 4. Workflow use cases

Each workflow below is an end-to-end example with synthetic data. Screenshots were taken from a local demo of this branch.

### Author → reviewer → publisher

*Who:* an author (Ann), a reviewer (Rita) and a publisher (Pat)

1. **Author.** Choose **New draft**, fill in the title, topic, audience and body (a short list of key points and plain-language text), and choose **Create draft**.

![Figure: New draft form](images/ui/04-author-new-draft.png)

![Figure: Draft created](images/ui/05-author-draft-created.png)

2. Edit as needed (each save is a new revision with a change note), then choose **Submit for review**.

![Figure: Editing a draft](images/ui/06-author-edit.png)

![Figure: Submitted for review](images/ui/07-author-submit.png)

3. **Reviewer.** Open **Review queue** and choose an item.

![Figure: Review queue](images/ui/10-reviewer-queue.png)

![Figure: Item in review with its rendered body](images/ui/11-reviewer-item.png)

4. To approve, tick the confirmation box under **Approve** and choose **Approve**. The API records you as approver of this exact revision.

![Figure: Approve with explicit confirmation](images/ui/12-reviewer-approve-confirm.png)

![Figure: Approved](images/ui/13-reviewer-approved.png)

5. To send an item back instead, write the reason under **Reject**, tick the confirmation and choose **Reject**. Without a reason the UI refuses and nothing changes.

![Figure: Reject with a required reason](images/ui/14-reviewer-reject-with-reason.png)

![Figure: A rejection without a reason is refused](images/ui/16-reviewer-missing-reason.png)

6. The author sees the rejected item with the reviewer's reason and can edit and resubmit it.

![Figure: Author's view of a rejected item](images/ui/09-author-rejected-item.png)

7. **Publisher.** Open **Publishing**, choose the approved item, tick the confirmation and choose **Publish**. Only the approved revision can be published.

![Figure: Publish with explicit confirmation](images/ui/18-publisher-confirm.png)

![Figure: Published](images/ui/19-publisher-published.png)

8. The **Calendar** shows publication dates and when each live item is due for periodic review.

![Figure: Publication calendar](images/ui/20-publication-calendar.png)

### Separation of duties in practice

*Who:* a user who holds both author and reviewer roles

1. Sam writes and submits a draft.

![Figure: Own draft submitted](images/ui/21b-sod-submitted.png)

2. Sam then tries to approve it. The API refuses: *Separation of duties: authors cannot approve their own content*. Another reviewer must approve it.

### Reader preview and dark mode

**Open reader preview** on an item shows the body as readers will see it.

![Figure: Reader preview](images/ui/08-reader-preview.png)

![Figure: Review item in dark mode](images/ui/11-reviewer-item-dark.png)

## 5. Errors and troubleshooting

| What you see | What it means and what to do |
|---|---|
| "Cannot approve content in state 'draft'" (409) | The item is not in the state the action needs (for example it was already approved or withdrawn). Reload the item. |
| "Separation of duties: …" (403) | You wrote, submitted or approved this item, so another person must take the next step. |
| "Approved revision does not match current revision" (409) | The item changed after approval; it must be reviewed again. |
| The development identity option is missing | Correct in production: it only appears when the API allows development identities and is not running in production. Use an OIDC access token. |
| You are sent back to the sign-in page | Your session ended: 15 minutes without activity, 8 hours in total, sign-out, a server restart, or your token was revoked or your role changed. Sign in again. |
| "Your form expired or was not sent from this site" (403) | The page was open too long, you signed in again in another tab, or the form was submitted from another site. Reload the page and repeat the action. |
| "Tick the confirmation box" or "A reason is required" (400) | Consequential actions need the confirmation box ticked and, where shown, a written reason. Nothing was changed. |
| "Not permitted" (403) | Your role does not include this page or action. The navigation only shows what your role can use; ask an administrator if you need more access. |
| "Not found" (404) for a record you expected | The record does not exist or is outside what you are allowed to see. The UI deliberately does not say which, so record ids cannot be probed. |
| "Too many attempts" (429) on sign-in | More than 10 sign-in attempts from your address in a minute. Wait a minute and try again. |
| "Invalid Host header" (400) | The UI was opened under a host name it was not started with. Use the address your administrator gave you (default http://127.0.0.1:<port>). |
| "Something went wrong" (500) | An unexpected error. No details are shown or logged with record values; tell your administrator the time it happened. |

## 6. Security and privacy

* Sign-in sessions are held on the server. Your browser only keeps a random session cookie that scripts
  cannot read (`HttpOnly`, `SameSite=Strict`, and `Secure` when served over HTTPS).
* Every form carries an anti-forgery (CSRF) token, and cross-site submissions are refused.
* Pages run no JavaScript at all. A strict Content Security Policy blocks scripts, framing and remote
  content; all styling is served locally.
* Every value shown is escaped, so text typed into a record cannot run as code in someone else's browser.
* Every record you open is authorized on the server for your role (and, where relevant, your tenant,
  ownership or care relationship). Changing a number in the address bar does not reveal other records.
* Server logs record only the method, the page name and the status code: no record values, names,
  free text or credentials.
* By default the UI listens only on this computer (127.0.0.1). Wider access requires TLS and an explicit
  list of allowed host names.

## 7. AI kill switch

The web UI does not use AI. It never imports or calls the optional AI access layer, and it works the same whether AI access is enabled or disabled. The AI kill switch is unchanged: AI access is **off unless `REPO_AI_ENABLED=1`**, and **`REPO_AI_DISABLED=1` always turns it off**, even when a model URL, model name or API key is configured. With AI disabled, every page and workflow in this manual works exactly as described. See [AI_ACCESS.md](AI_ACCESS.md).

The Rust AI layer is also off by default. Build it with `--features ai`, then:

```bash
# disabled (default): exits 3 and contacts nothing
cargo run --features ai --bin guidopress-ai -- tools

export REPO_AI_ENABLED=1
cargo run --features ai --bin guidopress-ai -- tools
cargo run --features ai --bin guidopress-ai -- mcp
cargo run --features ai --bin guidopress-ai -- web
```

Advisory tools can list content, read revisions, show workflow state, summarise review workload, verify the audit chain, compare two immutable revisions, check draft completeness and reading level, suggest draft wording for an editor, and show a separation-of-duties overview. They never approve, publish, or save a change.

## 8. Glossary

| Term | Meaning |
|---|---|
| Content item | A patient-education article with revisions and a workflow status |
| Revision | One saved version of an item; approval and publication apply to a specific revision |
| Status | draft, in_review, rejected, approved, published, withdrawn |
| Separation of duties | The same person may not author and approve, or approve and publish, an item |
| Recall | Removing live content with a public recall notice |
| Periodic review | A reviewer's confirmation that live content is still current; restarts the cycle |
| Source changed | A flag that the clinical source behind live content changed and needs re-review |
| OIDC access token | A signed token from your identity provider that proves who you are and your roles |

---

Copyright 2026 Roy Woods. Synthetic example data only.
