"""Shared view of the schedule settings (profiles, installation, limits, physical program).

Used by the schedule websocket commands and by the AUTO planner, so both compile with exactly
the same inputs.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .adapter.tou import read_limits
from .const import OPT_INSTALLATION, OPT_PROFILES
from .executor.tou_writer import plan_field_writes
from .executor.write_order import WriteOrderError
from .ha_adapter import state_lookup
from .planner.compiler import CompileResult
from .planner.model import DaySchedule, Installation, Limits, ToUProgram
from .planner.sell_floor import FloorHour
from .planner.settings import (
    InstallationSettings,
    Profiles,
    default_profiles,
    unreadable_profile_values,
)
from .schedule_view import ScheduleInputs, build_view, safe_estimate

if TYPE_CHECKING:
    from .coordinator import VoltemsRuntimeData


class ScheduleContext:
    """Home Assistant's side of ``schedule_view``: reads the runtime once into its inputs.

    The computations live in ``schedule_view.ScheduleInputs`` (pure, shared with the simulator,
    D-148); the methods here delegate to it, so the schedule commands, AUTO and control keep one
    entry point.
    """

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, runtime: VoltemsRuntimeData
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.runtime = runtime
        mapping = runtime.coordinator.mapping
        self.limits: Limits = read_limits(mapping, state_lookup(hass))
        self.physical: ToUProgram | None = runtime.tou.program
        self.installation_settings = InstallationSettings.from_dict(
            entry.options.get(OPT_INSTALLATION)
        )
        stored = entry.options.get(OPT_PROFILES)
        self.profiles_saved = stored is not None
        self.profiles: Profiles = (
            Profiles.from_dict(stored)
            if stored is not None
            else default_profiles(runtime.tou.values, runtime.battery.reserve_soc, self.limits)
        )
        state = runtime.coordinator.data.read.state
        tariff = runtime.prices.tariff
        self.inputs = ScheduleInputs(
            now=dt_util.utcnow(),
            tz=dt_util.get_default_time_zone(),
            profiles=self.profiles,
            profiles_saved=self.profiles_saved,
            installation_settings=self.installation_settings,
            limits=self.limits,
            capabilities=mapping.capabilities,
            physical=self.physical,
            battery=runtime.battery,
            price_day=runtime.prices.day,
            forecast_day=lambda day: runtime.forecast.day(day)[0],
            soc=state.battery_soc if state is not None else None,
            battery_voltage=state.battery_voltage_v if state is not None else None,
            zone_count=len(tariff.tariff.zones) if tariff is not None else 0,
            tou_values=runtime.tou.values,
            profiles_unreadable=(
                () if self.profiles_saved else unreadable_profile_values(runtime.tou.values)
            ),
        )

    def initial_draft(self) -> DaySchedule:
        """Draft rebuilt from the inverter, else 24 h of Normal operation."""
        return self.inputs.initial_draft()

    def prices_today(self) -> list[tuple[float | None, float | None]]:
        """Return the final (BUY, SELL) price per local hour of today (None = unknown)."""
        return self.inputs.prices_today()

    def prices_next(
        self, now: datetime | None = None
    ) -> list[tuple[float | None, float | None, bool]]:
        """(BUY, SELL, tomorrow) of each hour's next occurrence (D-114), as of ``now``."""
        inputs = self.inputs if now is None else replace(self.inputs, now=dt_util.as_utc(now))
        return inputs.prices_next()

    def sell_floors(self, hours: Sequence[FloorHour], *, cyclic: bool) -> list[float | None]:
        """Least published SELL price per hour a Manual Sell hour must reach (D-130..D-132)."""
        return self.inputs.sell_floors(hours, cyclic=cyclic)

    def floor_hours(self, schedule: DaySchedule, *, next_occurrence: bool) -> list[FloorHour]:
        """Each local hour of ``schedule`` with its prices, deposit value and forecast."""
        return self.inputs.floor_hours(schedule, next_occurrence=next_occurrence)

    def sell_prices_today(self) -> list[float | None]:
        """Return the final SELL price per local hour of today (None = unknown)."""
        return self.inputs.sell_prices_today()

    def compile(self, draft: DaySchedule) -> tuple[CompileResult, Installation | None]:
        """Compile ``draft``; missing installation settings become validation issues."""
        return self.inputs.compile(draft)

    def count_writes(self, physical: ToUProgram, program: ToUProgram) -> int | None:
        """Field writes that would turn ``physical`` into ``program``; None when unknown."""
        entities = self.runtime.tou.entities
        if entities is None:
            return None
        try:
            return len(plan_field_writes(physical, program, entities))
        except WriteOrderError:
            return None

    def view(self, draft: DaySchedule) -> dict[str, Any]:
        """Build the complete schedule screen payload for ``draft``."""
        tou = self.runtime.tou
        return build_view(
            self.inputs,
            draft,
            applied=self.runtime.schedule.applied,
            sync_status=tou.report.status.value,
            tou_revision=tou.revision,
            count_writes=self.count_writes,
        )

    def estimate(self, draft: DaySchedule) -> dict[str, Any] | None:
        """Estimate of ``draft`` against Normal operation; None when it cannot be made."""
        return safe_estimate(self.inputs, draft)
