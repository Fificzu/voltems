"""Reading the physical ToU program and control settings from the mapped entities (pure).

Fail-closed: a partial or unparseable read is never reported as a value.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import math
from typing import Final

from ..planner.model import Limits, SlotCharge, ToUProgram, ToUSlot, parse_hmm
from .codec import CodecError, Value, decode, domain_of, encode, time_state, values_fit
from .fields import FieldDef, FieldGroup, catalog
from .mapping import UNAVAILABLE_STATES, EntitySnapshot, FieldMapping, InverterMapping

Lookup = Callable[[str], EntitySnapshot | None]

_CHARGE_DEF: Final = catalog(1)["prog1_charge"]
_TIME_DEF: Final = catalog(1)["prog1_time"]
_SELL_DEF: Final = catalog(1)["prog1_sell"]


@dataclass(frozen=True, slots=True)
class SlotEntities:
    """Entities of one ToU slot (``sell``: read only, newer firmware, D-158)."""

    time: str
    capacity: str
    power: str
    charge: str
    sell: str | None = None


@dataclass(frozen=True, slots=True)
class ToUEntities:
    """All ToU entities plus how canonical charge values map to source values."""

    slots: tuple[SlotEntities, ...]
    # canonical (SlotCharge value) -> source option, e.g. "grid" -> "Allow Grid"
    # ("on"/"off" when the charge is a switch)
    charge_options: Mapping[str, str]

    @classmethod
    def from_mapping(cls, mapping: InverterMapping) -> ToUEntities | None:
        """Entities for every slot, or ``None`` when any slot field is unmapped or unusable.

        Every slot must use the same domains and value map (one source integration).
        """
        slots: list[SlotEntities] = []
        values: Mapping[str, str] | None = None
        for n in range(1, mapping.capabilities.tou_slots + 1):
            fields = [mapping.fields.get(f"prog{n}_{part}") for part in _PARTS]
            if any(f is None for f in fields):
                return None
            time, capacity, power, charge = (f.entity_id for f in fields if f is not None)
            sell = mapping.fields.get(f"prog{n}_sell")
            slots.append(
                SlotEntities(time, capacity, power, charge, sell.entity_id if sell else None)
            )
            charge_field = fields[3]
            assert charge_field is not None
            if values is not None and charge_field.values != values:
                return None
            values = charge_field.values
        if not slots or values is None:
            return None
        first = slots[0]
        if any(
            domain_of(s.time) != domain_of(first.time)
            or domain_of(s.charge) != domain_of(first.charge)
            for s in slots
        ):
            return None
        if domain_of(first.time) not in _TIME_DEF.domains or not values_fit(
            _CHARGE_DEF, domain_of(first.charge), values
        ):
            return None
        return cls(tuple(slots), dict(values))

    @property
    def time_domain(self) -> str:
        """``select`` (Sunsynk add-on: offered options) or ``time`` (free value)."""
        return domain_of(self.slots[0].time)

    @property
    def charge_domain(self) -> str:
        """``select`` or ``switch``."""
        return domain_of(self.slots[0].charge)

    def charge_option(self, charge: SlotCharge) -> str | bool:
        """Source value for a canonical charge value; raises ``CodecError`` when none."""
        source = encode(_CHARGE_DEF, self.slots[0].charge, self.charge_options, charge.value)
        assert not isinstance(source, float)
        return source

    def charge_of(self, state: str) -> SlotCharge | None:
        """Canonical charge of a source state (``None``: unknown)."""
        key = decode(_CHARGE_DEF, self.slots[0].charge, self.charge_options, state)
        try:
            return SlotCharge(key) if isinstance(key, str) else None
        except ValueError:
            return None

    def time_value(self, minute: int) -> str:
        """Source value of a start time on a free ``time`` entity."""
        return time_state(minute)

    @property
    def entity_ids(self) -> tuple[str, ...]:
        """Every writable entity of the program, slot by slot."""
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
    slots: list[ToUSlot] = []
    for slot in entities.slots:
        time_snap = _usable(lookup(slot.time))
        charge_snap = _usable(lookup(slot.charge))
        start = parse_hmm(time_snap.state) if time_snap else None
        soc = read_int(lookup(slot.capacity))
        power = read_int(lookup(slot.power))
        charge = entities.charge_of(charge_snap.state) if charge_snap else None
        if start is None or soc is None or power is None or charge is None:
            return None
        slots.append(ToUSlot(start, soc, power, charge))
    return ToUProgram(tuple(slots))


def sell_active(lookup: Lookup, entities: ToUEntities) -> bool | None:
    """Whether any slot has Sell on (D-158): ``None`` when a mapped one is unreadable.

    Without mapped Sell fields (older firmware, or not exposed) this is ``False``.
    """
    active = False
    for slot in entities.slots:
        if slot.sell is None:
            continue
        snap = _usable(lookup(slot.sell))
        value = decode(_SELL_DEF, slot.sell, None, snap.state) if snap else None
        if not isinstance(value, bool):
            return None
        active = active or value
    return active


# ── canonical observation of every ToU / control field ─────────────────────

__all__ = ["CodecError", "Value"]

_OBSERVED_GROUPS: Final = frozenset({FieldGroup.TOU, FieldGroup.CONTROL})


def canonical_value(
    definition: FieldDef, field_mapping: FieldMapping, snapshot: EntitySnapshot | None
) -> Value | None:
    """Language-neutral value of a field (``None`` = not known right now, ``codec.decode``).

    Times become ``H:MM``, choices their canonical key (``grid``, ``zero_export_load``),
    numbers floats and bools booleans. Anything unparseable is ``None``: never guessed.
    """
    usable = _usable(snapshot)
    if usable is None:
        return None
    return decode(definition, field_mapping.entity_id, field_mapping.values, usable.state)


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


def writable_entities(mapping: InverterMapping) -> dict[str, str]:
    """Entity id -> field name for every field VoltEMS may write (D-107, D-158).

    Observed fields minus the read-only ones (the per-slot Sell bit is never written).
    """
    definitions = catalog(mapping.capabilities.tou_slots)
    return {
        entity_id: name
        for entity_id, name in observed_entities(mapping).items()
        if definitions[name].writable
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
