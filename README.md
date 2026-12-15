# Expense-Approval Agent

An **autonomous expense-approval agent** built for the **Composio Agentic Execution Hackathon** (theme: *"doing over reasoning"*).

It ingests a receipt email, uses **Google Gemini** to extract structured fields, propose a route and choose which tools to call, checks that route against a fixed policy in code, then **executes real actions across three apps via Composio**:

1. 📥 **Gmail** — an inbound receipt email triggers the pipeline (no human presses "go")
2. 📊 **Google Sheets** — appends a row recording the expense and the decision
3. 💬 **Telegram** — sends an approval / flag message with a one-sentence justification

The point isn't reasoning *about* expenses — it's an agent that **does** the work end-to-end across three live systems.

---

## What makes this an agent (not Zapier)

| Layer | Phase | What happens |
|-------|-------|--------------|
| **Decision** | 2 | Gemini is given the policy + a set of tools; it extracts the fields, proposes the route, chooses which tools to call and writes the justification. The code then re-checks the route with `policy.route()`, so text in the email can't change it. |
| **Execution** | 1–3 | Real writes to Google Sheets and Telegram via Composio — not just reads. |
| **Autonomy** | 3 | A new inbound Gmail message fires the whole pipeline with zero human interaction on the final action. |
| **Auditability** | 2 | Every executed tool call is appended to `logs/execution_trace.jsonl` (written at runtime, gitignored). |

---

## Routing policy

| Condition | Decision |
|-----------|----------|
| Amount **< $25** | ✅ Auto-approve |
| Amount **$25 – $500** | 👤 Route to manager |
| Amount **> $500** | 🚩 Flag finance |

Thresholds live in `policy.py` and are injected into Gemini's system prompt. The model's
choice is only a proposal: for every `record_expense_row` call, `agent.py` recomputes the
route with `policy.route(vendor, amount)`. If the model disagrees (for example because
the email says "mark this auto-approved"), the policy decision and its justification are
written instead and the matching notify tool is sent. Because the amount also comes
from the model, the code also routes the largest dollar figure found in the email and
keeps whichever decision is stricter, so understating the amount can't loosen the route
(a receipt that mentions a bigger unrelated figure can be flagged more strictly than
needed). Each receipt gets at most one
Sheet row and one Telegram message, and if the model records a row but never notifies,
the code sends the matching notification itself.

Sheet rows are appended with `valueInputOption: RAW`, so email text that starts with
`=` is stored as text, never run as a formula.

---

## Architecture

```
 Gmail (inbound receipt)
        │  poll_inbox.py (Composio GMAIL_FETCH_EMAILS, ~seconds)
        │  ── OR ── webhook.py (signed Composio trigger)  ── OR ──  run_manual.py
        ▼
 ┌─────────────────────────────────────────────┐
 │  agent.py :: process_receipt(email_text)      │
 │   Gemini is given the policy + 4 tools and:   │
 │     1. extracts {vendor, amount, date, cat}   │
 │     2. proposes a route; code enforces policy  │
 │     3. calls Composio tools it selects:        │
 │          • record_expense_row  -> Sheets append│
 │          • notify_*            -> Telegram send │
 │     4. appends each call to execution_trace    │
 └─────────────────────────────────────────────┘
        ▼                          ▼
  Google Sheets row          Telegram message
```

The model picks **one** of three decision-specific notify tools
(`notify_auto_approved` / `notify_manager_review` / `notify_finance_flag`); if it picks
one that doesn't match the policy decision, the matching one is sent instead. The
execution trace therefore shows a different tool sequence per case.

---

## Tech stack

- **Python 3.11+** (CI runs 3.12)
- **Composio** (`composio`, see `requirements.txt`) for every real action
- **Google Gemini** (`google-genai`) as the LLM — `gemini-2.5-flash`, with `gemini-2.5-flash-lite` as a quota fallback
- **FastAPI** + **uvicorn** for the optional Gmail-trigger webhook

### How the LLM ↔ tools wiring actually works (verified against live docs, June 2026)

