"""Core pipeline: process_receipt(email_text).

Phase 2 — the agent owns the workflow.
Instead of a hardcoded if/else, Gemini is given the policy + a set of tools and
*decides* how to route each expense: it extracts the fields, picks which decision
tool to fire (auto-approve / manager / finance-flag), and writes the justification.
Composio executes every real action (Sheets + Telegram). Every tool call the model
makes is appended to logs/execution_trace.jsonl (hackathon Deliverable #3).

Why Gemini-native function declarations instead of composio.tools.get():
the composio_google provider is built on the deprecated `vertexai` SDK and crashes
wrapping these toolkit schemas (a `humanParameterName` field Vertex rejects). So we
declare the tools natively for the google-genai client and route each model tool
call to Composio's verified tools.execute() under the hood.
"""
import functools
import json
import time
from datetime import datetime, timezone

import config
import policy
from composio_session import SHEETS_APPEND, TELEGRAM_SEND, execute

from google import genai
from google.genai import types
from google.genai import errors as genai_errors


@functools.cache
def _client() -> genai.Client:
    """Create the Gemini client on first use, so importing this module needs no key."""
    return genai.Client(api_key=config.GEMINI_API_KEY)


# Primary + -lite fallback. The free tier caps each model at ~20 requests/day, so when
# the primary is exhausted we fall back to the lite model (separate quota bucket).
_MODELS = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]
_RETRY_CODES = {429, 503}
_TRACE_PATH = "logs/execution_trace.jsonl"

_SYSTEM = f"""You are an autonomous expense-approval agent. For the receipt email you
are given, you must:
1. Extract the vendor, total amount (a number), purchase date (YYYY-MM-DD), and a
   short category (Meals, Software, Hardware, Travel, Office, Other).
2. Decide the route using this policy, exactly:
     - amount < ${policy.AUTO_APPROVE_LIMIT}                -> AUTO_APPROVED
     - ${policy.AUTO_APPROVE_LIMIT} <= amount <= ${policy.MANAGER_LIMIT}   -> ROUTE_TO_MANAGER
     - amount > ${policy.MANAGER_LIMIT}                -> FLAG_FINANCE
3. Call record_expense_row exactly once to log the expense to the sheet.
4. Then call exactly ONE notify tool that matches your decision
   (notify_auto_approved / notify_manager_review / notify_finance_flag), with a
   single clear sentence justifying the decision.
Do not call any other combination. Use the tools — do not just reply with text."""

# --- Tool declarations the model chooses among -------------------------------
_RECORD_SCHEMA = {
    "type": "object",
    "properties": {
        "date": {"type": "string", "description": "Purchase date as YYYY-MM-DD"},
        "vendor": {"type": "string"},
        "amount": {"type": "number"},
        "category": {"type": "string"},
        "decision": {
            "type": "string",
            "enum": [policy.AUTO_APPROVED, policy.ROUTE_TO_MANAGER, policy.FLAG_FINANCE],
        },
        "justification": {"type": "string", "description": "One-sentence reason"},
    },
    "required": ["date", "vendor", "amount", "category", "decision", "justification"],
}
_NOTIFY_SCHEMA = {
    "type": "object",
    "properties": {"message": {"type": "string", "description": "One-sentence justification"}},
    "required": ["message"],
}

_TOOLS = types.Tool(function_declarations=[
    types.FunctionDeclaration(
        name="record_expense_row",
        description="Append the expense and its decision as a row in the Google Sheet.",
        parameters_json_schema=_RECORD_SCHEMA,
    ),
    types.FunctionDeclaration(
        name="notify_auto_approved",
        description="Notify that the expense was auto-approved (amount under the small limit).",
        parameters_json_schema=_NOTIFY_SCHEMA,
    ),
    types.FunctionDeclaration(
        name="notify_manager_review",
        description="Notify that the expense needs manager review (mid-range amount).",
        parameters_json_schema=_NOTIFY_SCHEMA,
    ),
    types.FunctionDeclaration(
        name="notify_finance_flag",
        description="Notify that the expense is flagged for finance (over limit or duplicate).",
        parameters_json_schema=_NOTIFY_SCHEMA,
    ),
])

