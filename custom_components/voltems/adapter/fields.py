"""Canonical VoltEMS mapping fields, independent of any preset.

A preset only says *which source entity* feeds a field and how to interpret it (polarity, select
values). What a field is, which group it belongs to, the HA domain it must come from and which
units are acceptable is defined here, once.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class FieldGroup(StrEnum):
    """Feature a field belongs to. A broken required field disables only its feature."""

    READ = "read"  # required for monitoring (and everything built on it)
    READ_OPTIONAL = "read_optional"
    TOU = "tou"  # time-of-use program (x slots)
    CONTROL = "control"  # global inverter settings


class UnitKind(StrEnum):
    """Physical quantity of a field, used for unit validation and normalisation."""

    POWER = "power"
    ENERGY = "energy"
    PERCENT = "percent"
    TEMPERATURE = "temperature"
    VOLTAGE = "voltage"
    CURRENT = "current"
    NONE = "none"


# Accepted units per kind -> factor to the canonical unit (W, kWh, %, °C, V, A).
UNIT_FACTORS: Final[dict[UnitKind, dict[str, float]]] = {
    UnitKind.POWER: {"W": 1.0, "kW": 1000.0},
    UnitKind.ENERGY: {"Wh": 0.001, "kWh": 1.0, "MWh": 1000.0},
    UnitKind.PERCENT: {"%": 1.0},
    UnitKind.TEMPERATURE: {"°C": 1.0},
    UnitKind.VOLTAGE: {"V": 1.0},
    UnitKind.CURRENT: {"A": 1.0},
}


class Polarity(StrEnum):
    """How the source sign is meant. Canonical (D-026): import > 0, discharge > 0."""

    POSITIVE_IS_IMPORT = "positive_is_import"
    POSITIVE_IS_EXPORT = "positive_is_export"
    POSITIVE_IS_DISCHARGE = "positive_is_discharge"
    POSITIVE_IS_CHARGE = "positive_is_charge"


CANONICAL_POLARITY: Final = frozenset({Polarity.POSITIVE_IS_IMPORT, Polarity.POSITIVE_IS_DISCHARGE})


@dataclass(frozen=True, slots=True)
class FieldDef:
    """Definition of one mapping field."""

    name: str
    group: FieldGroup
    domain: str
    unit: UnitKind = UnitKind.NONE
    # Fields whose sign matters must declare a polarity in the mapping.
    polarities: frozenset[Polarity] = frozenset()
    # Select fields translated through a value map (canonical value -> source option).
    has_values: bool = False
    # Select whose options are ToU times ("H:MM").
    is_time: bool = False
    slot: int | None = None


_GRID = frozenset({Polarity.POSITIVE_IS_IMPORT, Polarity.POSITIVE_IS_EXPORT})
_BATTERY = frozenset({Polarity.POSITIVE_IS_DISCHARGE, Polarity.POSITIVE_IS_CHARGE})

_READ: Final = (
    FieldDef("battery_soc", FieldGroup.READ, "sensor", UnitKind.PERCENT),
    FieldDef("battery_power", FieldGroup.READ, "sensor", UnitKind.POWER, _BATTERY),
    FieldDef("pv_power", FieldGroup.READ, "sensor", UnitKind.POWER),
    FieldDef("grid_power", FieldGroup.READ, "sensor", UnitKind.POWER, _GRID),
    FieldDef("load_power", FieldGroup.READ, "sensor", UnitKind.POWER),
    FieldDef("pv_energy", FieldGroup.READ, "sensor", UnitKind.ENERGY),
    FieldDef("load_energy", FieldGroup.READ, "sensor", UnitKind.ENERGY),
    FieldDef("grid_import_energy", FieldGroup.READ, "sensor", UnitKind.ENERGY),
    FieldDef("grid_export_energy", FieldGroup.READ, "sensor", UnitKind.ENERGY),
    FieldDef("battery_charge_energy", FieldGroup.READ, "sensor", UnitKind.ENERGY),
    FieldDef("battery_discharge_energy", FieldGroup.READ, "sensor", UnitKind.ENERGY),
)

_OPT = FieldGroup.READ_OPTIONAL
_READ_OPTIONAL: Final = (
    FieldDef("battery_temperature", _OPT, "sensor", UnitKind.TEMPERATURE),
    FieldDef("battery_voltage", _OPT, "sensor", UnitKind.VOLTAGE),
    FieldDef("battery_current", _OPT, "sensor", UnitKind.CURRENT),
    FieldDef("inverter_temperature_dc", _OPT, "sensor", UnitKind.TEMPERATURE),
    FieldDef("inverter_temperature_ac", _OPT, "sensor", UnitKind.TEMPERATURE),
    *(FieldDef(f"pv{n}_power", _OPT, "sensor", UnitKind.POWER) for n in range(1, 5)),
    *(FieldDef(f"grid_l{n}_power", _OPT, "sensor", UnitKind.POWER, _GRID) for n in range(1, 4)),
    *(FieldDef(f"grid_l{n}_voltage", _OPT, "sensor", UnitKind.VOLTAGE) for n in range(1, 4)),
    *(FieldDef(f"load_l{n}_power", _OPT, "sensor", UnitKind.POWER) for n in range(1, 4)),
    FieldDef("fault", _OPT, "sensor"),
    FieldDef("addon_state", _OPT, "sensor"),
    # Grid connection (on = grid present): off freezes every write (D-144).
    FieldDef("grid_connected", _OPT, "binary_sensor"),
    # Daily counters of the inverter: exact per inverter day, preferred for "today" (D-035).
    FieldDef("day_pv_energy", _OPT, "sensor", UnitKind.ENERGY),
    FieldDef("day_load_energy", _OPT, "sensor", UnitKind.ENERGY),
    FieldDef("day_grid_import_energy", _OPT, "sensor", UnitKind.ENERGY),
    FieldDef("day_grid_export_energy", _OPT, "sensor", UnitKind.ENERGY),
    FieldDef("day_battery_charge_energy", _OPT, "sensor", UnitKind.ENERGY),
    FieldDef("day_battery_discharge_energy", _OPT, "sensor", UnitKind.ENERGY),
)

_CONTROL: Final = (
    FieldDef("work_mode", FieldGroup.CONTROL, "select", has_values=True),
    FieldDef("solar_export", FieldGroup.CONTROL, "switch"),
    FieldDef("export_limit_power", FieldGroup.CONTROL, "number", UnitKind.POWER),
    FieldDef("grid_charge_enabled", FieldGroup.CONTROL, "switch"),
    FieldDef("grid_charge_battery_current", FieldGroup.CONTROL, "number", UnitKind.CURRENT),
    FieldDef("battery_max_charge_current", FieldGroup.CONTROL, "number", UnitKind.CURRENT),
    FieldDef("battery_max_discharge_current", FieldGroup.CONTROL, "number", UnitKind.CURRENT),
    FieldDef("priority_load", FieldGroup.CONTROL, "switch"),
)

# Slot templates; `{n}` is the 1-based slot number.
TOU_SLOT_TEMPLATES: Final = (
    FieldDef("prog{n}_time", FieldGroup.TOU, "select", is_time=True),
    FieldDef("prog{n}_capacity", FieldGroup.TOU, "number", UnitKind.PERCENT),
    FieldDef("prog{n}_power", FieldGroup.TOU, "number", UnitKind.POWER),
    FieldDef("prog{n}_charge", FieldGroup.TOU, "select", has_values=True),
)
USE_TIMER: Final = FieldDef("use_timer", FieldGroup.TOU, "switch")

# Canonical value sets of select fields (the preset maps each to a source option).
SELECT_VALUES: Final[dict[str, frozenset[str]]] = {
    "work_mode": frozenset({"selling_first", "zero_export_load", "zero_export_ct"}),
    "prog_charge": frozenset({"none", "grid", "gen", "grid_gen"}),
}


def values_key(field_name: str) -> str:
    """Key into SELECT_VALUES (slot fields share one value set)."""
    return "prog_charge" if field_name.endswith("_charge") else field_name


def catalog(tou_slots: int) -> dict[str, FieldDef]:
    """All fields for a provider with ``tou_slots`` ToU slots, in display order."""
    slots = tuple(
        FieldDef(
            name=t.name.format(n=n),
            group=t.group,
            domain=t.domain,
            unit=t.unit,
            polarities=t.polarities,
            has_values=t.has_values,
            is_time=t.is_time,
            slot=n,
        )
        for n in range(1, tou_slots + 1)
        for t in TOU_SLOT_TEMPLATES
    )
    fields = (*_READ, *_READ_OPTIONAL, *slots, USE_TIMER, *_CONTROL)
    return {f.name: f for f in fields}
