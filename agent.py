"""Core pipeline: process_receipt(email_text).

Gemini reads the receipt email, extracts the fields (vendor, amount, date, category),
proposes a route and writes the justification, and chooses which tools to call
(record_expense_row, then one notify_* tool). Composio executes every real action
(Sheets + Telegram). Each executed tool call is appended to logs/execution_trace.jsonl.

The route itself is enforced in code: the email body is untrusted input that can try to
talk the model into a different decision, so every record_expense_row call is re-routed
with policy.route(vendor, amount). If the model's decision disagrees, the policy wins
(its justification is used and the matching notify tool is sent instead). Each receipt
gets at most one Sheet row and at most one notification.

Why Gemini-native function declarations instead of composio.tools.get():
the composio_google provider is built on the deprecated `vertexai` SDK and crashes
wrapping these toolkit schemas (a `humanParameterName` field Vertex rejects). So we
declare the tools natively for the google-genai client and route each model tool
call to Composio's verified tools.execute() under the hood.
"""
import functools
import json
import re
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
        description="Notify that the expense is flagged for finance (amount over the manager limit).",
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


_DECISION_TOOL = {decision: tool for tool, (_, decision) in _NOTIFY_EMOJI.items()}


def _parse_amount(value) -> float | None:
    """Coerce the model's amount (number or text like "$1,299.00") to a float."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        amount = float(value)
    else:
        try:
            amount = float(str(value).replace("$", "").replace(",", "").strip())
        except ValueError:
            return None
    if amount != amount or amount < 0 or amount == float("inf"):  # NaN, negative, inf
        return None
    return amount


_DOLLAR_AMOUNT = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
# Strictness order, so a decision can only be made stricter, never looser.
_RANK = {policy.AUTO_APPROVED: 0, policy.ROUTE_TO_MANAGER: 1, policy.FLAG_FINANCE: 2}


def _largest_dollar_amount(text: str) -> float | None:
    """The largest "$<number>" in the email, or None if it has none."""
    amounts = [_parse_amount(m) for m in _DOLLAR_AMOUNT.findall(text or "")]
    amounts = [a for a in amounts if a is not None]
    return max(amounts) if amounts else None


class ReceiptNotProcessed(RuntimeError):
    """process_receipt could not record the row and send the notification."""

    def __init__(self, message: str, summary: dict) -> None:
        super().__init__(f"{message} (tools called: {summary['tools_called']})")
        self.summary = summary


class _ReceiptState:
    """What has already happened for one receipt: at most one row, at most one notify."""

    def __init__(self, email_text: str = "") -> None:
        self.email_max_amount = _largest_dollar_amount(email_text)
        self.fields: dict = {}
        self.decision: str | None = None
        self.justification: str | None = None
        self.model_decision: str | None = None
        self.notified = False
        self.tools_called: list[str] = []

    def summary(self) -> dict:
        return {
            "fields": self.fields,
            "decision": self.decision,
            "justification": self.justification,
            "model_decision": self.model_decision,
            "overridden": self.decision is not None and self.model_decision != self.decision,
            "tools_called": self.tools_called,
        }


def _run(state: _ReceiptState, name: str, args: dict, source: str, case: str) -> str:
    slug, composio_args = _build_call(name, args)
    result = execute(slug, composio_args)
    status = "success" if result.get("successful") else f"error: {result.get('error')}"
    _log(source, case, name, slug, args, status)
    state.tools_called.append(name)
    return status


def _record(state: _ReceiptState, args: dict, source: str, case: str) -> str:
    if state.decision is not None:
        return "skipped: the expense row was already recorded for this receipt"
    amount = _parse_amount(args.get("amount"))
    if amount is None:
        return "error: amount must be a non-negative number; nothing was recorded"
    vendor = str(args.get("vendor", ""))
    # The route comes from policy.route(), never from the model: the model reads
    # untrusted email text, so its own decision is only kept for the summary.
    decision, policy_reason = policy.route(vendor, amount)
    # The amount itself also comes from the model, so email text could talk it into a
    # smaller number. Route the largest dollar figure in the email too and keep the
    # stricter decision: that can only tighten the route, never loosen it.
    if state.email_max_amount is not None and state.email_max_amount > amount:
        email_decision, email_reason = policy.route(vendor, state.email_max_amount)
        if _RANK[email_decision] > _RANK[decision]:
            decision, policy_reason = email_decision, email_reason
    model_decision = args.get("decision")
    justification = args.get("justification") if model_decision == decision else None
    justification = justification or policy_reason
    row = {**args, "amount": amount, "decision": decision, "justification": justification,
           "model_decision": model_decision}
    status = _run(state, "record_expense_row", row, source, case)
    if not status.startswith("success"):
        return status  # nothing recorded; the model may retry
    state.fields = {k: row.get(k) for k in ("vendor", "amount", "date", "category")}
    state.decision, state.justification, state.model_decision = (
        decision, justification, model_decision
    )
    if model_decision != decision:
        return f"success (decision set to {decision} by policy; call {_DECISION_TOOL[decision]})"
    return status


def _notify(state: _ReceiptState, name: str, message: str | None, source: str, case: str) -> str:
    status = _run(state, name, {"message": message or state.justification}, source, case)
    state.notified = status == "success"
    return status


def _handle_call(state: _ReceiptState, name: str, args: dict, source: str, case: str) -> str:
    """Run one model tool call under the policy. Returns the status sent back to the model."""
    if name == "record_expense_row":
        return _record(state, args, source, case)
    if name in _NOTIFY_EMOJI:
        if state.decision is None:
            return "error: call record_expense_row before any notify tool"
        if state.notified:
            return "skipped: a notification was already sent for this receipt"
        required = _DECISION_TOOL[state.decision]
        # A notify that doesn't match the policy decision is replaced by the right one.
        message = args.get("message") if name == required else None
        return _notify(state, required, message, source, case)
    return f"error: unknown tool {name}"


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

    state = _ReceiptState(email_text)
    for _ in range(6):  # bounded agent loop
        calls = resp.function_calls or []
        if not calls:
            break
        responses = []
        for fc in calls:
            status = _handle_call(state, fc.name, dict(fc.args or {}), source, case)
            responses.append(types.Part.from_function_response(
                name=fc.name, response={"status": status}
            ))
        resp = _send(chat, responses)

    # The model recorded the row but stopped before notifying: send the notify the
    # policy requires, so every recorded expense gets exactly one Telegram message.
    if state.decision is not None and not state.notified:
        _notify(state, _DECISION_TOOL[state.decision], state.justification, source, case)

    # Don't report success unless the Sheet row and the notification both went through;
    # callers (poller, webhook) then record or log the failure.
    if state.decision is None:
        raise ReceiptNotProcessed("no expense row was recorded", state.summary())
    if not state.notified:
        raise ReceiptNotProcessed("the expense row was recorded but no notification was sent",
                                  state.summary())
    return state.summary()
