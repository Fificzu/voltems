"""Household consumption for the simulator: a daily shape, the yearly total and add-ons.

The integration learns consumption from Home Assistant history; a visitor has none, so the bar's
profile and add-ons (heat pump, night EV charging, remote work, air conditioning, boiler) build
an hourly forecast of the same form.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, tzinfo
import math
from typing import Final

from custom_components.voltems.data.calendar import is_free_day
from custom_components.voltems.data.rce import local_day_bounds

HOUR: Final = timedelta(hours=1)

# Relative hourly shapes (local hours 0..23) of a working day and a free day.
# fmt: off
SHAPES: Final[dict[str, tuple[tuple[float, ...], tuple[float, ...]]]] = {
    "evening": (
        (0.6, 0.5, 0.5, 0.5, 0.5, 0.6, 1.0, 1.4, 1.0, 0.6, 0.6, 0.6,
         0.7, 0.7, 0.7, 0.8, 1.1, 1.6, 2.0, 2.1, 1.9, 1.6, 1.2, 0.8),
        (0.6, 0.5, 0.5, 0.5, 0.5, 0.5, 0.6, 0.8, 1.1, 1.3, 1.3, 1.3,
         1.4, 1.3, 1.1, 1.1, 1.2, 1.5, 1.8, 1.9, 1.7, 1.5, 1.1, 0.8),
    ),
    "day": (
        (0.6, 0.5, 0.5, 0.5, 0.5, 0.6, 0.9, 1.2, 1.3, 1.3, 1.3, 1.3,
         1.4, 1.3, 1.3, 1.3, 1.3, 1.4, 1.5, 1.5, 1.3, 1.1, 0.9, 0.7),
        (0.6, 0.5, 0.5, 0.5, 0.5, 0.5, 0.6, 0.8, 1.1, 1.3, 1.3, 1.3,
         1.4, 1.3, 1.2, 1.2, 1.2, 1.4, 1.6, 1.6, 1.4, 1.2, 1.0, 0.8),
    ),
    "flat": ((1.0,) * 24, (1.0,) * 24),
}
# fmt: on

# Mean monthly air temperature in Poland (°C), for add-ons when there is no weather data.
MONTHLY_TEMP: Final = (-1.0, 0.0, 3.5, 9.0, 14.0, 17.0, 19.0, 18.5, 14.0, 9.0, 4.0, 0.5)
HEAT_PUMP_KWH_PER_HDD: Final = 1.6  # electricity per heating degree day (~120 m², COP ~3)
HDD_BASE: Final = 15.0
EV_KWH: Final = 10.0
EV_HOURS: Final = (1, 2, 3, 4)
REMOTE_KW: Final = 0.35
REMOTE_HOURS: Final = range(8, 17)
BOILER: Final = {6: 1.0, 20: 1.0}
AC_HOURS: Final = range(11, 21)
AC_START_C: Final = 24.0


def seasonal(day: date) -> float:
    """Scale the base load over the year: ~1.12 in mid-January, ~0.88 in mid-July."""
    return 1 + 0.12 * math.cos(2 * math.pi * (day.timetuple().tm_yday - 15) / 365)


def typical_temperature(moment: datetime, tz: tzinfo) -> float:
    """Monthly mean with a daily swing of ±4 °C (coldest at 5:00, warmest at 17:00)."""
    local = moment.astimezone(tz)
    return MONTHLY_TEMP[local.month - 1] - 4 * math.cos(2 * math.pi * (local.hour - 5) / 24)


def day_loads(  # noqa: PLR0913 - explicit inputs of a pure function
    day: date,
    tz: tzinfo,
    *,
    annual_kwh: float,
    profile: str,
    addons: frozenset[str],
    temperatures: Mapping[datetime, float] | None = None,
) -> dict[datetime, float]:
    """Hour start (UTC) -> kWh for every hour of a local day (23, 24 or 25 of them)."""
    start, end = local_day_bounds(day, tz)
    hours: list[datetime] = []
    t = start
    while t < end:
        hours.append(t)
        t += HOUR
    free = is_free_day(day)
    workday_shape, free_shape = SHAPES.get(profile, SHAPES["flat"])
    shape = free_shape if free else workday_shape
    base_day = annual_kwh / 365 * seasonal(day)
    weights = [shape[h.astimezone(tz).hour] for h in hours]
    total = sum(weights)
    temps = {h: (temperatures or {}).get(h, typical_temperature(h, tz)) for h in hours}
    out = {h: base_day * w / total for h, w in zip(hours, weights, strict=True)}

    if "heat_pump" in addons:
        mean = sum(temps.values()) / len(temps)
        hdd = max(0.0, HDD_BASE - mean)
        need = [max(0.0, 18.0 - temps[h]) for h in hours]
        if hdd > 0 and sum(need) > 0:
            for h, n in zip(hours, need, strict=True):
                out[h] += HEAT_PUMP_KWH_PER_HDD * hdd * n / sum(need)
    # A DST day can repeat a charging hour: the car still takes EV_KWH, spread over them.
    ev_hours = [h for h in hours if h.astimezone(tz).hour in EV_HOURS]
    for h in hours:
        local = h.astimezone(tz).hour
        if "ev_night" in addons and h in ev_hours:
            out[h] += EV_KWH / len(ev_hours)
        if "remote_work" in addons and not free and local in REMOTE_HOURS:
            out[h] += REMOTE_KW
        if "boiler" in addons:
            out[h] += BOILER.get(local, 0.0)
        if "air_conditioning" in addons and local in AC_HOURS:
            out[h] += min(1.2, max(0.0, (temps[h] - AC_START_C) / 4 * 0.6))
    return {h: round(v, 3) for h, v in out.items()}


def loads(  # noqa: PLR0913 - explicit inputs of a pure function
    days: Sequence[date],
    tz: tzinfo,
    *,
    annual_kwh: float,
    profile: str,
    addons: frozenset[str],
    temperatures: Mapping[datetime, float] | None = None,
) -> dict[datetime, float]:
    """``day_loads`` for several days."""
    out: dict[datetime, float] = {}
    for day in days:
        out.update(
            day_loads(
                day,
                tz,
                annual_kwh=annual_kwh,
                profile=profile,
                addons=addons,
                temperatures=temperatures,
            )
        )
    return out
