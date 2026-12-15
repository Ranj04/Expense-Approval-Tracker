import pytest

import policy


@pytest.mark.parametrize("amount, expected", [
    (0, policy.AUTO_APPROVED),
    (24.99, policy.AUTO_APPROVED),
    (25, policy.ROUTE_TO_MANAGER),
    (500, policy.ROUTE_TO_MANAGER),
    (500.01, policy.FLAG_FINANCE),
    (900, policy.FLAG_FINANCE),
])
def test_route_thresholds(amount, expected):
    decision, reason = policy.route("Vendor", amount)
    assert decision == expected
    assert reason


def test_duplicate_flags_finance_even_when_small():
    decision, reason = policy.route("Blue Bottle", 5, is_duplicate=True)
    assert decision == policy.FLAG_FINANCE
    assert "duplicates" in reason
