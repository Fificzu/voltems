"""Plan vs reality (D-092): the AUTO plan in force each hour, kept a week, against Statistics.

Every AUTO run records, once per hour, the adopted plan's entry for the running hour and the
battery SOC read then (close to the hour start). The comparison takes the settled (or open)
hours of Statistics: grid kWh and money at the frozen prices. In shadow mode the inverter is
run by someone else, so the comparison shows what AUTO would have done differently.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .plan_compare import PLANNED_FIELDS

STORAGE_KEY: Final = "voltems.plan_history"
STORAGE_VERSION: Final = 1
KEEP: Final = timedelta(days=8)
SAVE_DELAY: Final = 30


class PlanHistory:
    """Planned hour (and the SOC read at its start) per UTC hour start, for a week."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.hours: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        """Restore the recorded hours; a malformed file starts empty."""
        raw = await self._store.async_load()
        hours = raw.get("hours") if isinstance(raw, dict) else None
        self.hours = dict(hours) if isinstance(hours, dict) else {}

    def _as_dict(self) -> dict[str, Any]:
        return {"hours": self.hours}

    @callback
    def record(
        self, start: datetime, planned: Mapping[str, Any], soc: float | None, now: datetime
    ) -> bool:
        """Keep the first plan seen for the hour; False when the hour is already recorded."""
        key = start.isoformat()
        if key in self.hours:
            return False
        self.hours[key] = {**{f: planned.get(f) for f in PLANNED_FIELDS}, "soc_actual": soc}
        cutoff = now - KEEP
        self.hours = {k: v for k, v in self.hours.items() if datetime.fromisoformat(k) >= cutoff}
        self._store.async_delay_save(self._as_dict, SAVE_DELAY)
        return True

    async def async_flush(self) -> None:
        """Write pending hours now (before an entry reload or unload)."""
        await self._store.async_save(self._as_dict())
