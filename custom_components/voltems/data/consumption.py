"""Consumption forecast from recorder statistics (05-data-sources.md, model v2, D-115).

Shape (v1): per local hour, separately for workdays and free days (weekends and holidays), a
trimmed median of the last 28 days, blended with the mean of the last 3 days (weight 0.3).
Without history for an hour the flat mean of all known hours is used; without any history the
forecast is unknown (shown as "learning", never as 0).

Level (v2): the shape is multiplied by how the last 5 days compared with what the shape
forecast for them (measured / forecast, clamped to 0.8-1.4). v1 alone lagged a lasting change:
on a cold week (heat pump) it was 17 % low on average; with the level 1 % (backtest 6-15.11).

Also: hourly energy changes of any counter from the recorder (actual PV and consumption).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
import math
import statistics
from typing import TYPE_CHECKING, Final

from .calendar import is_free_day
from .statistics_rows import hourly_changes

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

HISTORY_DAYS: Final = 28
RECENT_DAYS: Final = 3
RECENT_WEIGHT: Final = 0.3
TRIM: Final = 0.1
MIN_TRIM_SAMPLES: Final = 5
LEVEL_DAYS: Final = 5
LEVEL_MIN: Final = 0.8
LEVEL_MAX: Final = 1.4
LEVEL_MIN_DAYS: Final = 2  # fewer days compared: no correction (1.0)
LEVEL_MIN_HOURS: Final = 20  # hours of a day needed for it to count
HOUR: Final = timedelta(hours=1)


def trimmed_median(values: Sequence[float]) -> float:
    """Median after dropping the top and bottom 10 % (when there are enough samples)."""
    ordered = sorted(values)
    cut = int(len(ordered) * TRIM) if len(ordered) >= MIN_TRIM_SAMPLES else 0
    kept = ordered[cut : len(ordered) - cut] if cut else ordered
    return statistics.median(kept)


@dataclass(frozen=True, slots=True)
class ConsumptionProfile:
    """Expected kWh per (free day?, local hour), learned from history."""

    by_kind_hour: Mapping[tuple[bool, int], float]
    recent_by_hour: Mapping[int, float]
    flat: float | None
    days: int  # days with any data in the window
    level: float = 1.0  # recent measured / forecast (D-115)

    def shape(self, local: datetime) -> float | None:
        """Return the v1 kWh of the hour starting at ``local`` (without the level)."""
        base = self.by_kind_hour.get((is_free_day(local.date()), local.hour))
        recent = self.recent_by_hour.get(local.hour)
        if base is not None and recent is not None:
            return (1 - RECENT_WEIGHT) * base + RECENT_WEIGHT * recent
        if base is not None:
            return base
        if recent is not None:
            return recent
        return self.flat

    def expected(self, local: datetime) -> float | None:
        """Return the expected kWh in the hour starting at ``local``."""
        value = self.shape(local)
        return value * self.level if value is not None else None


def build_profile(
    history: Mapping[datetime, float],
    tz: tzinfo,
    today: date,
    *,
    level: bool = True,
    history_days: int = HISTORY_DAYS,
) -> ConsumptionProfile:
    """Learn the profile from hourly kWh (hour start UTC -> kWh) of days before ``today``.

    ``history`` should reach ``HISTORY_DAYS + LEVEL_DAYS`` back for the level (D-115).
    ``history_days`` shortens the window for the shape of the temperature model (D-133).
    """
    first = today - timedelta(days=history_days)
    recent_from = today - timedelta(days=RECENT_DAYS)
    groups: dict[tuple[bool, int], list[float]] = defaultdict(list)
    recent: dict[int, list[float]] = defaultdict(list)
    days: set[date] = set()
    for start, kwh in history.items():
        if not math.isfinite(kwh) or kwh < 0:
            continue  # counter glitch: never learned
        local = start.astimezone(tz)
        day = local.date()
        if not first <= day < today:
            continue
        days.add(day)
        groups[(is_free_day(day), local.hour)].append(kwh)
        if day >= recent_from:
            recent[local.hour].append(kwh)
    values = [v for vs in groups.values() for v in vs]
    return ConsumptionProfile(
        by_kind_hour={key: trimmed_median(vs) for key, vs in groups.items()},
        recent_by_hour={hour: statistics.fmean(vs) for hour, vs in recent.items()},
        flat=statistics.fmean(values) if values else None,
        days=len(days),
        level=level_factor(history, tz, today) if level else 1.0,
    )


def level_factor(history: Mapping[datetime, float], tz: tzinfo, today: date) -> float:
    """Measured / forecast over the last ``LEVEL_DAYS`` days, clamped; 1.0 without enough data.

    Each past day is compared with the forecast it would have had (profile built before it),
    so the factor measures the model's recent error, not a change of the profile itself.
    """
    by_day: dict[date, dict[int, float]] = defaultdict(dict)
    first = today - timedelta(days=LEVEL_DAYS)
    for start, kwh in history.items():
        if not math.isfinite(kwh) or kwh < 0:
            continue
        local = start.astimezone(tz)
        if first <= local.date() < today:
            by_day[local.date()][local.hour] = kwh
    measured = forecast_sum = 0.0
    compared = 0
    for day, hours in by_day.items():
        if len(hours) < LEVEL_MIN_HOURS:
            continue
        before = build_profile(history, tz, day, level=False)
        expected = [
            before.shape(datetime(day.year, day.month, day.day, hour, tzinfo=tz)) for hour in hours
        ]
        if any(e is None for e in expected):
            continue
        measured += sum(hours.values())
        forecast_sum += sum(e for e in expected if e is not None)
        compared += 1
    if compared < LEVEL_MIN_DAYS or forecast_sum <= 0:
        return 1.0
    return min(LEVEL_MAX, max(LEVEL_MIN, measured / forecast_sum))


def forecast(
    profile: ConsumptionProfile, hours: Sequence[datetime], tz: tzinfo
) -> list[tuple[datetime, float | None]]:
    """Return the expected kWh for each hour start (UTC)."""
    return [(h, profile.expected(h.astimezone(tz))) for h in hours]


async def async_hourly_changes(
    hass: HomeAssistant, statistic_id: str, start: datetime, end: datetime
) -> dict[datetime, float]:
    """Hourly kWh change of a counter from long-term statistics; {} without recorder.

    Only completed hours exist (statistics are compiled after the hour ends). Daily-reset
    counters (``total_increasing``) are handled by the recorder (D-025).
    """
    if "recorder" not in hass.config.components:
        return {}
    # Imported lazily: recorder is an after_dependency, not a hard requirement.
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415
    from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
        statistics_during_period,
    )

    def _query() -> dict[datetime, float]:
        rows = statistics_during_period(
            hass, start, end, {statistic_id}, "hour", {"energy": "kWh"}, {"change"}
        )
        return hourly_changes(rows.get(statistic_id, []))

    changes: dict[datetime, float] = await get_instance(hass).async_add_executor_job(_query)
    return changes
