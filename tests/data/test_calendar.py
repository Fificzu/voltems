"""Polish public holidays and free days for tariff zones (D-042)."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.voltems.data.calendar import (
    easter_sunday,
    is_free_day,
    is_public_holiday,
    polish_holidays,
)


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2027, date(2027, 3, 28)),
        (2038, date(2038, 4, 25)),  # latest possible date
        (2285, date(2285, 3, 22)),  # earliest possible date
    ],
)
def test_easter_sunday(year: int, expected: date) -> None:
    assert easter_sunday(year) == expected


def test_holidays_2026_match_official_list() -> None:
    assert sorted(polish_holidays(2026)) == [
        date(2026, 1, 1),
        date(2026, 1, 6),
        date(2026, 4, 5),
        date(2026, 4, 6),
        date(2026, 5, 1),
        date(2026, 5, 3),
        date(2026, 5, 24),
        date(2026, 6, 4),
        date(2026, 8, 15),
        date(2026, 11, 1),
        date(2026, 11, 11),
        date(2026, 12, 24),
        date(2026, 12, 25),
        date(2026, 12, 26),
    ]


def test_christmas_eve_is_a_holiday_since_2025() -> None:
    assert not is_public_holiday(date(2024, 12, 24))
    assert is_public_holiday(date(2025, 12, 24))


def test_epiphany_is_a_holiday_since_2011() -> None:
    assert not is_public_holiday(date(2010, 1, 6))
    assert is_public_holiday(date(2011, 1, 6))


@pytest.mark.parametrize(
    ("day", "free"),
    [
        (date(2026, 11, 5), False),  # Thursday
        (date(2026, 11, 7), True),  # Saturday
        (date(2026, 11, 8), True),  # Sunday
        (date(2026, 11, 11), True),  # Wednesday, Independence Day
        (date(2026, 6, 4), True),  # Thursday, Corpus Christi
        (date(2026, 6, 5), False),  # Friday after Corpus Christi is a normal workday
    ],
)
def test_free_days(day: date, free: bool) -> None:
    assert is_free_day(day) is free
