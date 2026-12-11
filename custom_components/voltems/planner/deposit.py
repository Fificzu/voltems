"""What a zloty in the prosumer deposit is worth, and prices as the planner weighs them (D-131).

Net-billing (as invoiced in 09.2026): energy sold goes to a deposit at RCE x 1.23, and the
deposit pays only the energy part of later bills, not distribution (cash). A deposit the house
cannot use up within 12 months comes back only in part (up to 20 %). So a zloty of deposit is
worth ``d`` (0..1) in cash, and a kWh bought costs distribution + energy x ``d``.

Pure, no HA imports.
"""

from __future__ import annotations

from datetime import date
from typing import Final

# Winter (November-February): the house uses more energy than it sells, so most of the
# deposit gets used; summer (March-October): PV fills it (09.2026: +147 zl net).
DEPOSIT_WINTER: Final = 0.8
DEPOSIT_SUMMER: Final = 0.6
WINTER_MONTHS: Final = frozenset({11, 12, 1, 2})
DEFAULT_DEPOSIT_VALUE: Final = 0.8


def deposit_value(day: date, *, auto: bool, manual: float) -> float:
    """Value of 1 zl of deposit on ``day``: by season when ``auto``, else ``manual``."""
    if not auto:
        return manual
    return DEPOSIT_WINTER if day.month in WINTER_MONTHS else DEPOSIT_SUMMER


def effective_buy(buy: float, distribution: float | None, deposit: float) -> float:
    """Return what a kWh bought costs: distribution in cash, the energy part from the deposit.

    Without a known distribution part the whole price counts as energy.
    """
    dist = min(max(distribution or 0.0, 0.0), buy) if buy > 0 else 0.0
    return dist + (buy - dist) * deposit


def effective_sell(sell: float, deposit: float) -> float:
    """Return what a kWh sold is worth: its deposit value."""
    return sell * deposit