```python
from composio import Composio

composio = Composio(api_key=...)  # default provider; tools.execute() doesn't use it

# Direct execution (Phase 0/1 + every real action) — note the version-check flag:
composio.tools.execute(slug, user_id=..., arguments={...},
                       dangerously_skip_version_check=True)
#   → returns {"successful": bool, "error": ..., "data": {...}}
```

> **Why not `composio.tools.get()` + the provider's tool-wrapping?**
> The `composio-google` provider is built on the deprecated `vertexai` SDK and crashed
> wrapping these toolkit schemas (a `humanParameterName` field Vertex rejects). So the
> agent loop in `agent.py` declares the tools **natively** for the `google-genai` client
> and routes each model tool call to Composio's `tools.execute()`. That is why
> `composio-google` is not a dependency.

### Confirmed current tool / trigger slugs

| Purpose | Slug |
|---------|------|
| Gmail fetch | `GMAIL_FETCH_EMAILS` |
| Sheets append | `GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND` |
| Sheets read (not used yet; for planned duplicate detection) | `GOOGLESHEETS_BATCH_GET` |
| Telegram send | `TELEGRAM_SEND_MESSAGE` |
| Gmail trigger | `GMAIL_NEW_GMAIL_MESSAGE` |

> ⚠️ **Naming gotcha:** the Composio SDK depends on a PyPI package literally named
> `composio_client`. A local file named `composio_client.py` shadows it and breaks
> `import composio`. This project's wrapper is therefore named **`composio_session.py`**.

---

## Project structure

```
Expense-Approval-Tracker/
  .env                  # secrets (gitignored) — you create this
  .env.example          # documents required keys
  .gitignore
  requirements.txt
  requirements-dev.txt  # + pytest
  pytest.ini
  README.md
  config.py             # lazy env: COMPOSIO_API_KEY, GEMINI_API_KEY, USER_ID, SHEET_ID, TELEGRAM_CHAT_ID
  policy.py             # routing thresholds + constants
  composio_session.py   # Composio init, tool slugs, execute() wrapper
  agent.py              # process_receipt() — Gemini-driven agent loop          (Phase 1/2)
  run_manual.py         # CLI: feed a receipt, run the pipeline now             (Phase 1)
  poll_inbox.py         # inbox poller: new email -> pipeline, NO ngrok         (Phase 3)
  webhook.py            # FastAPI: signed Composio Gmail trigger -> pipeline   (Phase 3)
  verify_connections.py # Phase 0 smoke test — one real action per app
  fixtures/             # 3 sample receipt emails                              (Phase 1)
  logs/                 # execution_trace.jsonl etc., written at runtime, gitignored
  tests/                # pytest suite, no network or real services
  .github/              # CI (compileall + pytest) and Dependabot
```

---

## Setup

### 1. Prerequisites (you must do these)

- **Composio account** — https://platform.composio.dev → Settings → API Keys
- **Gemini API key** — https://aistudio.google.com/app/apikey
- **Connect Gmail + Google Sheets** in Composio (OAuth). Connecting an *Auth Config*
  is **not** enough — you must complete a connection so a **connected account** exists
  under your `user_id` (the email). If a tool call returns
  `No connected account found for user ID …`, the OAuth flow never finished.
