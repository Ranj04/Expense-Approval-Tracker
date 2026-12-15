"""Composio v3 client init + tool slug constants + thin direct-execute wrappers.

NOTE: this file is named composio_session.py (NOT composio_client.py) on purpose.
The Composio SDK depends on a PyPI package literally named `composio_client`, and a
local module of that name shadows it (cwd wins on sys.path), breaking `import composio`.

Verified against live Composio v3 docs (June 2026):
  - Composio(provider=GoogleProvider())              # providers/google (Gemini)
  - composio.tools.execute(slug, user_id=..., arguments={...})  # the only call this code uses

The provider's own agent path (composio.tools.get / provider.execute_tool_call) is not
used: agent.py declares the tools natively for google-genai and every model tool call
is run through execute() below.
"""
import functools

import config  # loads .env on import; keys are read lazily

from composio import Composio
from composio_google import GoogleProvider

# Tool slugs — confirmed current (not deprecated) from the Composio toolkit docs.
GMAIL_FETCH = "GMAIL_FETCH_EMAILS"
SHEETS_APPEND = "GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND"
SHEETS_GET = "GOOGLESHEETS_BATCH_GET"
TELEGRAM_SEND = "TELEGRAM_SEND_MESSAGE"



@functools.cache
def client() -> Composio:
    """Create the Composio client on first use, so importing this module needs no key."""
    return Composio(provider=GoogleProvider(), api_key=config.COMPOSIO_API_KEY)


def execute(slug: str, arguments: dict) -> dict:
    """Run a single Composio tool directly (no LLM in the loop).

    dangerously_skip_version_check=True pins to the 'latest' toolkit version —
    v3 requires an explicit version for manual execute(), and this matches what
    Composio's own agent path (tools.get) does internally.
    """
    return client().tools.execute(
        slug,
        user_id=config.USER_ID,
        arguments=arguments,
        dangerously_skip_version_check=True,
    )
