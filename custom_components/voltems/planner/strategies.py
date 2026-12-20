"""Strategy parameters (04, D-004, D-071, D-088)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from .simulate import Action


class Strategy(StrEnum):
    """User-selectable strategy. Arbitrage is a separate switch (D-071)."""

    SAFETY = "safety"
    BALANCED = "balanced"
    MAX_PROFIT = "max_profit"


class ArbitrageMode(StrEnum):
    """Selling grid energy too (D-071, D-088); only in Max profit."""

    OFF = "off"
    SINGLE = "single"  # one sale window a day; grid charging only in the cheapest zone
    FULL = "full"  # any number of sales, grid charging in any zone


@dataclass(frozen=True, slots=True)
class StrategyParams:
    """How a strategy plans."""

    pv_quantile: str  # "p10" | "p50"
    extra_reserve_pp: int
    # At most 1: energy left at the end is never worth more than refilling or using it (D-153).
    # Caution comes from the extra reserve, not from valuing the end higher.
    v_term_coef: float
    # The actions the DP may choose (one pass with all of them since D-085; the list of passes
    # it replaced always had one entry, 20.12 review).
    allowed: frozenset[Action]
    # Grid energy is never sold: the DP tracks its share in the battery (D-085).
    track_origin: bool = False
    # One battery sale window per local day, grid charging only in the cheapest zone (D-088).
    single_window: bool = False


_BASE: Final = frozenset({Action.SELF_USE, Action.HOLD})
_CHARGE: Final = _BASE | {Action.GRID_CHARGE}
_SELL: Final = _BASE | {Action.BATTERY_SELL}
_ALL: Final = _CHARGE | _SELL

PARAMS: Final[dict[Strategy, StrategyParams]] = {
    Strategy.SAFETY: StrategyParams("p10", 20, 1.0, _CHARGE),
    Strategy.BALANCED: StrategyParams("p50", 5, 1.0, _CHARGE),
    # One pass with every action; the DP keeps grid energy out of sales (D-085). Before that,
    # two passes (sell or charge, never both) missed "sell in the evening, charge at night".
    Strategy.MAX_PROFIT: StrategyParams("p50", 0, 0.9, _ALL, track_origin=True),
}


def params(strategy: Strategy, *, arbitrage: ArbitrageMode) -> StrategyParams:
    """Parameters; arbitrage also sells grid energy (no origin tracking, 04, D-085, D-088)."""
    base = PARAMS[strategy]
    if arbitrage is ArbitrageMode.OFF or strategy is not Strategy.MAX_PROFIT:
        return base
    return StrategyParams(
        base.pv_quantile,
        base.extra_reserve_pp,
        base.v_term_coef,
        _ALL,
        single_window=arbitrage is ArbitrageMode.SINGLE,
    )
