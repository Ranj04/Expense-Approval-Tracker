"""Composio v3 client init + tool slug constants + thin direct-execute wrappers.

NOTE: this file is named composio_session.py (NOT composio_client.py) on purpose.
The Composio SDK depends on a PyPI package literally named `composio_client`, and a
local module of that name shadows it (cwd wins on sys.path), breaking `import composio`.

Only composio.tools.execute(slug, user_id=..., arguments={...}) is used. The
provider-specific agent path (composio.tools.get / provider.execute_tool_call) is not:
agent.py declares the tools natively for google-genai and runs every model tool call
through execute() below. tools.execute() does not go through the provider, so the
client uses Composio's default provider and the composio-google package (built on the
deprecated vertexai SDK) is not needed.
"""
import functools

import config  # loads .env on import; keys are read lazily

from composio import Composio

# Tool slugs — confirmed current (not deprecated) from the Composio toolkit docs.
GMAIL_FETCH = "GMAIL_FETCH_EMAILS"
SHEETS_APPEND = "GOOGLESHEETS_SPREADSHEETS_VALUES_APPEND"
SHEETS_GET = "GOOGLESHEETS_BATCH_GET"
TELEGRAM_SEND = "TELEGRAM_SEND_MESSAGE"



@functools.cache
def client() -> Composio:
    """Create the Composio client on first use, so importing this module needs no key."""
    return Composio(api_key=config.COMPOSIO_API_KEY)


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
