"""Consumption forecast v3: the day's shape from 14 days, its total from the temperature (D-133).

Backtest on 28 reference days (27.10-23.11, measured outdoor temperature): hourly error 0.594 ->
0.563 kWh, day total 13.8 -> 13.3 %, and the day's shape much closer (4-7 h -24 -> -9 %,
7-15 h +28 -> +14 %): the house moved its heating to the cheap hours and a 28-day median lags.

- Shape: the v1 profile (no level) over the last ``SHAPE_DAYS`` days.
- Total: least squares over the last ``FIT_DAYS`` days, day kWh = a + b x heating degrees
  (``HDD_BASE`` minus the day's mean outdoor temperature, not below 0) + c x free day.
- Only with at least ``MIN_TEMPERATURE_DAYS`` fitted days; the total is kept within
  ``TOTAL_MIN``-``TOTAL_MAX`` of the shape's own total (no wild extrapolation).

Pure, no HA imports.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
import math
from typing import Final

from .calendar import is_free_day
from .consumption import ConsumptionProfile, build_profile

HDD_BASE: Final = 15.0  # degC
SHAPE_DAYS: Final = 14
FIT_DAYS: Final = 28
MIN_TEMPERATURE_DAYS: Final = 14
MIN_DAY_HOURS: Final = 20  # hours of a day needed (consumption and temperature)
TOTAL_MIN: Final = 0.5
TOTAL_MAX: Final = 2.0


def heating_degrees(mean_temperature: float) -> float:
    """Heating degrees of a day with this mean outdoor temperature."""
    return max(0.0, HDD_BASE - mean_temperature)


def daily_means(hourly: Mapping[datetime, float], tz: tzinfo) -> dict[date, float]:
    """Mean of each local day that has at least ``MIN_DAY_HOURS`` hours."""
    by_day: dict[date, list[float]] = defaultdict(list)
    for start, value in hourly.items():
        if math.isfinite(value):
            by_day[start.astimezone(tz).date()].append(value)
    return {d: sum(v) / len(v) for d, v in by_day.items() if len(v) >= MIN_DAY_HOURS}


def daily_totals(hourly: Mapping[datetime, float], tz: tzinfo) -> dict[date, float]:
    """KWh of each local day that has at least ``MIN_DAY_HOURS`` hours."""
    by_day: dict[date, list[float]] = defaultdict(list)
    for start, value in hourly.items():
        if math.isfinite(value) and value >= 0:
            by_day[start.astimezone(tz).date()].append(value)
    return {d: sum(v) for d, v in by_day.items() if len(v) >= MIN_DAY_HOURS}


def _solve3(m: list[list[float]], v: list[float]) -> tuple[float, float, float] | None:
    """Solve a 3x3 linear system (Cramer); None when singular."""

    def det(a: list[list[float]]) -> float:
        return (
            a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1])
            - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
            + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0])
        )

    d = det(m)
    if abs(d) < 1e-9:
        return None
    out = []
    for col in range(3):
        mc = [row[:] for row in m]
        for r in range(3):
            mc[r][col] = v[r]
        out.append(det(mc) / d)
    return out[0], out[1], out[2]


def fit_line(rows: list[tuple[float, float, float]]) -> tuple[float, float, float] | None:
    """Least squares y = a + b x h + c x f over (h, f, y) rows."""
    xs = [(1.0, h, f) for h, f, _ in rows]
    ys = [y for _, _, y in rows]
    m = [[sum(x[i] * x[j] for x in xs) for j in range(3)] for i in range(3)]
    v = [sum(x[i] * y for x, y in zip(xs, ys, strict=True)) for i in range(3)]
    coef = _solve3(m, v)
    if coef is None:
        # No free day (or only free days) in the window: fit without that term.
        n = len(rows)
        mh = sum(h for h, _, _ in rows) / n
        my = sum(ys) / n
        var = sum((h - mh) ** 2 for h, _, _ in rows)
        if var < 1e-9:
            return my, 0.0, 0.0
        b = sum((h - mh) * (y - my) for (h, _, _), y in zip(rows, ys, strict=True)) / var
        return my - b * mh, b, 0.0
    return coef


@dataclass(frozen=True, slots=True)
class TemperatureModel:
    """Shape and the day total from the temperature."""

    shape: ConsumptionProfile
    a: float
    b: float  # kWh per heating degree
    c: float  # kWh on a free day
    days: int  # days the line was fitted on

    def day_total(self, day: date, mean_temperature: float) -> float:
        """Return the expected kWh of ``day`` at this mean outdoor temperature."""
        free = 1.0 if is_free_day(day) else 0.0
        return self.a + self.b * heating_degrees(mean_temperature) + self.c * free

    def hours(
        self, hours: list[datetime], tz: tzinfo, mean_temperature: float
    ) -> list[tuple[datetime, float | None]]:
        """Return the expected kWh per hour of one local day (``hours`` all on it)."""
        shape = [self.shape.shape(h.astimezone(tz)) for h in hours]
        if not hours or any(s is None for s in shape):
            return [(h, s) for h, s in zip(hours, shape, strict=True)]
        known = [s for s in shape if s is not None]
        own = sum(known)
        if own <= 0:
            return [(h, s) for h, s in zip(hours, shape, strict=True)]
        day = hours[0].astimezone(tz).date()
        total = min(max(self.day_total(day, mean_temperature), TOTAL_MIN * own), TOTAL_MAX * own)
        scale = total / own
        return [(h, s * scale) for h, s in zip(hours, known, strict=True)]


def fit_temperature_model(
    load: Mapping[datetime, float],
    temperature: Mapping[datetime, float],
    tz: tzinfo,
    today: date,
) -> TemperatureModel | None:
    """Model from the days before ``today``; None with fewer than the needed days."""
    totals = daily_totals(load, tz)
    means = daily_means(temperature, tz)
    rows = [
        (heating_degrees(means[d]), 1.0 if is_free_day(d) else 0.0, totals[d])
        for k in range(1, FIT_DAYS + 1)
        if (d := today - timedelta(days=k)) in totals and d in means
    ]
    if len(rows) < MIN_TEMPERATURE_DAYS:
        return None
    coef = fit_line(rows)
    if coef is None:
        return None
    shape = build_profile(load, tz, today, level=False, history_days=SHAPE_DAYS)
    return TemperatureModel(shape, *coef, days=len(rows))


def temperature_days(temperature: Mapping[datetime, float], tz: tzinfo, today: date) -> int:
    """Days with a mean outdoor temperature in the fit window (learning progress)."""
    means = daily_means(temperature, tz)
    return sum(1 for k in range(1, FIT_DAYS + 1) if today - timedelta(days=k) in means)
