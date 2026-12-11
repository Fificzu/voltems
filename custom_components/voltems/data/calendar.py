"""Polish calendar for tariff zones (D-042).

Public holidays ("dni ustawowo wolne od pracy", Ustawa o dniach wolnych od pracy) and free days.
Own implementation instead of the ``holidays`` package: HA's ``workday`` integration pins that
package to an exact version, so depending on it ourselves would risk a requirements conflict.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import cache
from typing import Final

# Fixed-date holidays: (month, day, first year it applies).
_FIXED: Final = (
    (1, 1, 1951),  # Nowy Rok
    (1, 6, 2011),  # Trzech Króli
    (5, 1, 1951),  # Święto Pracy
    (5, 3, 1990),  # Święto Konstytucji 3 Maja
    (8, 15, 1951),  # Wniebowzięcie NMP
    (11, 1, 1951),  # Wszystkich Świętych
    (11, 11, 1989),  # Święto Niepodległości
    (12, 24, 2025),  # Wigilia
    (12, 25, 1951),  # Boże Narodzenie (1. dzień)
    (12, 26, 1951),  # Boże Narodzenie (2. dzień)
)

# Movable holidays as offsets from Easter Sunday.
_EASTER_OFFSETS: Final = (
    0,  # Wielkanoc
    1,  # Poniedziałek Wielkanocny
    49,  # Zielone Świątki (always a Sunday)
    60,  # Boże Ciało
)

_SATURDAY: Final = 5


def easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian / Meeus-Jones-Butcher algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day = divmod(h + ell - 7 * m + 114, 31)
    return date(year, month, day + 1)


@cache
def polish_holidays(year: int) -> frozenset[date]:
    """All statutory public holidays in Poland in ``year``."""
    fixed = {date(year, month, day) for month, day, since in _FIXED if year >= since}
    easter = easter_sunday(year)
    movable = {easter + timedelta(days=offset) for offset in _EASTER_OFFSETS}
    return frozenset(fixed | movable)


def is_public_holiday(day: date) -> bool:
    """Return whether ``day`` is a statutory public holiday."""
    return day in polish_holidays(day.year)


def is_free_day(day: date) -> bool:
    """Return whether ``day`` is a Saturday, Sunday or public holiday (e.g. G12w off-peak)."""
    return day.weekday() >= _SATURDAY or is_public_holiday(day)
