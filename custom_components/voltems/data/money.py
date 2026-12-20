"""Today's money (D-045): hourly-balanced import/export x the BUY/SELL price of that hour.

Import and export are netted within each hour (D-041): a positive balance is bought at BUY, a
negative one sold at SELL. kWh per hour come from the 5-minute statistics of the mapped total
counters (lag up to ~5 min, small errors at hour boundaries), hence "approximately" in the UI.
The exact settlement is E7.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from .prices import PriceHour
from .statistics_rows import import_export

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

HOUR = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class TodayMoney:
    """PLN since local midnight; ``complete`` is False when some hour had no price."""

    bought_pln: float
    sold_pln: float
    bought_kwh: float
    sold_kwh: float
    complete: bool

    @property
    def balance_pln(self) -> float:
        """Sold minus bought (positive = earned)."""
        return self.sold_pln - self.bought_pln

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly representation (rounded to the grosz / Wh)."""
        return {
            "bought_pln": round(self.bought_pln, 2),
            "sold_pln": round(self.sold_pln, 2),
            "balance_pln": round(self.balance_pln, 2),
            "bought_kwh": round(self.bought_kwh, 3),
            "sold_kwh": round(self.sold_kwh, 3),
            "complete": self.complete,
        }


type Flows = Mapping[datetime, tuple[float | None, float | None]]


def reconcile(
    flows: Flows, totals: tuple[float | None, float | None]
) -> dict[datetime, tuple[float | None, float | None]]:
    """Trim statistics to the inverter's daily counters (D-035).

    Recorder statistics take the last value published *before* midnight as the start, so the first
    buckets after midnight carry extra energy (~1 kWh when charging from the grid at night). The
    excess over the daily counter is removed from the earliest hours, where it originates. A
    shortfall (statistics lag up to ~5 min at the end) is left as is.
    """
    result: dict[datetime, list[float | None]] = {
        hour: [imp, exp] for hour, (imp, exp) in sorted(flows.items())
    }
    for index, total in enumerate(totals):
        if total is None:
            continue
        excess = sum(v[index] or 0.0 for v in result.values()) - total
        for values in result.values():
            value = values[index]
            if excess <= 0:
                break
            if value is None:
                continue
            cut = min(value, excess)
            values[index] = value - cut
            excess -= cut
    return {hour: (v[0], v[1]) for hour, v in result.items()}


def settle(flows: Flows, prices: Mapping[datetime, PriceHour]) -> TodayMoney:
    """Money of hourly (import, export) kWh at the hour's prices (pure).

    An hour with one side unknown is left out and makes the result incomplete.
    """
    bought = sold = bought_kwh = sold_kwh = 0.0
    complete = True
    for hour, (imported, exported) in flows.items():
        if imported is None or exported is None:
            complete = False
            continue
        balance = imported - exported
        price = prices.get(hour)
        if balance > 0:
            buy = price.buy_final_pln_kwh if price else None
            if buy is None:
                complete = False
                continue
            bought += balance * buy
            bought_kwh += balance
        elif balance < 0:
            sell = price.sell_final_pln_kwh if price else None
            if sell is None:
                complete = False
                continue
            sold += -balance * sell
            sold_kwh += -balance
    return TodayMoney(bought, sold, bought_kwh, sold_kwh, complete)


async def async_hourly_flows(
    hass: HomeAssistant, import_id: str, export_id: str, since: datetime
) -> dict[datetime, tuple[float | None, float | None]]:
    """(import, export) kWh per hour since ``since`` from 5-minute statistics; {} w/o recorder."""
    if "recorder" not in hass.config.components:
        return {}
    # Imported lazily: recorder is an after_dependency, not a hard requirement.
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415
    from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
        statistics_during_period,
    )

    def _query() -> dict[datetime, tuple[float | None, float | None]]:
        rows = statistics_during_period(
            hass, since, None, {import_id, export_id}, "5minute", {"energy": "kWh"}, {"change"}
        )
        return import_export(rows, import_id, export_id)

    flows: dict[datetime, tuple[float | None, float | None]] = await get_instance(
        hass
    ).async_add_executor_job(_query)
    return flows
