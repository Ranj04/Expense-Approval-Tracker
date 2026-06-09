# Expense-Approval Agent

An **autonomous expense-approval agent** built for the **Composio Agentic Execution Hackathon** (theme: *"doing over reasoning"*).

It ingests a receipt email, uses **Google Gemini** to extract structured fields and *decide* how to route the expense against a policy, then **executes real actions across three apps via Composio**:

1. 📥 **Gmail** — an inbound receipt email triggers the pipeline (no human presses "go")
2. 📊 **Google Sheets** — appends a row recording the expense and the decision
3. 💬 **Telegram** — sends an approval / flag message with a one-sentence justification

The point isn't reasoning *about* expenses — it's an agent that **does** the work end-to-end across three live systems.

---

## What makes this an agent (not Zapier)

| Layer | Phase | What happens |
|-------|-------|--------------|
| **Decision** | 2 | Gemini *owns* routing — it's given the policy + a set of tools and decides which to call and writes the justification. Not a hardcoded `if/else`. |
| **Execution** | 1–3 | Real writes to Google Sheets and Telegram via Composio — not just reads. |
| **Autonomy** | 3 | A new inbound Gmail message fires the whole pipeline with zero human interaction on the final action. |
| **Auditability** | 2 | Every model tool-call decision is appended to `logs/execution_trace.jsonl`. |

---

## Routing policy

| Condition | Decision |
|-----------|----------|
| Amount **< $25** | ✅ Auto-approve |
| Amount **$25 – $500** | 👤 Route to manager |
| Amount **> $500** (or duplicate vendor+amount) | 🚩 Flag finance |

Thresholds live in `policy.py` and are injected into Gemini's system prompt, so the
model applies exactly the same rule it's told.

---

## Architecture

```
 Gmail (inbound receipt)
        │  poll_inbox.py (Composio GMAIL_FETCH_EMAILS, ~seconds)  ── OR ──  run_manual.py
        ▼
 ┌─────────────────────────────────────────────┐
 │  agent.py :: process_receipt(email_text)      │
 │   Gemini is given the policy + 4 tools and:   │
 │     1. extracts {vendor, amount, date, cat}   │
 │     2. decides the route per policy.py         │
 │     3. calls Composio tools it selects:        │
 │          • record_expense_row  -> Sheets append│
 │          • notify_*            -> Telegram send │
 │     4. appends each call to execution_trace    │
 └─────────────────────────────────────────────┘
        ▼                          ▼
  Google Sheets row          Telegram message
```

The model picks **one** of three decision-specific notify tools
(`notify_auto_approved` / `notify_manager_review` / `notify_finance_flag`), so the
execution trace shows a different tool sequence per case.

---

## Tech stack

- **Python 3.10+**
- **Composio** (`composio==0.13.1`) with the Google provider package (`composio-google`)
- **Google Gemini** (`google-genai`) as the LLM — `gemini-2.5-flash`, with `gemini-2.5-flash-lite` as a quota fallback
- **FastAPI** + **uvicorn** for the optional Gmail-trigger webhook

### How the LLM ↔ tools wiring actually works (verified against live docs, June 2026)

```python
from composio import Composio
from composio_google import GoogleProvider

composio = Composio(provider=GoogleProvider(), api_key=...)

# Direct execution (Phase 0/1 + every real action) — note the version-check flag:
composio.tools.execute(slug, user_id=..., arguments={...},
                       dangerously_skip_version_check=True)
#   → returns {"successful": bool, "error": ..., "data": {...}}
```

> **Why not `composio.tools.get()` + the provider's tool-wrapping?**
> `composio-google` is built on the deprecated `vertexai` SDK and crashes wrapping
> these toolkit schemas (a `humanParameterName` field Vertex rejects). So the agent
> loop in `agent.py` declares the tools **natively** for the `google-genai` client and
> routes each model tool call to Composio's verified `tools.execute()`.

### Confirmed current tool / trigger slugs

| Purpose | Slug |
|---------|------|
| Gmail fetch | `GMAIL_FETCH_EMAILS` |
| Sheets append | `GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND` |
| Sheets read | `GOOGLESHEETS_BATCH_GET` |
| Telegram send | `TELEGRAM_SEND_MESSAGE` |
| Gmail trigger | `GMAIL_NEW_GMAIL_MESSAGE` |

> ⚠️ **Naming gotcha:** the Composio SDK depends on a PyPI package literally named
> `composio_client`. A local file named `composio_client.py` shadows it and breaks
> `import composio`. This project's wrapper is therefore named **`composio_session.py`**.

---

## Project structure

```
expense-agent/
  .env                  # secrets (gitignored) — you create this
  .env.example          # documents required keys
  .gitignore
  requirements.txt
  README.md
  config.py             # loads env: COMPOSIO_API_KEY, GEMINI_API_KEY, USER_ID, SHEET_ID, TELEGRAM_CHAT_ID
  policy.py             # routing thresholds + constants
  composio_session.py   # Composio init, tool slugs, execute() wrapper
  agent.py              # process_receipt() — Gemini-driven agent loop          (Phase 1/2)
  run_manual.py         # CLI: feed a receipt, run the pipeline now             (Phase 1)
  poll_inbox.py         # inbox poller: new email -> pipeline, NO ngrok         (Phase 3)
  webhook.py            # FastAPI: Composio Gmail trigger -> pipeline (HTTP)    (Phase 3)
  verify_connections.py # Phase 0 smoke test — one real action per app
  fixtures/             # 3 sample receipt emails                              (Phase 1)
  logs/                 # execution_trace.jsonl written at runtime (Deliverable #3)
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

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Configure secrets

```powershell
Copy-Item .env.example .env
# then fill in every value in .env
```

`.env` is gitignored and must never be committed.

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
Get-Content logs/execution_trace.jsonl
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
and appends a line with `source="gmail_poll"` to `execution_trace.jsonl`.

**Alternative — Composio Gmail trigger via HTTP webhook (needs a public URL):**
The managed trigger `GMAIL_NEW_GMAIL_MESSAGE` polls ~every 15 min and delivers over HTTP:
```powershell
uvicorn webhook:app --port 8000
ngrok http 8000              # then set <ngrok-url>/webhook in the Composio dashboard
```
> The SDK's `triggers.subscribe()` realtime listener is **not** used — on this account
> its realtime-credentials endpoint returns 401 (realtime delivery isn't enabled for
> the key). The poller and the HTTP webhook both avoid that path.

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
   Composio Observability screenshots.

---

## License

Hackathon submission — provided as-is.
