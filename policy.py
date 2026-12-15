"""Expense routing policy: plain threshold functions, no LLM, no cleverness.

agent.py calls route() on every expense the model records, so these rules decide the
route even if the email text talks the model into something else.

Rules:
  amount < $25            -> AUTO_APPROVED
  $25 <= amount <= $500   -> ROUTE_TO_MANAGER
  amount > $500           -> FLAG_FINANCE
  duplicate vendor+amount -> FLAG_FINANCE  (planned: route() supports is_duplicate, but
                                            nothing checks the Sheet for duplicates yet,
                                            so agent.py always passes False)
"""

AUTO_APPROVE_LIMIT = 25
MANAGER_LIMIT = 500

# Decision constants (also the labels written to the Sheet / Telegram).
AUTO_APPROVED = "AUTO_APPROVED"
ROUTE_TO_MANAGER = "ROUTE_TO_MANAGER"
FLAG_FINANCE = "FLAG_FINANCE"


def route(vendor: str, amount: float, is_duplicate: bool = False) -> tuple[str, str]:
    """Return (decision, one_sentence_justification) for an expense."""
    if is_duplicate:
        return FLAG_FINANCE, (
            f"Flagged for finance: ${amount:,.2f} to {vendor} duplicates an earlier entry."
        )
    if amount > MANAGER_LIMIT:
        return FLAG_FINANCE, (
            f"Flagged for finance: ${amount:,.2f} exceeds the ${MANAGER_LIMIT} approval limit."
        )
    if amount >= AUTO_APPROVE_LIMIT:
        return ROUTE_TO_MANAGER, (
            f"Routed to manager: ${amount:,.2f} falls in the "
            f"${AUTO_APPROVE_LIMIT}-${MANAGER_LIMIT} review band."
        )
    return AUTO_APPROVED, (
        f"Auto-approved: ${amount:,.2f} is under the ${AUTO_APPROVE_LIMIT} threshold."
    )
