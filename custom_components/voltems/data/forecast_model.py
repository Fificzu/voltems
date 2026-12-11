"""Forecast rows and day totals (pure; also run in the simulator, D-148)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from .consumption_rhythm import Rhythm
from .solcast import Estimate

REALIZATION_MIN_KWH: Final = 0.5  # forecast until now before "realization" means anything
HOUR: Final = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class DayRhythm:
    """Rhythm used for a day's forecast (D-134)."""

    source: str  # "manual" (the user's label) or "recognized" (from today's use)
    morning: float  # weight of the morning rhythm, 0..1

    @property
    def rhythm(self) -> Rhythm:
        """The more likely rhythm."""
        return Rhythm.MORNING if self.morning >= 0.5 else Rhythm.EVENING

    def to_dict(self) -> dict[str, Any]:
        """Serialize for the panel."""
        return {"source": self.source, "rhythm": self.rhythm.value, "morning": self.morning}


@dataclass(frozen=True, slots=True)
class ForecastHour:
    """One hour; kWh values, None where unknown."""

    start: datetime  # UTC
    pv: Estimate | None
    pv_actual: float | None
    load: float | None
    load_actual: float | None

    def to_dict(self) -> dict[str, Any]:
        """Row for the websocket API."""
        return {
            "start": self.start.isoformat(),
            "pv_p50": self.pv.p50 if self.pv else None,
            "pv_p10": self.pv.p10 if self.pv else None,
            "pv_p90": self.pv.p90 if self.pv else None,
            "pv_actual": self.pv_actual,
            "load": self.load,
            "load_actual": self.load_actual,
        }


@dataclass(frozen=True, slots=True)
class ForecastSummary:
    """Day totals (kWh) and today's progress."""

    pv_p50: float | None
    pv_p10: float | None
    pv_p90: float | None
    pv_complete: bool
    load: float | None
    produced: float | None  # today only
    remaining: float | None  # today only, p50 from now on
    realization: float | None  # today only: produced / forecast until now (0..)
    expected_so_far: float | None = None  # today only: p50 from midnight until now

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly representation."""
        return {
            "pv_p50": self.pv_p50,
            "pv_p10": self.pv_p10,
            "pv_p90": self.pv_p90,
            "pv_complete": self.pv_complete,
            "load": self.load,
            "produced": self.produced,
            "remaining": self.remaining,
            "realization": self.realization,
            "expected_so_far": self.expected_so_far,
        }


def summarize(
    rows: list[ForecastHour], now: datetime | None, produced_live: float | None
) -> ForecastSummary:
    """Totals of a day; ``now`` set only for today (progress values)."""
    known = [r.pv for r in rows if r.pv is not None]
    complete = len(known) == len(rows) and bool(rows)
    pv_p50 = sum(e.p50 for e in known) if known else None
    loads = [r.load for r in rows if r.load is not None]
    load = sum(loads) if len(loads) == len(rows) and rows else None
    produced = remaining = realization = expected = None
    if now is not None:
        actuals = [r.pv_actual for r in rows if r.start + HOUR <= now and r.pv_actual is not None]
        produced = produced_live if produced_live is not None else sum(actuals) if actuals else None
        expected_so_far = 0.0
        remaining_sum = 0.0
        future_known = True
        for r in rows:
            if r.pv is None:
                if r.start >= now:  # a fully future hour is unknown; the current one may be half
                    future_known = False
                continue
            elapsed = min(max((now - r.start) / HOUR, 0.0), 1.0)
            expected_so_far += r.pv.p50 * elapsed
            remaining_sum += r.pv.p50 * (1 - elapsed)
        remaining = remaining_sum if future_known else None
        expected = expected_so_far if complete else None
        # Early in the day the counter step (0.1 kWh) dominates: no ratio before a real amount.
        if produced is not None and complete and expected_so_far >= REALIZATION_MIN_KWH:
            realization = produced / expected_so_far
    return ForecastSummary(
        pv_p50=pv_p50,
        pv_p10=sum(e.p10 for e in known) if known else None,
        pv_p90=sum(e.p90 for e in known) if known else None,
        pv_complete=complete,
        load=load,
        produced=produced,
        remaining=remaining,
        realization=realization,
        expected_so_far=expected,
    )


def accuracy(
    forecast_hours: Mapping[datetime, Estimate | None],
    actual: Mapping[datetime, float],
    days: list[tuple[datetime, datetime]],
) -> float | None:
    """Sum of actual / sum of p50 over full days that have both for every hour."""
    total_actual = total_forecast = 0.0
    used = 0
    for start, end in days:
        hours = []
        h = start
        while h < end:
            hours.append(h)
            h += HOUR
        if all(forecast_hours.get(h) is not None and h in actual for h in hours):
            total_forecast += sum(e.p50 for h in hours if (e := forecast_hours[h]) is not None)
            total_actual += sum(actual[h] for h in hours)
            used += 1
    if not used or total_forecast < 0.5:
        return None
    return total_actual / total_forecast
