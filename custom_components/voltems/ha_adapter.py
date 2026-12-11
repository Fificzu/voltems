"""Read-only glue between Home Assistant and the pure adapter.

Converts registry entries and states into adapter types. Nothing here writes to HA: it only
reads the device/entity registries and the state machine.
"""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .adapter.fields import FieldGroup, catalog
from .adapter.mapping import (
    EntitySnapshot,
    InverterMapping,
    RegistryEntity,
    auto_map,
    serial_from_identifiers,
)
from .adapter.preset import Preset


def snapshot_of(state: State | None) -> EntitySnapshot | None:
    """Adapter view of an HA state."""
    if state is None:
        return None
    return EntitySnapshot(state.state, dict(state.attributes), state.last_reported)


def state_lookup(hass: HomeAssistant) -> Callable[[str], EntitySnapshot | None]:
    """Lookup function over the live state machine.

    An entity that is registered but has no state yet (e.g. MQTT entities during HA startup) is
    reported as ``unavailable``, not as missing: the mapping is fine, the data is not there yet.
    """
    registry = er.async_get(hass)

    def lookup(entity_id: str) -> EntitySnapshot | None:
        state = hass.states.get(entity_id)
        if state is None and registry.async_get(entity_id) is not None:
            return EntitySnapshot(STATE_UNAVAILABLE)
        return snapshot_of(state)

    return lookup


def device_entities(hass: HomeAssistant, device_id: str) -> list[RegistryEntity]:
    """Registry entities of a device, including disabled ones (auto_map skips those)."""
    registry = er.async_get(hass)
    return [
        RegistryEntity(e.entity_id, e.unique_id, e.platform, e.disabled_by is not None)
        for e in er.async_entries_for_device(registry, device_id, include_disabled_entities=True)
    ]


def map_device(hass: HomeAssistant, preset: Preset, device_id: str) -> InverterMapping:
    """Auto-map one device with a preset."""
    device = dr.async_get(hass).async_get(device_id)
    serial = (
        serial_from_identifiers(device.identifiers, preset.platform)
        if device is not None and preset.platform is not None
        else None
    )
    return auto_map(preset, serial, device_entities(hass, device_id), device_id)


def candidate_devices(hass: HomeAssistant, preset: Preset) -> list[str]:
    """Devices on which the preset finds at least one required read field, best match first."""
    if preset.platform is None:
        return []
    required = {
        n for n, d in catalog(preset.capabilities.tou_slots).items() if d.group is FieldGroup.READ
    }
    scored: list[tuple[int, str]] = []
    for device in dr.async_get(hass).devices:
        if serial_from_identifiers(device.identifiers, preset.platform) is None:
            continue
        found = len(required & set(map_device(hass, preset, device.id).fields))
        if found:
            scored.append((found, device.id))
    return [device_id for _, device_id in sorted(scored, key=lambda s: -s[0])]
