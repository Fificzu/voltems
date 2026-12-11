"""Read the inverter state from mapped entities into a normalised ``InverterState``.

Fail-closed: if any required field is missing, unavailable, non-numeric, out of range, or the
data is stale, there is no state, only a list of issues. Values are never guessed.

Normalisation: units to W / kWh / % / °C / V / A, signs to the canonical convention (D-026):
``grid_power_w > 0`` is import, ``battery_power_w > 0`` is discharge.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
import math
from typing import Final

from .fields import CANONICAL_POLARITY, UNIT_FACTORS, FieldDef, UnitKind, catalog
from .mapping import EntitySnapshot, FieldMapping, FieldStatus, InverterMapping, validate_field

DEFAULT_STALE_AFTER: Final = timedelta(seconds=120)

# Sources publish only on change (D-029): freshness comes from the most recent report among
# these fast-moving fields, never from the age of a single (possibly constant) entity.
HEARTBEAT_FIELDS: Final = ("battery_power", "grid_power", "load_power", "pv_power")

ENERGY_FIELDS: Final = (
    "pv_energy",
    "load_energy",
    "grid_import_energy",
    "grid_export_energy",
    "battery_charge_energy",
    "battery_discharge_energy",
)

# All required READ fields consumed by `read_state` (a test keeps this in sync with the catalog).
READ_FIELDS: Final = ("battery_soc", *HEARTBEAT_FIELDS, *ENERGY_FIELDS)


class IssueCode(StrEnum):
    """Why a state could not be read. Also used as i18n key suffix."""

    FIELD_STATUS = "field_status"  # see `status`
    NOT_NUMERIC = "not_numeric"
    OUT_OF_RANGE = "out_of_range"
    STALE = "stale"


@dataclass(frozen=True, slots=True)
class ReadIssue:
    """One reason why reading failed."""

    code: IssueCode
    field: str | None = None
    status: FieldStatus | None = None


@dataclass(frozen=True, slots=True)
class EnergyCounters:
    """Energy counters in kWh. They may reset (e.g. daily counters at midnight)."""

    pv_kwh: float
    load_kwh: float
    grid_import_kwh: float
    grid_export_kwh: float
    battery_charge_kwh: float
    battery_discharge_kwh: float


@dataclass(frozen=True, slots=True)
class InverterState:
    """Normalised snapshot of the inverter."""

    read_at: datetime
    heartbeat_at: datetime
    battery_soc: float
    battery_power_w: float
    pv_power_w: float
    grid_power_w: float
    load_power_w: float
    energy: EnergyCounters
    battery_temperature_c: float | None = None
    battery_voltage_v: float | None = None
    battery_current_a: float | None = None
    inverter_temperature_dc_c: float | None = None
    inverter_temperature_ac_c: float | None = None
    pv_strings_w: tuple[float | None, ...] = ()
    grid_phases_w: tuple[float | None, ...] = ()
    grid_phase_voltages_v: tuple[float | None, ...] = ()
    load_phases_w: tuple[float | None, ...] = ()
    fault: str | None = None
    addon_state: str | None = None


class GridState(StrEnum):
    """Grid connection as the inverter reports it (D-144)."""

    ABSENT = "absent"  # not mapped: the check is off
    ON = "on"
    OFF = "off"  # off-grid (blackout): no writes at all
    UNKNOWN = "unknown"  # mapped but unavailable or unexpected: fail-closed, no writes


def grid_state(
    mapping: InverterMapping, lookup: Callable[[str], EntitySnapshot | None]
) -> GridState:
    """Read the grid connection from the mapped ``grid_connected`` field."""
    field_mapping = mapping.fields.get("grid_connected")
    if field_mapping is None:
        return GridState.ABSENT
    snapshot = lookup(field_mapping.entity_id)
    if snapshot is None or not field_mapping.entity_id.startswith("binary_sensor."):
        return GridState.UNKNOWN
    if snapshot.state == "on":
        return GridState.ON
    if snapshot.state == "off":
        return GridState.OFF
    return GridState.UNKNOWN


@dataclass(frozen=True, slots=True)
class ReadResult:
    """Either a state or the issues that prevented it."""

    state: InverterState | None
    issues: tuple[ReadIssue, ...] = ()

    @property
    def ok(self) -> bool:
        """True when a valid state was read."""
        return self.state is not None


def _numeric(definition: FieldDef, mapping: FieldMapping, snapshot: EntitySnapshot) -> float:
    value = float(snapshot.state)
    if not math.isfinite(value):
        raise ValueError(snapshot.state)
    if definition.unit is not UnitKind.NONE:
        value *= UNIT_FACTORS[definition.unit][str(snapshot.attributes["unit_of_measurement"])]
    if mapping.polarity is not None and mapping.polarity not in CANONICAL_POLARITY:
        value = -value
    return value


class _Collector:
    """Reads fields one by one and records issues instead of raising."""

    def __init__(
        self, mapping: InverterMapping, lookup: Callable[[str], EntitySnapshot | None]
    ) -> None:
        self._mapping = mapping
        self._lookup = lookup
        self._defs = catalog(mapping.capabilities.tou_slots)
        self.issues: list[ReadIssue] = []

    def snapshot(self, name: str) -> EntitySnapshot | None:
        field_mapping = self._mapping.fields.get(name)
        return self._lookup(field_mapping.entity_id) if field_mapping else None

    def _get(
        self, name: str, *, required: bool
    ) -> tuple[FieldDef, FieldMapping, EntitySnapshot] | None:
        definition = self._defs[name]
        field_mapping = self._mapping.fields.get(name)
        snapshot = self.snapshot(name)
        status = validate_field(definition, field_mapping, snapshot, self._mapping.capabilities)
        if status is not FieldStatus.OK or field_mapping is None or snapshot is None:
            if required:
                self.issues.append(ReadIssue(IssueCode.FIELD_STATUS, name, status))
            return None
        return definition, field_mapping, snapshot

    def number(self, name: str, *, required: bool = True) -> float:
        """Read a numeric field; NaN when unusable (then no state is ever returned)."""
        got = self._get(name, required=required)
        if got is None:
            return math.nan
        try:
            return _numeric(*got)
        except ValueError, KeyError:
            if required:
                self.issues.append(ReadIssue(IssueCode.NOT_NUMERIC, name))
            return math.nan

    def optional(self, name: str) -> float | None:
        if name not in self._defs:
            return None
        value = self.number(name, required=False)
        return None if math.isnan(value) else value

    def text(self, name: str) -> str | None:
        got = self._get(name, required=False)
        return got[2].state if got else None


def read_state(
    mapping: InverterMapping,
    lookup: Callable[[str], EntitySnapshot | None],
    now: datetime,
    stale_after: timedelta = DEFAULT_STALE_AFTER,
) -> ReadResult:
    """Build an ``InverterState`` from the mapped entities, or report why it is not possible."""
    c = _Collector(mapping, lookup)

    soc = c.number("battery_soc")
    if not math.isnan(soc) and not 0 <= soc <= 100:
        c.issues.append(ReadIssue(IssueCode.OUT_OF_RANGE, "battery_soc"))
    powers = {name: c.number(name) for name in HEARTBEAT_FIELDS}
    energy = EnergyCounters(
        pv_kwh=c.number("pv_energy"),
        load_kwh=c.number("load_energy"),
        grid_import_kwh=c.number("grid_import_energy"),
        grid_export_kwh=c.number("grid_export_energy"),
        battery_charge_kwh=c.number("battery_charge_energy"),
        battery_discharge_kwh=c.number("battery_discharge_energy"),
    )

    reports = [
        s.last_reported
        for name in HEARTBEAT_FIELDS
        if (s := c.snapshot(name)) is not None and s.last_reported is not None
    ]
    heartbeat = max(reports, default=None)
    if heartbeat is None or now - heartbeat > stale_after:
        c.issues.append(ReadIssue(IssueCode.STALE))

    if c.issues or heartbeat is None:
        return ReadResult(None, tuple(c.issues))

    state = InverterState(
        read_at=now,
        heartbeat_at=heartbeat,
        battery_soc=soc,
        battery_power_w=powers["battery_power"],
        pv_power_w=powers["pv_power"],
        grid_power_w=powers["grid_power"],
        load_power_w=powers["load_power"],
        energy=energy,
        battery_temperature_c=c.optional("battery_temperature"),
        battery_voltage_v=c.optional("battery_voltage"),
        battery_current_a=c.optional("battery_current"),
        inverter_temperature_dc_c=c.optional("inverter_temperature_dc"),
        inverter_temperature_ac_c=c.optional("inverter_temperature_ac"),
        pv_strings_w=tuple(c.optional(f"pv{n}_power") for n in range(1, 5)),
        grid_phases_w=tuple(c.optional(f"grid_l{n}_power") for n in range(1, 4)),
        grid_phase_voltages_v=tuple(c.optional(f"grid_l{n}_voltage") for n in range(1, 4)),
        load_phases_w=tuple(c.optional(f"load_l{n}_power") for n in range(1, 4)),
        fault=c.text("fault") or None,
        addon_state=c.text("addon_state"),
    )
    return ReadResult(state)
