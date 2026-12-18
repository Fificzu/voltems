"""Canonical VoltEMS mapping fields, independent of any preset.

A preset only says *which source entity* feeds a field and how to interpret it (polarity, value
map). What a field is, which group it belongs to, the HA domains it may come from, what kind of
value it carries and which units are acceptable is defined here, once.

Source integrations expose the same setting differently (D-158): a ToU start time is a ``select``
of ``H:MM`` options in the Sunsynk add-on and a ``time`` entity in ha-solarman and ESPHome; the
slot's grid charge is a ``select`` or a ``switch``; the ToU master switch is a ``switch`` or a
``select`` with a day mask. ``codec.py`` turns each of them into one canonical value.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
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


class ValueKind(StrEnum):
    """What a field carries, independent of the source domain (``codec.py``)."""

    READING = "reading"  # sensor / binary_sensor, read only
    NUMBER = "number"
    BOOL = "bool"  # switch, or select with an on/off value map
    CHOICE = "choice"  # canonical keys of ``SELECT_VALUES``
    TIME = "time"  # ToU start time, canonical "H:MM"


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
    # Accepted HA domains of the source entity; the first one is the usual one.
    domains: tuple[str, ...]
    kind: ValueKind = ValueKind.READING
    unit: UnitKind = UnitKind.NONE
    # Fields whose sign matters must declare a polarity in the mapping.
    polarities: frozenset[Polarity] = frozenset()
    slot: int | None = None
    # A broken required field disables its feature; optional ones only show their status.
    required: bool = True
    # Observed only: VoltEMS never writes it (e.g. the per-slot Sell bit, D-158).
    writable: bool = True

    @property
    def domain(self) -> str:
        """The usual domain (entity picker default, preset default)."""
        return self.domains[0]

    @property
    def needed(self) -> bool:
        """Whether a broken status disables the field's feature."""
        return self.required and self.group is not FieldGroup.READ_OPTIONAL


_SENSOR: Final = ("sensor",)
_NUMBER: Final = ("number",)
_BOOL: Final = ("switch", "select")
_GRID = frozenset({Polarity.POSITIVE_IS_IMPORT, Polarity.POSITIVE_IS_EXPORT})
_BATTERY = frozenset({Polarity.POSITIVE_IS_DISCHARGE, Polarity.POSITIVE_IS_CHARGE})

_READ: Final = (
    FieldDef("battery_soc", FieldGroup.READ, _SENSOR, unit=UnitKind.PERCENT),
    FieldDef("battery_power", FieldGroup.READ, _SENSOR, unit=UnitKind.POWER, polarities=_BATTERY),
    FieldDef("pv_power", FieldGroup.READ, _SENSOR, unit=UnitKind.POWER),
    FieldDef("grid_power", FieldGroup.READ, _SENSOR, unit=UnitKind.POWER, polarities=_GRID),
    FieldDef("load_power", FieldGroup.READ, _SENSOR, unit=UnitKind.POWER),
    FieldDef("pv_energy", FieldGroup.READ, _SENSOR, unit=UnitKind.ENERGY),
    FieldDef("load_energy", FieldGroup.READ, _SENSOR, unit=UnitKind.ENERGY),
    FieldDef("grid_import_energy", FieldGroup.READ, _SENSOR, unit=UnitKind.ENERGY),
    FieldDef("grid_export_energy", FieldGroup.READ, _SENSOR, unit=UnitKind.ENERGY),
    FieldDef("battery_charge_energy", FieldGroup.READ, _SENSOR, unit=UnitKind.ENERGY),
    FieldDef("battery_discharge_energy", FieldGroup.READ, _SENSOR, unit=UnitKind.ENERGY),
)

