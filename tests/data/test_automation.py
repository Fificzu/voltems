"""Signals for the user's automations (D-145): cheap hour and PV surplus."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.voltems.data.automation import (
    CheapHour,
    PricedHour,
    cheap_hour,
    pv_surplus,
)

T0 = datetime(2026, 12, 8, 0, 0, tzinfo=UTC)


def day(prices: Sequence[float | None]) -> list[PricedHour]:
    return [PricedHour(T0 + timedelta(hours=i), p) for i, p in enumerate(prices)]


# G12w-like: cheap 0-6 and 13-15 (0.59), peak otherwise (1.19), then tomorrow the same.
ZONES: Sequence[float | None] = [0.59] * 6 + [1.19] * 7 + [0.59] * 2 + [1.19] * 9
HOURS = day([*ZONES, *ZONES])


def at(hour: int, minute: int = 30) -> datetime:
    return T0 + timedelta(hours=hour, minutes=minute)


def test_zone_tariff_cheap_zone_is_on_until_its_end() -> None:
    result = cheap_hour(HOURS, at(2))
    assert result == CheapHour(
        on=True,
        price=0.59,
        cheapest=0.59,
        threshold=0.64,
        until=T0 + timedelta(hours=6),
        next_start=None,
        known_hours=24,
    )


def test_peak_is_off_and_points_at_the_next_cheap_hour() -> None:
    result = cheap_hour(HOURS, at(8))
    assert result is not None
    assert not result.on
    assert result.next_start == T0 + timedelta(hours=13)


def test_dynamic_prices_only_the_cheapest_hours_within_the_margin() -> None:
    prices: Sequence[float | None] = [0.80, 0.52, 0.55, 0.58, 0.90] + [1.0] * 19
    hours = day(prices)
    assert cheap_hour(hours, at(1)).on  # type: ignore[union-attr]
    assert cheap_hour(hours, at(2)).on  # type: ignore[union-attr]  # 0.55 <= 0.52 + 0.05
    assert not cheap_hour(hours, at(0)).on  # type: ignore[union-attr]  # 0.80 > 0.57
    # Forward-looking: at 03:00 the cheaper hours are gone, 0.58 is the cheapest ahead.
    assert cheap_hour(hours, at(3)).on  # type: ignore[union-attr]
    later = cheap_hour(hours, at(4))  # 0.90, then only 1.00: the cheapest ahead
    assert later is not None
    assert later.on
    assert later.known_hours == 20


def test_unknown_price_now_is_unknown_and_unknown_hours_are_skipped() -> None:
    hours = day([None, 0.7, None, 0.6] + [1.0] * 20)
    assert cheap_hour(hours, at(0)) is None
    result = cheap_hour(hours, at(1))
    assert result is not None
    assert result.cheapest == 0.6
    assert result.next_start == T0 + timedelta(hours=3)


def test_too_few_known_prices_are_unknown() -> None:
    # 17.12 review: with only the current price known, every hour was "the cheapest".
    late = day([1.0] * 19 + [0.9] * 5)  # 19:00-23:00 known, tomorrow's prices missing
    assert cheap_hour(late, at(19)) is None  # 5 known hours
    assert cheap_hour(late, at(18)) is not None  # 6 known hours


def test_window_is_24_hours_from_now() -> None:
    # Tomorrow evening is cheaper, but beyond 24 h from 08:00 today it does not count.
    prices: Sequence[float | None] = [0.6] * 24 + [0.6] * 9 + [0.1] * 15
    result = cheap_hour(day(prices), at(8))
    assert result is not None
    assert result.on
    assert result.cheapest == 0.6


@pytest.mark.parametrize(
    ("reading", "expected"),
    [
        ((5000, 800, 0, -4100, 100, False), True),  # full battery, exporting
        ((5000, 800, -4000, -100, 60, False), False),  # all PV into the battery: nothing spare
        ((8000, 800, -5000, -2100, 60, False), True),  # battery at max charge, the rest exported
        ((5000, 800, 0, 0, 100, False), True),  # full, zero export: still spare
        ((5000, 800, 3000, -7000, 70, False), False),  # selling from the battery is not PV
        ((1100, 800, 0, -300, 100, False), False),  # 300 W: below the switch-on level
        ((1100, 800, 0, -300, 100, True), True),  # ... but keeps an on signal (hysteresis)
        ((900, 800, 0, -100, 100, True), False),  # 100 W: off
        ((5000, 800, 0, -4100, 96, True), True),  # stays on while the battery rests near full
        ((5000, 800, -3800, -300, 96, False), False),  # not full and barely exporting
    ],
)
def test_pv_surplus(
    reading: tuple[float, float, float, float, float, bool], expected: bool
) -> None:
    pv, load, battery, grid, soc, was_on = reading
    assert (
        pv_surplus(pv_w=pv, load_w=load, battery_w=battery, grid_w=grid, soc=soc, was_on=was_on)
        is expected
    )
