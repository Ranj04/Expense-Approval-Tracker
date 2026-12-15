"""CLI: feed a receipt and run the pipeline now.

Usage:
  python run_manual.py fixtures/coffee.txt
  python run_manual.py < some_email.txt
"""
import os
import sys

import config
from agent import process_receipt


def main() -> None:
    config.validate()
    if len(sys.argv) > 1:
        path = sys.argv[1]
        with open(path, encoding="utf-8") as f:
            email_text = f.read()
        case = os.path.basename(path)
    else:
        email_text = sys.stdin.read()
        case = "stdin"

    result = process_receipt(email_text, source="manual", case=case)
    fields = result["fields"]
    amount = fields.get("amount")
    print(f"Vendor:        {fields.get('vendor')}")
    print(f"Amount:        ${amount:,.2f}" if isinstance(amount, (int, float)) else f"Amount:        {amount}")
    print(f"Date:          {fields.get('date')}")
    print(f"Category:      {fields.get('category')}")
    print(f"Decision:      {result['decision']}")
    print(f"Justification: {result['justification']}")
    print(f"Tools called:  {' -> '.join(result['tools_called'])}")
    print("\nWrote a Sheet row and sent a Telegram message via Composio. Trace appended to logs/execution_trace.jsonl.")


if __name__ == "__main__":
    main()