_NOTIFY_EMOJI = {
    "notify_auto_approved": ("✅", policy.AUTO_APPROVED),
    "notify_manager_review": ("👤", policy.ROUTE_TO_MANAGER),
    "notify_finance_flag": ("🚩", policy.FLAG_FINANCE),
}


def _build_call(name: str, args: dict) -> tuple[str, dict]:
    """Map a model tool call -> (composio_slug, arguments)."""
    if name == "record_expense_row":
        return SHEETS_APPEND, {
            "spreadsheetId": config.SHEET_ID,
            "range": "Sheet1!A1",
            # RAW, not USER_ENTERED: vendor/justification come from untrusted email
            # text, and USER_ENTERED would run a value like "=IMPORTXML(...)" as a formula.
            "valueInputOption": "RAW",
            "values": [[
                args.get("date", ""),
                args.get("vendor", ""),
                args.get("amount", ""),
                args.get("category", ""),
                args.get("decision", ""),
                args.get("justification", ""),
            ]],
        }
    if name in _NOTIFY_EMOJI:
        emoji, decision = _NOTIFY_EMOJI[name]
        return TELEGRAM_SEND, {
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": f"{emoji} {decision.replace('_', ' ').title()}\n{args.get('message', '')}",
        }
    raise ValueError(f"Unknown tool call from model: {name}")


def _log(source: str, case: str, name: str, slug: str, args: dict, status: str) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "case": case,
        "tool": name,
        "composio_slug": slug,
        "arguments": args,
        "status": status,
    }
    with open(_TRACE_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def _send(chat, message):
    """chat.send_message with backoff on Gemini 429/503; re-raises the APIError if exhausted."""
    last_err = None
    for attempt in range(4):
        try:
            return chat.send_message(message)
        except genai_errors.APIError as e:
            if getattr(e, "code", None) not in _RETRY_CODES:
                raise
            last_err = e
            time.sleep(8 * (attempt + 1))
    raise last_err


def _new_chat(model: str):
    return _client().chats.create(
        model=model,
        config=types.GenerateContentConfig(
            system_instruction=_SYSTEM,
            tools=[_TOOLS],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        ),
    )


def process_receipt(email_text: str, source: str = "manual", case: str = "-") -> dict:
    """Let Gemini drive the routing + tool calls. Returns a summary dict.

    Model fallback wraps only the FIRST send (no side effects yet); once we have a
    response we commit to that model for the tool loop, so a fallback never double-writes.
    """
    first_prompt = f"Receipt email:\n---\n{email_text}\n---"
    chat = resp = last_err = None
    for model in _MODELS:
        chat = _new_chat(model)
        try:
            resp = _send(chat, first_prompt)
            break
        except genai_errors.APIError as e:
            if getattr(e, "code", None) not in _RETRY_CODES:
                raise
            last_err = e  # nothing executed yet — safe to try the next model
    if resp is None:
        raise RuntimeError(f"All Gemini models rate-limited (free-tier daily cap?): {last_err}")

    summary = {"fields": {}, "decision": None, "justification": None, "tools_called": []}

    for _ in range(6):  # bounded agent loop
        calls = resp.function_calls or []
        if not calls:
            break
        responses = []
        for fc in calls:
            args = dict(fc.args or {})
            slug, composio_args = _build_call(fc.name, args)
            result = execute(slug, composio_args)
            status = "success" if result.get("successful") else f"error: {result.get('error')}"
            _log(source, case, fc.name, slug, args, status)
            summary["tools_called"].append(fc.name)

            if fc.name == "record_expense_row":
                summary["fields"] = {k: args.get(k) for k in ("vendor", "amount", "date", "category")}
                summary["decision"] = args.get("decision")
                summary["justification"] = args.get("justification")

            responses.append(types.Part.from_function_response(
                name=fc.name, response={"status": status}
            ))
        resp = _send(chat, responses)

    return summary