_OPT = FieldGroup.READ_OPTIONAL
_READ_OPTIONAL: Final = (
    FieldDef("battery_temperature", _OPT, _SENSOR, unit=UnitKind.TEMPERATURE),
    FieldDef("battery_voltage", _OPT, _SENSOR, unit=UnitKind.VOLTAGE),
    FieldDef("battery_current", _OPT, _SENSOR, unit=UnitKind.CURRENT),
    FieldDef("inverter_temperature_dc", _OPT, _SENSOR, unit=UnitKind.TEMPERATURE),
    FieldDef("inverter_temperature_ac", _OPT, _SENSOR, unit=UnitKind.TEMPERATURE),
    *(FieldDef(f"pv{n}_power", _OPT, _SENSOR, unit=UnitKind.POWER) for n in range(1, 5)),
    *(
        FieldDef(f"grid_l{n}_power", _OPT, _SENSOR, unit=UnitKind.POWER, polarities=_GRID)
        for n in range(1, 4)
    ),
    *(FieldDef(f"grid_l{n}_voltage", _OPT, _SENSOR, unit=UnitKind.VOLTAGE) for n in range(1, 4)),
    *(FieldDef(f"load_l{n}_power", _OPT, _SENSOR, unit=UnitKind.POWER) for n in range(1, 4)),
    FieldDef("fault", _OPT, _SENSOR),
    FieldDef("addon_state", _OPT, _SENSOR),
    # Grid connection (on = grid present): off freezes every write (D-144).
    FieldDef("grid_connected", _OPT, ("binary_sensor",)),
    # Daily counters of the inverter: exact per inverter day, preferred for "today" (D-035).
    FieldDef("day_pv_energy", _OPT, _SENSOR, unit=UnitKind.ENERGY),
    FieldDef("day_load_energy", _OPT, _SENSOR, unit=UnitKind.ENERGY),
    FieldDef("day_grid_import_energy", _OPT, _SENSOR, unit=UnitKind.ENERGY),
    FieldDef("day_grid_export_energy", _OPT, _SENSOR, unit=UnitKind.ENERGY),
    FieldDef("day_battery_charge_energy", _OPT, _SENSOR, unit=UnitKind.ENERGY),
    FieldDef("day_battery_discharge_energy", _OPT, _SENSOR, unit=UnitKind.ENERGY),
)

_C = FieldGroup.CONTROL
_CONTROL: Final = (
    FieldDef("work_mode", _C, ("select",), ValueKind.CHOICE),
    FieldDef("solar_export", _C, _BOOL, ValueKind.BOOL),
    FieldDef("export_limit_power", _C, _NUMBER, ValueKind.NUMBER, UnitKind.POWER),
    FieldDef("grid_charge_enabled", _C, _BOOL, ValueKind.BOOL),
    FieldDef("grid_charge_battery_current", _C, _NUMBER, ValueKind.NUMBER, UnitKind.CURRENT),
    FieldDef("battery_max_charge_current", _C, _NUMBER, ValueKind.NUMBER, UnitKind.CURRENT),
    FieldDef("battery_max_discharge_current", _C, _NUMBER, ValueKind.NUMBER, UnitKind.CURRENT),
    # Shown only; the plan does not use it, so a missing one blocks nothing.
    FieldDef("priority_load", _C, _BOOL, ValueKind.BOOL, required=False),
)

# Slot templates; `{n}` is the 1-based slot number.
_T = FieldGroup.TOU
TOU_SLOT_TEMPLATES: Final = (
    FieldDef("prog{n}_time", _T, ("select", "time"), ValueKind.TIME),
    FieldDef("prog{n}_capacity", _T, _NUMBER, ValueKind.NUMBER, UnitKind.PERCENT),
    FieldDef("prog{n}_power", _T, _NUMBER, ValueKind.NUMBER, UnitKind.POWER),
    FieldDef("prog{n}_charge", _T, ("select", "switch"), ValueKind.CHOICE),
    # Newer Deye firmware: the slot sells the battery to the grid (D-158). Never written;
    # while any slot has it on, VoltEMS does not write the program (fail-closed).
    FieldDef("prog{n}_sell", _T, ("switch",), ValueKind.BOOL, required=False, writable=False),
)
USE_TIMER: Final = FieldDef("use_timer", _T, _BOOL, ValueKind.BOOL)

# Canonical value sets of choice fields (the preset maps each to a source option).
SELECT_VALUES: Final[dict[str, frozenset[str]]] = {
    "work_mode": frozenset({"selling_first", "zero_export_load", "zero_export_ct"}),
    "prog_charge": frozenset({"none", "grid", "gen", "grid_gen"}),
}
# Value map keys of a bool field read from a select (e.g. ToU "Week" / "Disabled").
BOOL_VALUES: Final = frozenset({"on", "off"})


def values_key(field_name: str) -> str:
    """Key into SELECT_VALUES (slot fields share one value set)."""
    return "prog_charge" if field_name.endswith("_charge") else field_name


def value_keys(definition: FieldDef) -> frozenset[str] | None:
    """Canonical keys a value map of ``definition`` translates (``None``: no value map)."""
    if definition.kind is ValueKind.CHOICE:
        return SELECT_VALUES[values_key(definition.name)]
    if definition.kind is ValueKind.BOOL:
        return BOOL_VALUES
    return None


def catalog(tou_slots: int) -> dict[str, FieldDef]:
    """All fields for a provider with ``tou_slots`` ToU slots, in display order."""
    slots = tuple(
        replace(t, name=t.name.format(n=n), slot=n)
        for n in range(1, tou_slots + 1)
        for t in TOU_SLOT_TEMPLATES
    )
    fields = (*_READ, *_READ_OPTIONAL, *slots, USE_TIMER, *_CONTROL)
    return {f.name: f for f in fields}
