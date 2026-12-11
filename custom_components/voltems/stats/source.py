"""Recorder statistics of the energy counters (E7, D-079); {} without the recorder."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, tzinfo
from typing import TYPE_CHECKING, Literal

from ..data.statistics_rows import counter_changes, first_day

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

type Changes = dict[datetime, list[float | None]]


async def async_counter_changes(
    hass: HomeAssistant,
    ids: Sequence[str | None],
    start: datetime,
    end: datetime,
    period: Literal["hour", "5minute"] = "hour",
) -> Changes:
    """KWh per hour (UTC start) for each counter in ``ids`` order; None = no statistics.

    ``5minute`` rows are summed into hours (today's hours not compiled yet). A negative change
    is a counter reset and never counts as negative energy.
    """
    wanted = {i for i in ids if i is not None}
    if not wanted or "recorder" not in hass.config.components:
        return {}
    # Imported lazily: recorder is an after_dependency, not a hard requirement.
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415
    from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
        statistics_during_period,
    )

    def _query() -> Changes:
        rows = statistics_during_period(
            hass, start, end, wanted, period, {"energy": "kWh"}, {"change"}
        )
        return counter_changes(rows, ids)

    changes: Changes = await get_instance(hass).async_add_executor_job(_query)
    return changes


async def async_first_day(
    hass: HomeAssistant, statistic_id: str, since: date, tz: tzinfo
) -> date | None:
    """First local day (not before ``since``) with daily statistics of the counter."""
    if "recorder" not in hass.config.components:
        return None
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415
    from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
        statistics_during_period,
    )

    start = datetime.combine(since, time.min, tzinfo=tz).astimezone(UTC)

    def _query() -> date | None:
        rows = statistics_during_period(
            hass, start, None, {statistic_id}, "day", {"energy": "kWh"}, {"change"}
        )
        return first_day(rows.get(statistic_id, []), tz)

    first: date | None = await get_instance(hass).async_add_executor_job(_query)
    return first
