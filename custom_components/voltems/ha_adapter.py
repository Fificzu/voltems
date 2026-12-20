"""Read-only glue between Home Assistant and the pure adapter.

Converts registry entries and states into adapter types. Nothing here writes to HA: it only
reads the device/entity registries and the state machine.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from .adapter.fields import FieldGroup, catalog
from .adapter.mapping import (
    DeviceIds,
    EntitySnapshot,
    InverterMapping,
    RegistryEntity,
    auto_map,
    serial_from_identifiers,
)
from .adapter.preset import Preset
from .adapter.tou import writable_entities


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


def foreign_writable(hass: HomeAssistant, mapping: InverterMapping) -> list[str]:
    """Writable entities of the mapping that are not on its inverter device (D-107).

    The guard writes every mapped writable entity; a field corrected to another device's
    entity (options flow, import) would be written too (20.12 review). A mapping without a
    device (Custom preset) writes nothing.
    """
    if mapping.device_id is None:
        return []
    own = {e.entity_id for e in device_entities(hass, mapping.device_id)}
    return sorted(entity_id for entity_id in writable_entities(mapping) if entity_id not in own)


def _owned_by(hass: HomeAssistant, device: dr.DeviceEntry, platform: str) -> bool:
    """Whether the device belongs to a config entry of the platform.

    A device has exactly one config entry since HA 2026.8 (``config_entry_id``); the old
    ``config_entries`` set is deprecated and goes away in HA 2027.10.
    """
    entry = hass.config_entries.async_get_entry(device.config_entry_id)
    return entry is not None and entry.domain == platform


def device_ids(hass: HomeAssistant, device: dr.DeviceEntry, platform: str) -> DeviceIds:
    """Return the device's own ids a preset's unique_id template may use (D-158)."""
    entries = [device.config_entry_id] if _owned_by(hass, device, platform) else []
    mac = next(
        (value for kind, value in sorted(device.connections) if kind == dr.CONNECTION_NETWORK_MAC),
        None,
    )
    return DeviceIds(
        serial=serial_from_identifiers(device.identifiers, platform, exclude=entries),
        # ha-solarman: unique_id = slugify(f"{entry_id}_{key}").
        entry_id=slugify(entries[0]) if entries else None,
        mac=mac.upper() if mac is not None else None,
    )


def map_device(hass: HomeAssistant, preset: Preset, device_id: str) -> InverterMapping:
    """Auto-map one device with a preset."""
    device = dr.async_get(hass).async_get(device_id)
    ids = (
        device_ids(hass, device, preset.platform)
        if isinstance(device, dr.DeviceEntry) and preset.platform is not None
        else None  # a sub-device (e.g. ESPHome's "ESP Board") is never the inverter
    )
    return auto_map(preset, ids, device_entities(hass, device_id), device_id)


def candidate_devices(hass: HomeAssistant, preset: Preset) -> list[str]:
    """Devices on which the preset finds at least one required read field, best match first."""
    if preset.platform is None:
        return []
    required = {
        n for n, d in catalog(preset.capabilities.tou_slots).items() if d.group is FieldGroup.READ
    }
    scored: list[tuple[int, str]] = []
    for device in dr.async_get(hass).devices:
        if not _owned_by(hass, device, preset.platform):
            continue
        found = len(required & set(map_device(hass, preset, device.id).fields))
        if found:
            scored.append((found, device.id))
    return [device_id for _, device_id in sorted(scored, key=lambda s: -s[0])]


def detect_preset(hass: HomeAssistant, presets: Sequence[Preset]) -> str | None:
    """Return the first preset (in the given order) that finds an inverter device, if any."""
    return next((p.id for p in presets if candidate_devices(hass, p)), None)