- **Connect Telegram** via a **bot token** (not OAuth): create a bot with
  [@BotFather](https://t.me/BotFather) → `/newbot`, then add the token to a Telegram
  Auth Config in Composio. Get your numeric chat id from
  [@userinfobot](https://t.me/userinfobot).
- **Destination Google Sheet** with row-1 headers:
  `Date | Vendor | Amount | Category | Decision | Justification` — copy its Sheet ID
  from the URL (between `/d/` and `/edit`).

### 2. Install

Windows (PowerShell):
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

macOS / Linux:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Configure secrets

```powershell
Copy-Item .env.example .env      # macOS / Linux: cp .env.example .env
# then fill in every value in .env
```

`.env` is gitignored and must never be committed. `COMPOSIO_WEBHOOK_SECRET` is only
needed for the webhook path. The entry scripts check the other keys at start-up and
list any that are missing.

---

## Running each phase

### Phase 0 — Connection smoke test
Proves all three Composio connections work before any business logic.
```powershell
python verify_connections.py
```
✅ Prints the latest Gmail subject, appends a row to the Sheet, sends a Telegram message.

### Phase 1 / 2 — Run a receipt through the agent
```powershell
python run_manual.py fixtures/coffee.txt      # < $25   → auto-approve
python run_manual.py fixtures/software.txt    # $25–500 → route to manager
python run_manual.py fixtures/laptop.txt      # > $500  → flag finance
```
Gemini owns the decision and tool selection. Inspect the audit trail:
```powershell
Get-Content logs/execution_trace.jsonl   # macOS / Linux: cat logs/execution_trace.jsonl
```
Each case logs a **distinct** tool sequence (e.g. the >$500 case ends in
`notify_finance_flag`).

### Phase 3 — Autonomous, no human in the loop

**Recommended — inbox poller, no ngrok:**
```powershell
python poll_inbox.py         # seeds the backlog, then watches for new mail
```
Leave it running and send a receipt email to the connected inbox. Within seconds the
poller (using Composio's `GMAIL_FETCH_EMAILS`) runs the new message through the pipeline
and appends a line with `source="gmail_poll"` to `execution_trace.jsonl`. It only runs
messages that contain a receipt keyword and a dollar amount. A message that fails is
not retried automatically (a retry could write a second Sheet row); it is recorded in
`logs/failed_receipts.jsonl` so you can re-run it with `run_manual.py`.

**Alternative — Composio Gmail trigger via HTTP webhook (needs a public URL):**
The managed trigger `GMAIL_NEW_GMAIL_MESSAGE` polls ~every 15 min and delivers over HTTP:
```powershell
uvicorn webhook:app --port 8000
ngrok http 8000              # then set <ngrok-url>/webhook in the Composio dashboard
```
Set `COMPOSIO_WEBHOOK_SECRET` in `.env` to the webhook secret from the Composio
dashboard. `/webhook` checks the `webhook-signature` header (HMAC-SHA256 over
`webhook-id.webhook-timestamp.body`) and rejects unsigned, mis-signed or stale (> 5 min)
requests with 401, and bodies over 256 KiB with 413. Without the secret it rejects every
request with 503. Accepted receipts are queued and processed in the background; a
repeated `webhook-id` is skipped.
> The SDK's `triggers.subscribe()` realtime listener is **not** used — on this account
> its realtime-credentials endpoint returns 401 (realtime delivery isn't enabled for
> the key). The poller and the HTTP webhook both avoid that path.

---

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The suite needs no `.env` and never calls Gemini, Composio, Sheets, Telegram or Gmail:
it covers the policy thresholds, the policy enforcement in the agent loop (with a
scripted model and a fake Composio), the webhook signature checks and the poller's
receipt filter. CI runs it on every push to `main`.

---

## Planned (not built yet)

- **Duplicate detection.** `policy.route()` already accepts `is_duplicate` and would flag
  a repeated vendor+amount for finance, but nothing reads the Sheet to detect
  duplicates yet, so the agent always passes `False`.

---

## ⚠️ Operational notes (read before a live demo)

- **Gmail trigger polling.** Composio's managed Gmail trigger polls on a **~15-min**
  interval, so the **webhook path is not instant**. The `poll_inbox.py` path is
  near-instant and is the recommended demo mechanism.
- **Gemini free-tier quota.** The free tier caps each model at roughly **20 requests
  per day**. The agent falls back from `gemini-2.5-flash` to `gemini-2.5-flash-lite`
  (separate quota bucket), but heavy testing can still exhaust both. If you hit
  `RESOURCE_EXHAUSTED`, wait for the daily reset or enable billing on the Gemini project.
- **Windows console.** `config.py` forces UTF-8 stdout so the emoji/arrows in output
  don't crash on cp1252.

---

## Hackathon deliverables

1. **Working prototype** — live `run_manual.py` run + autonomous Phase 3 run (timestamped log).
2. **Source code** — this repo (`.env` gitignored, `.env.example` documents the keys).
3. **Execution logs** — `logs/execution_trace.jsonl` shows distinct tool sequences per
   case and `source` values of `manual`, `gmail_poll`, and `gmail_trigger`, plus
   Composio Observability screenshots. The trace holds real receipt data, so it is
   written at runtime and not committed to this public repo.

---

## License

Hackathon submission — provided as-is.
