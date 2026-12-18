"""Mode profiles and installation settings (D-060), stored in ``entry.options``.

A profile is a template ``HourSetting``: choosing a mode for an hour copies its profile; later
edits of the hour win and profile changes never rewrite existing hours.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

from .model import (
    HOURS_PER_DAY,
    DaySchedule,
    HourSetting,
    Installation,
    Limits,
    Mode,
    PvExport,
    SlotCharge,
    ToUProgram,
    WorkMode,
    hour_from_dict,
    hour_to_dict,
)

# Defaults (6.11.2026): PV surplus export from 0.20 PLN/kWh, battery selling from
# 1.10 PLN/kWh, stop selling at 50 % SOC.
DEFAULT_PV_EXPORT_MIN_PRICE: Final = 0.20
DEFAULT_SELL_MIN_PRICE: Final = 1.10
DEFAULT_SELL_STOP_SOC: Final = 50
DEFAULT_CHARGE_TARGET_SOC: Final = 100

ControlValues = Mapping[str, str | float | bool | None]


@dataclass(frozen=True, slots=True)
class Profiles:
    """One template per mode."""

    normal: HourSetting
    charge: HourSetting
    sell: HourSetting

    def for_mode(self, mode: Mode) -> HourSetting:
        """Return the template of ``mode``."""
        return {Mode.NORMAL: self.normal, Mode.CHARGE: self.charge, Mode.SELL: self.sell}[mode]

    def to_dict(self) -> dict[str, Any]:
        """Serialise for ``entry.options``."""
        return {mode.value: hour_to_dict(self.for_mode(mode)) for mode in Mode}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Profiles:
        """Deserialise; each profile must have the mode it is stored under."""
        hours = {mode: hour_from_dict(data[mode.value]) for mode in Mode}
        for mode, hour in hours.items():
            if hour.mode is not mode:
                msg = f"profile {mode.value} has mode {hour.mode.value}"
                raise ValueError(msg)
        return cls(hours[Mode.NORMAL], hours[Mode.CHARGE], hours[Mode.SELL])


@dataclass(frozen=True, slots=True)
class InstallationSettings:
    """What the user told us about the installation; ``None`` = not set."""

    normal_variant: WorkMode | None = None
    # None = take the (uniform) slot power the inverter has now.
    slot_power_w: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialise for ``entry.options``."""
        return {
            "normal_variant": self.normal_variant.value if self.normal_variant else None,
            "slot_power_w": self.slot_power_w,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> InstallationSettings:
        """Deserialise; a missing section means nothing is set yet."""
        if not data:
            return cls()
        variant = data.get("normal_variant")
        power = data.get("slot_power_w")
        settings = cls(
            WorkMode(variant) if variant is not None else None,
            int(power) if power is not None else None,
        )
        if (
            settings.normal_variant is not None
            and settings.normal_variant is WorkMode.SELLING_FIRST
        ):
            msg = "selling_first is not a normal-operation variant"
            raise ValueError(msg)
        return settings

    def resolve(self, physical: ToUProgram | None) -> tuple[Installation | None, list[str]]:
        """Installation for the compiler, or the codes of what is missing."""
        missing: list[str] = []
        if self.normal_variant is None:
            missing.append("normal_variant_missing")
        power = self.slot_power_w
        if power is None:
            powers = {slot.power_w for slot in physical.slots} if physical else set()
            power = next(iter(powers)) if len(powers) == 1 else None
            if power is None:
                missing.append("slot_power_unknown")
        if missing or self.normal_variant is None or power is None:
            return None, missing
        return Installation(self.normal_variant, power), []


# Code (i18n slug) of a schedule or plan stopped by ``unreadable_profile_values``.
PROFILES_UNREADABLE: Final = "profiles_unreadable"
# The inverter values the default profiles copy (the currents and the export limit).
PROFILE_VALUES: Final = (
    "battery_max_charge_current",
    "battery_max_discharge_current",
    "grid_charge_battery_current",
    "export_limit_power",
)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _number(values: ControlValues, name: str, fallback: float | None) -> float:
    value = values.get(name)
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return float(fallback) if fallback is not None else 0.0


def unreadable_profile_values(controls: ControlValues) -> tuple[str, ...]:
    """Inverter values the default profiles need but cannot read now."""
    return tuple(name for name in PROFILE_VALUES if not _is_number(controls.get(name)))


def default_profiles(controls: ControlValues, reserve_soc: int, limits: Limits) -> Profiles:
    """Profiles from the inverter's current settings (fallback: entity maxima, else 0).

    The fallback only fills the screen: while any of ``PROFILE_VALUES`` is unreadable and no
    profiles are saved, nothing compiles or plans from these profiles (fail-closed).
    """
    charge_a = _number(controls, "battery_max_charge_current", limits.charge_current_max_a)
    discharge_a = _number(controls, "battery_max_discharge_current", limits.discharge_current_max_a)
    grid_a = _number(controls, "grid_charge_battery_current", limits.grid_charge_current_max_a)
    export_w = round(_number(controls, "export_limit_power", limits.export_limit_max_w))
    reserve = max(reserve_soc, limits.soc_min)
    normal = HourSetting(
        mode=Mode.NORMAL,
        tou_soc=reserve,
        charge_current_a=charge_a,
        discharge_current_a=discharge_a,
        export_limit_w=export_w,
        min_sell_price=DEFAULT_PV_EXPORT_MIN_PRICE,
        pv_export=PvExport.BY_PRICE,
        grid_charge_current_a=grid_a,
    )
    charge = replace(normal, mode=Mode.CHARGE, tou_soc=DEFAULT_CHARGE_TARGET_SOC, grid_charge=True)
    sell = replace(
        normal,
        mode=Mode.SELL,
        min_sell_price=DEFAULT_SELL_MIN_PRICE,
        sell_stop_soc=max(DEFAULT_SELL_STOP_SOC, reserve),
    )
    return Profiles(normal, charge, sell)


def schedule_from_program(program: ToUProgram, profiles: Profiles) -> DaySchedule:
    """Rebuild an hourly draft from the physical program (selling cannot be recovered).

    A slot charging from the grid becomes Charge to the slot's SOC, anything else Normal with
    the slot's SOC as floor. The slot active at the start of each hour decides.
    """
    hours: list[HourSetting] = []
    for hour in range(HOURS_PER_DAY):
        slot = program.slots[program.slot_at(hour * 60)]
        if slot.charge in (SlotCharge.GRID, SlotCharge.GRID_GEN):
            hours.append(replace(profiles.charge, tou_soc=slot.soc, grid_charge=True))
        else:
            hours.append(replace(profiles.normal, tou_soc=slot.soc))
    return DaySchedule(tuple(hours))


def flat_schedule(profiles: Profiles) -> DaySchedule:
    """24 hours of Normal operation."""
    return DaySchedule((profiles.normal,) * HOURS_PER_DAY)
