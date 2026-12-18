"""Device ids from the HA registries for the presets' unique_id templates (D-158)."""

from __future__ import annotations

import json
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.voltems.adapter.preset import load_preset
from custom_components.voltems.ha_adapter import candidate_devices, device_ids, map_device

from .conftest import REPO_ROOT


def _populate(hass: HomeAssistant, fixture: str) -> str:
    raw: dict[str, Any] = json.loads(
        (REPO_ROOT / "tests" / "fixtures" / fixture).read_text(encoding="utf-8")
    )
    device_raw = raw["device"]
    entry = MockConfigEntry(
        domain=device_raw["config_entry_domain"], entry_id=device_raw["config_entry_id"]
    )
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(d, v) for d, v in device_raw["identifiers"]},
        connections={(k, v) for k, v in device_raw["connections"]},
        manufacturer=device_raw["manufacturer"],
        model=device_raw["model"],
        name=device_raw["name"],
    )
    registry = er.async_get(hass)
    for entity in raw["entities"]:
        domain, object_id = entity["entity_id"].split(".", 1)
        registry.async_get_or_create(
            domain,
            entity["platform"],
            entity["unique_id"],
            suggested_object_id=object_id,
            device_id=device.id,
            config_entry=entry,
            disabled_by=er.RegistryEntryDisabler.INTEGRATION if entity["disabled"] else None,
        )
    for entity_id, state in raw["states"].items():
        hass.states.async_set(entity_id, state["state"], state["attributes"])
    return device.id


async def test_solarman_ids_come_from_its_config_entry(hass: HomeAssistant) -> None:
    device_id = _populate(hass, "ha_solarman_deye_p3.json")
    device = dr.async_get(hass).async_get(device_id)
    assert isinstance(device, dr.DeviceEntry)

    ids = device_ids(hass, device, "solarman")

    # The entry id is listed among the identifiers too: it is not the serial.
    assert ids.serial == "2401010001"
    assert ids.entry_id == "01jq8z5y2v3w4x5y6z7a8b9c0d"
    assert ids.mac == "AA:BB:CC:00:11:22"
    mapping = map_device(hass, load_preset("ha_solarman"), device_id)
    assert mapping.fields["prog1_time"].entity_id == "time.inverter_program_1_time"
    assert candidate_devices(hass, load_preset("ha_solarman")) == [device_id]


@pytest.mark.parametrize("fixture", ["lewa_reka_3p.json", "lewa_reka_1p.json"])
async def test_esphome_ids_come_from_the_mac(hass: HomeAssistant, fixture: str) -> None:
    device_id = _populate(hass, fixture)

    mapping = map_device(hass, load_preset("lewa_reka"), device_id)

    assert mapping.fields["work_mode"].entity_id == "select.deye_inverter_system_work_mode"
    assert mapping.serial is None
    assert candidate_devices(hass, load_preset("lewa_reka")) == [device_id]
    # Another preset's platform never offers this device.
    assert candidate_devices(hass, load_preset("ha_solarman")) == []
