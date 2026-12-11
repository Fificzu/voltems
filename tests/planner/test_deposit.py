"""Deposit value and prices as the planner weighs them (D-131)."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.voltems.planner.deposit import (
    deposit_value,
    effective_buy,
    effective_sell,
)


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 11, 1), 0.8),
        (date(2027, 2, 28), 0.8),
        (date(2027, 3, 1), 0.6),
        (date(2026, 10, 31), 0.6),
    ],
)
def test_season_by_month(day: date, expected: float) -> None:
    assert deposit_value(day, auto=True, manual=0.3) == expected
    assert deposit_value(day, auto=False, manual=0.3) == 0.3


def test_distribution_is_cash_energy_counts_at_the_deposit() -> None:
    # Invoice 09.2026 peak: 1.1937 of which 0.3859 distribution.
    assert effective_buy(1.1937, 0.3859, 1.0) == pytest.approx(1.1937)
    assert effective_buy(1.1937, 0.3859, 0.5) == pytest.approx(0.3859 + 0.8078 * 0.5)
    assert effective_buy(1.1937, None, 0.5) == pytest.approx(1.1937 * 0.5)  # all energy
    assert effective_buy(-0.1, 0.2, 0.5) == pytest.approx(-0.05)  # a negative price is energy
    assert effective_sell(1.5, 0.8) == pytest.approx(1.2)
