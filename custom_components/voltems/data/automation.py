"""Signals for the user's own automations (D-145): a cheap hour and a PV surplus.

Pure functions, no HA: the binary sensors feed them prices and the inverter state.

- Cheap hour: the current BUY price is at most the cheapest BUY of the next 24 hours plus a small
  margin. On a zone tariff that is the whole cheaper zone, on dynamic prices the few cheapest
  hours. Good for an EV charger, a boiler or a dishwasher.
- PV surplus: the house is covered and the battery is full or already charging with less than
  the PV gives, so the rest goes to the grid. Good for a water heater (power-to-heat). The battery
  selling to the grid is not a surplus. Hysteresis keeps it from flapping on a passing cloud.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

CHEAP_MARGIN_PLN: Final = 0.05  # gross PLN/kWh above the cheapest hour still counts as cheap
CHEAP_WINDOW: Final = timedelta(hours=24)
# Known prices needed from now on (the current hour included) to call an hour cheap: with the
# current price alone, every hour was "the cheapest" (17.12 review). Day-ahead prices come by
# about 14:00, so fewer known hours mean tomorrow's prices are missing late in the day.
MIN_KNOWN_HOURS: Final = 6

SURPLUS_ON_W: Final = 500.0  # spare PV to switch on
SURPLUS_OFF_W: Final = 200.0  # ... and to stay on (hysteresis)
BATTERY_FULL_SOC: Final = 98.0
BATTERY_FULL_KEEP_SOC: Final = 95.0
DISCHARGE_TOLERANCE_W: Final = 100.0  # battery discharging more than this: not a PV surplus


@dataclass(frozen=True, slots=True)
class PricedHour:
    """Start of an hour and its gross BUY price (None = unknown)."""

    start: datetime
    buy: float | None


@dataclass(frozen=True, slots=True)
class CheapHour:
    """Whether now is cheap, against what, and until when."""

    on: bool
    price: float
    cheapest: float
    threshold: float
    until: datetime | None  # end of the current cheap run (on)
    next_start: datetime | None  # start of the next cheap hour (off)
    known_hours: int  # hours with a known price from now (fewer before tomorrow's prices)


def cheap_hour(hours: Sequence[PricedHour], now: datetime) -> CheapHour | None:
    """Cheap-hour signal from the hours of today and tomorrow; None when it cannot be told.

    Forward-looking: only hours from the current one to 24 h ahead count, unknown prices are
    skipped. So "cheap" means "no cheaper hour ahead among the known prices" (``known_hours``).
    Unknown (None) when the price now is unknown or fewer than ``MIN_KNOWN_HOURS`` are known.
    """
    current = next((h for h in hours if h.start <= now < h.start + timedelta(hours=1)), None)
    if current is None or current.buy is None:
        return None
    window = sorted(
        (h for h in hours if current.start <= h.start < current.start + CHEAP_WINDOW),
        key=lambda h: h.start,
    )
    known = [h for h in window if h.buy is not None]
    if len(known) < MIN_KNOWN_HOURS:
        return None
    cheapest = min(h.buy for h in known if h.buy is not None)
    threshold = round(cheapest + CHEAP_MARGIN_PLN, 4)

    def is_cheap(hour: PricedHour) -> bool:
        return hour.buy is not None and hour.buy <= threshold

    on = is_cheap(current)
    until: datetime | None = None
    next_start: datetime | None = None
    if on:
        end = current.start + timedelta(hours=1)
        for hour in window:
            if hour.start == end and is_cheap(hour):
                end += timedelta(hours=1)
        until = end
    else:
        next_start = next(
            (h.start for h in window if h.start > current.start and is_cheap(h)), None
        )
    return CheapHour(on, current.buy, cheapest, threshold, until, next_start, len(known))


def pv_surplus_w(pv_w: float, load_w: float) -> float:
    """PV power left after the house."""
    return pv_w - load_w


def pv_surplus(  # noqa: PLR0913 - the inverter's readings, all keyword-only
    *,
    pv_w: float,
    load_w: float,
    battery_w: float,
    grid_w: float,
    soc: float,
    was_on: bool,
) -> bool:
    """Spare PV now, with hysteresis (canonical signs: battery > 0 discharge, grid > 0 import)."""
    if battery_w > DISCHARGE_TOLERANCE_W:
        return False  # the battery feeds the house or sells: not a PV surplus
    limit = SURPLUS_OFF_W if was_on else SURPLUS_ON_W
    full = soc >= (BATTERY_FULL_KEEP_SOC if was_on else BATTERY_FULL_SOC)
    exporting = -grid_w >= limit
    return pv_surplus_w(pv_w, load_w) >= limit and (full or exporting)
