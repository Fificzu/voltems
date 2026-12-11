"""Assembling the planner horizon from prices and forecasts (pure, 04)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
import statistics

from .auto import PlanHourInput
from .dp import AFTER_WINDOW, BEFORE_WINDOW, IN_WINDOW


@dataclass(frozen=True, slots=True)
class HourData:
    """What the services know about one hour (UTC start); None = unknown."""

    buy: float | None = None
    sell: float | None = None
    pv_p10: float | None = None
    pv_p50: float | None = None
    load: float | None = None
    zone: str | None = None
    buy_distribution: float | None = None  # cash part of BUY (D-131)
    deposit_value: float = 1.0  # what a zloty of deposit is worth on this hour's day (D-131)


def sell_estimates(
    history: Iterable[tuple[datetime, float | None]], tz: tzinfo
) -> dict[int, float]:
    """Median SELL per local hour from past days (04: missing tomorrow prices are estimated)."""
    per_hour: dict[int, list[float]] = {}
    for start, price in history:
        if price is not None:
            per_hour.setdefault(start.astimezone(tz).hour, []).append(price)
    return {hour: statistics.median(values) for hour, values in per_hour.items()}


def horizon_end(now: datetime, tz: tzinfo) -> datetime:
    """End of tomorrow (local), as UTC: the planning horizon (04)."""
    local = now.astimezone(tz)
    day_after = (local + timedelta(days=2)).date()
    return datetime.combine(day_after, datetime.min.time(), tzinfo=tz).astimezone(UTC)


def build_horizon(
    now: datetime,
    end: datetime,
    hours: Mapping[datetime, HourData],
    estimates: Mapping[int, float],
    tz: tzinfo,
) -> list[PlanHourInput]:
    """Hourly inputs from the current hour up to ``end``; unknown SELL takes the estimate.

    The current hour carries the share still ahead (D-126): at 00:33 the plan has 27 minutes
    of it, not a full hour of charging, selling, PV and consumption.
    """
    start = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
    first = max(0.0, min(1.0, 1 - (now - start) / timedelta(hours=1)))
    rows: list[PlanHourInput] = []
    t = start
    while t < end:
        data = hours.get(t, HourData())
        sell, estimated = data.sell, False
        if sell is None:
            estimate = estimates.get(t.astimezone(tz).hour)
            sell, estimated = estimate, estimate is not None
        rows.append(
            PlanHourInput(
                start=t,
                buy=data.buy,
                sell=sell,
                sell_estimated=estimated,
                pv_p10=data.pv_p10,
                pv_p50=data.pv_p50,
                load=data.load,
                zone=data.zone,
                fraction=first if t == start else 1.0,
                buy_distribution=data.buy_distribution,
                deposit_value=data.deposit_value,
            )
        )
        t += timedelta(hours=1)
    return rows


def sale_phase(sold: Sequence[bool], now_index: int) -> int:
    """Phase of today's sale window (D-088) from the hours that sold from the battery.

    ``sold`` lists today's local hours from midnight, ``now_index`` is the running hour. A sale
    in the running or the previous hour may continue; an earlier one used today's window.
    """
    last = max((i for i, s in enumerate(sold[: now_index + 1]) if s), default=None)
    if last is None:
        return BEFORE_WINDOW
    return IN_WINDOW if last >= now_index - 1 else AFTER_WINDOW


# ── reserve on cheap days (D-086) ──────────────────────────────────────


def cheap_days(zones_by_day: Mapping[date, Sequence[str | None]], zone_count: int) -> set[date]:
    """Local days spent wholly in one zone of a multi-zone tariff (G12w weekends, holidays).

    A single-zone tariff (G11) has no cheap days: every day would qualify and a reserve would
    make no sense. Days with an unknown zone in any hour do not qualify (fail-closed).
    """
    if zone_count < 2:
        return set()
    return {
        day
        for day, zones in zones_by_day.items()
        if zones and None not in zones and len(set(zones)) == 1
    }


def storm_floors(floors: Sequence[int] | None, hours: int, soc: int) -> list[int]:
    """Raise the floor of every horizon hour to the storm reserve (D-146)."""
    base = list(floors) if floors is not None else [0] * hours
    return [max(floor, soc) for floor in base]


def reserve_floors(
    horizon: Sequence[PlanHourInput],
    tz: tzinfo,
    days: set[date],
    soc: int,
    ready_hour: int,
) -> list[int]:
    """SOC floor per horizon hour: ``soc`` on cheap days from ``ready_hour`` (local), else 0."""
    floors: list[int] = []
    for hour in horizon:
        local = hour.start.astimezone(tz)
        floors.append(soc if local.date() in days and local.hour >= ready_hour else 0)
    return floors
