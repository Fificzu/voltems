"""Entity mapping: model, automatic mapping from a preset, and per-field validation.

Pure functions over plain data (no HA imports), so the whole thing is testable without HA.
The HA glue converts registry entries / states into ``RegistryEntity`` / ``EntitySnapshot``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
import re
from typing import Any, Final

from ..planner.model import parse_hmm
from .capabilities import Capabilities
from .codec import UNAVAILABLE_STATES, domain_of, values_fit
from .fields import UNIT_FACTORS, FieldDef, FieldGroup, Polarity, UnitKind, ValueKind, catalog
from .preset import Preset

__all__ = ["UNAVAILABLE_STATES"]  # re-exported: older imports take it from here

_TIME_OPTION: Final = re.compile(r"^(?P<h>\d{1,2}):(?P<m>\d{2})$")


@dataclass(frozen=True, slots=True)
class RegistryEntity:
    """Entity registry entry, reduced to what mapping needs."""

    entity_id: str
    unique_id: str | None
    platform: str
    disabled: bool = False


@dataclass(frozen=True, slots=True)
class EntitySnapshot:
    """Current state of an entity, reduced to what validation needs."""

    state: str
    attributes: Mapping[str, Any] = field(default_factory=dict)
    # When the source last reported a value, even if unchanged (HA `last_reported`).
    last_reported: datetime | None = None


class FieldStatus(StrEnum):
    """Status of one mapping field (shown in the wizard and in Settings)."""

    OK = "ok"
    MISSING = "missing"
    UNAVAILABLE = "unavailable"
    WRONG_UNIT = "wrong_unit"
    UNKNOWN_OPTIONS = "unknown_options"
    WRONG_DOMAIN = "wrong_domain"
    MISSING_POLARITY = "missing_polarity"


@dataclass(frozen=True, slots=True)
class FieldMapping:
    """Source entity for one field plus how to interpret it."""

    entity_id: str
    polarity: Polarity | None = None
    values: Mapping[str, str] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialise for ``entry.options``."""
        data: dict[str, Any] = {"entity_id": self.entity_id}
        if self.polarity is not None:
            data["polarity"] = self.polarity.value
        if self.values is not None:
            data["values"] = dict(self.values)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FieldMapping:
        """Deserialise from ``entry.options``."""
        polarity = data.get("polarity")
        values = data.get("values")
        return cls(
            entity_id=str(data["entity_id"]),
            polarity=Polarity(polarity) if polarity is not None else None,
            values=dict(values) if values is not None else None,
        )


