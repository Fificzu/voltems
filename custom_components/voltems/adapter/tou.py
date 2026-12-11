"""Reading the physical ToU program and control settings from the mapped entities (pure).

Fail-closed: a partial or unparseable read is never reported as a value.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import math
from typing import Final

from ..planner.model import Limits, SlotCharge, ToUProgram, ToUSlot, format_hmm, parse_hmm
from .fields import FieldDef, FieldGroup, catalog
from .mapping import UNAVAILABLE_STATES, EntitySnapshot, FieldMapping, InverterMapping

Lookup = Callable[[str], EntitySnapshot | None]


@dataclass(frozen=True, slots=True)
class SlotEntities:
    """Entities of one ToU slot."""

    time: str
    capacity: str
    power: str
    charge: str


@dataclass(frozen=True, slots=True)
class ToUEntities:
    """All ToU entities plus how canonical charge values map to source options."""

    slots: tuple[SlotEntities, ...]
    # canonical (SlotCharge value) -> source option, e.g. "grid" -> "Allow Grid"
    charge_options: Mapping[str, str]

    @classmethod
    def from_mapping(cls, mapping: InverterMapping) -> ToUEntities | None:
        """Entities for every slot, or ``None`` when any slot field is unmapped."""
        slots: list[SlotEntities] = []
        values: Mapping[str, str] | None = None
        for n in range(1, mapping.capabilities.tou_slots + 1):
            fields = [mapping.fields.get(f"prog{n}_{part}") for part in _PARTS]
            if any(f is None for f in fields):
                return None
            time, capacity, power, charge = (f.entity_id for f in fields if f is not None)
            slots.append(SlotEntities(time, capacity, power, charge))
            charge_field = fields[3]
            if charge_field is None or charge_field.values is None:
                return None
            values = charge_field.values
        if values is None:
            return None
        return cls(tuple(slots), dict(values))

    def charge_option(self, charge: SlotCharge) -> str:
        """Source option for a canonical charge value."""
        return self.charge_options[charge.value]

    @property
    def entity_ids(self) -> tuple[str, ...]:
        """Every entity of the program, slot by slot."""
        return tuple(e for s in self.slots for e in (s.time, s.capacity, s.power, s.charge))


_PARTS = ("time", "capacity", "power", "charge")


def _usable(snapshot: EntitySnapshot | None) -> EntitySnapshot | None:
    if snapshot is None or snapshot.state in UNAVAILABLE_STATES:
        return None
    return snapshot


def read_int(snapshot: EntitySnapshot | None) -> int | None:
    """Integral numeric state, or ``None`` (fractional values are not guessed)."""
    usable = _usable(snapshot)
    if usable is None:
        return None
    try:
        value = float(usable.state)
    except ValueError:
        return None
    if not math.isfinite(value) or abs(value - round(value)) > 1e-6:
        return None
    return round(value)


def read_program(lookup: Lookup, entities: ToUEntities) -> ToUProgram | None:
    """Read the complete program; ``None`` if any field is missing/unknown/unparseable.

    A partial read never counts as a program (03: partial readback is never "in sync").
    """
    by_option = {
        option: SlotCharge(canonical) for canonical, option in entities.charge_options.items()
    }
    slots: list[ToUSlot] = []
    for slot in entities.slots:
        time_snap = _usable(lookup(slot.time))
        charge_snap = _usable(lookup(slot.charge))
        start = parse_hmm(time_snap.state) if time_snap else None
        soc = read_int(lookup(slot.capacity))
        power = read_int(lookup(slot.power))
        charge = by_option.get(charge_snap.state) if charge_snap else None
        if start is None or soc is None or power is None or charge is None:
            return None
        slots.append(ToUSlot(start, soc, power, charge))
    return ToUProgram(tuple(slots))


# ── canonical observation of every ToU / control field ─────────────────────

Value = str | float | bool

_OBSERVED_GROUPS: Final = frozenset({FieldGroup.TOU, FieldGroup.CONTROL})


def canonical_value(
    definition: FieldDef, field_mapping: FieldMapping, snapshot: EntitySnapshot | None
) -> Value | None:
    """Language-neutral value of a field (``None`` = not known right now).

    Times become ``H:MM``, mapped selects their canonical key (``grid``, ``zero_export_load``),
    numbers floats and switches booleans. Anything unparseable is ``None``: never guessed.
    """
    usable = _usable(snapshot)
    if usable is None:
        return None
    state = usable.state
    if definition.is_time:
        minute = parse_hmm(state)
        return format_hmm(minute) if minute is not None else None
    if definition.has_values:
        values = field_mapping.values or {}
        return next((canonical for canonical, option in values.items() if option == state), None)
    if definition.domain == "switch":
        return {"on": True, "off": False}.get(state)
    if definition.domain == "number":
        try:
            number = float(state)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return state


def observe(mapping: InverterMapping, lookup: Lookup) -> dict[str, Value | None]:
    """Canonical values of all mapped ToU and control fields."""
    definitions = catalog(mapping.capabilities.tou_slots)
    result: dict[str, Value | None] = {}
    for name, definition in definitions.items():
        field_mapping = mapping.fields.get(name)
        if definition.group in _OBSERVED_GROUPS and field_mapping is not None:
            result[name] = canonical_value(
                definition, field_mapping, lookup(field_mapping.entity_id)
            )
    return result


def observed_entities(mapping: InverterMapping) -> dict[str, str]:
    """Entity id -> field name for every observed field."""
    definitions = catalog(mapping.capabilities.tou_slots)
    return {
        fm.entity_id: name
        for name, fm in mapping.fields.items()
        if name in definitions and definitions[name].group in _OBSERVED_GROUPS
    }


def _attr_max(lookup: Lookup, mapping: InverterMapping, name: str) -> float | None:
    field_mapping = mapping.fields.get(name)
    snapshot = lookup(field_mapping.entity_id) if field_mapping else None
    if snapshot is None:
        return None
    try:
        value = float(snapshot.attributes["max"])
    except KeyError, TypeError, ValueError:
        return None
    return value if math.isfinite(value) else None


def read_limits(mapping: InverterMapping, lookup: Lookup) -> Limits:
    """Value ranges from the entities' own attributes (``None`` = unknown)."""
    export_max = _attr_max(lookup, mapping, "export_limit_power")
    return Limits(
        soc_min=mapping.capabilities.soc_min,
        soc_max=100,
        charge_current_max_a=_attr_max(lookup, mapping, "battery_max_charge_current"),
        discharge_current_max_a=_attr_max(lookup, mapping, "battery_max_discharge_current"),
        grid_charge_current_max_a=_attr_max(lookup, mapping, "grid_charge_battery_current"),
        export_limit_max_w=round(export_max) if export_max is not None else None,
    )