@dataclass(frozen=True, slots=True)
class InverterMapping:
    """The complete mapping stored in the config entry."""

    preset_id: str
    serial: str | None
    capabilities: Capabilities
    fields: Mapping[str, FieldMapping]
    # HA device the mapping was built from (None for a custom mapping without a device).
    device_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialise for ``entry.options``."""
        caps = self.capabilities
        return {
            "preset": self.preset_id,
            "serial": self.serial,
            "device_id": self.device_id,
            "capabilities": {
                "tou_slots": caps.tou_slots,
                "time_step_min": caps.time_step_min,
                "time_window_constrained": caps.time_window_constrained,
                "soc_min": caps.soc_min,
            },
            "fields": {name: fm.to_dict() for name, fm in self.fields.items()},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> InverterMapping:
        """Deserialise from ``entry.options``."""
        return cls(
            preset_id=str(data["preset"]),
            serial=data.get("serial"),
            capabilities=Capabilities.from_dict(dict(data.get("capabilities", {}))),
            fields={k: FieldMapping.from_dict(v) for k, v in data.get("fields", {}).items()},
            device_id=data.get("device_id"),
        )


def serial_from_identifiers(
    identifiers: Iterable[tuple[str, str]], platform: str, exclude: Iterable[str] = ()
) -> str | None:
    """Device serial as published by the source integration in its device identifiers.

    ``exclude``: identifier values that are not a serial (ha-solarman also lists its config
    entry id there).
    """
    skip = set(exclude)
    return next(
        (
            value
            for domain, value in sorted(identifiers)
            if domain == platform and value not in skip
        ),
        None,
    )


@dataclass(frozen=True, slots=True)
class DeviceIds:
    """The device's own ids a preset's unique_id template may use (D-158)."""

    serial: str | None = None
    entry_id: str | None = None  # slugified: lower case, as ha-solarman builds its ids
    mac: str | None = None  # upper case with colons, as ESPHome builds its ids

    def unique_id(self, template: str, key: str) -> str | None:
        """Return the template filled in, or ``None`` when an id it needs is unknown."""
        known = {"serial": self.serial, "entry_id": self.entry_id, "mac": self.mac}
        try:
            return template.format_map(_Strict(known, key))
        except KeyError:
            return None


class _Strict(dict[str, str]):
    def __init__(self, known: Mapping[str, str | None], key: str) -> None:
        super().__init__({k: v for k, v in known.items() if v is not None}, key=key)

    def __missing__(self, name: str) -> str:
        raise KeyError(name)


def auto_map(
    preset: Preset,
    device: DeviceIds | None,
    entities: Iterable[RegistryEntity],
    device_id: str | None = None,
) -> InverterMapping:
    """Fill the mapping from a preset using entities of one device.

    Matching is by unique_id (D-028, case-insensitive: MAC spelling), restricted to the preset
    platform and to the field's domain, so renamed entity_ids, other integrations' entities and
    helpers on the same device (e.g. utility_meter) are ignored. A key's alternatives are tried
    in order (D-158).
    """
    by_unique_id = {
        e.unique_id.casefold(): e
        for e in entities
        if e.unique_id is not None and not e.disabled and e.platform == preset.platform
    }
    definitions = catalog(preset.capabilities.tou_slots)
    mapped: dict[str, FieldMapping] = {}
    if device is not None and not preset.is_custom:
        for name, source in preset.sources.items():
            domain = source.domain or definitions[name].domain
            for key in source.keys:
                uid = device.unique_id(preset.unique_id_template, key)
                entity = by_unique_id.get(uid.casefold()) if uid is not None else None
                if entity is not None and domain_of(entity.entity_id) == domain:
                    mapped[name] = FieldMapping(entity.entity_id, source.polarity, source.values)
                    break
    serial = device.serial if device is not None else None
    return InverterMapping(preset.id, serial, preset.capabilities, mapped, device_id)


def add_missing_fields(current: InverterMapping, fresh: InverterMapping) -> InverterMapping:
    """Add fields the preset gained since ``current`` was saved; never touch existing ones.

    Used by config entry migrations, so user corrections survive preset updates.
    """
    added = {name: fm for name, fm in fresh.fields.items() if name not in current.fields}
    return InverterMapping(
        preset_id=current.preset_id,
        serial=current.serial,
        capabilities=current.capabilities,
        fields={**current.fields, **added},
        device_id=current.device_id,
    )


def _time_options_ok(options: Iterable[Any], step_min: int) -> bool:
    for option in options:
        match = _TIME_OPTION.match(str(option))
        if match is None:
            return False
        hour, minute = int(match["h"]), int(match["m"])
        if hour > 23 or minute > 59 or minute % step_min:
            return False
    return True


def validate_field(
    definition: FieldDef,
    mapping: FieldMapping | None,
    snapshot: EntitySnapshot | None,
    capabilities: Capabilities,
) -> FieldStatus:
    """Status of a single field. Fail-closed: anything doubtful is not OK."""
    if mapping is None or snapshot is None:
        return FieldStatus.MISSING
    domain = domain_of(mapping.entity_id)
    if domain not in definition.domains:
        return FieldStatus.WRONG_DOMAIN
    if definition.polarities and mapping.polarity not in definition.polarities:
        return FieldStatus.MISSING_POLARITY
    if snapshot.state in UNAVAILABLE_STATES:
        return FieldStatus.UNAVAILABLE
    if definition.unit is not UnitKind.NONE and (
        snapshot.attributes.get("unit_of_measurement") not in UNIT_FACTORS[definition.unit]
    ):
        return FieldStatus.WRONG_UNIT
    if not values_fit(definition, domain, mapping.values):
        return FieldStatus.UNKNOWN_OPTIONS
    options = snapshot.attributes.get("options")
    if (
        domain == "select"
        and mapping.values is not None
        and (not isinstance(options, list) or not set(mapping.values.values()) <= set(options))
    ):
        return FieldStatus.UNKNOWN_OPTIONS
    if definition.kind is ValueKind.TIME:
        if domain == "select" and (
            not isinstance(options, list)
            or not options
            or not _time_options_ok(options, capabilities.time_step_min)
        ):
            return FieldStatus.UNKNOWN_OPTIONS
        if domain == "time" and parse_hmm(snapshot.state) is None:
            return FieldStatus.UNKNOWN_OPTIONS
    return FieldStatus.OK


def validate(
    mapping: InverterMapping, lookup: Callable[[str], EntitySnapshot | None]
) -> dict[str, FieldStatus]:
    """Status of every catalog field (unmapped fields are ``missing``)."""
    statuses: dict[str, FieldStatus] = {}
    for name, definition in catalog(mapping.capabilities.tou_slots).items():
        field_mapping = mapping.fields.get(name)
        snapshot = lookup(field_mapping.entity_id) if field_mapping is not None else None
        statuses[name] = validate_field(definition, field_mapping, snapshot, mapping.capabilities)
    return statuses


@dataclass(frozen=True, slots=True)
class Features:
    """Which features the current mapping supports. Broken fields disable only their feature."""

    read: bool
    tou: bool
    control: bool


def features(mapping: InverterMapping, statuses: Mapping[str, FieldStatus]) -> Features:
    """Derive feature availability from field statuses."""
    groups = catalog(mapping.capabilities.tou_slots)

    def all_ok(group: FieldGroup) -> bool:
        return all(
            statuses.get(name) is FieldStatus.OK
            for name, definition in groups.items()
            if definition.group is group and definition.needed
        )

    read = all_ok(FieldGroup.READ)
    # Writing ToU or control without being able to read the inverter makes no sense.
    return Features(
        read=read,
        tou=read and all_ok(FieldGroup.TOU),
        control=read and all_ok(FieldGroup.CONTROL),
    )
