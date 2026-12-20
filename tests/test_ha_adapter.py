"""Device ids from the HA registries for the presets' unique_id templates (D-158)."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
import pytest

from custom_components.voltems.adapter.preset import load_preset
from custom_components.voltems.ha_adapter import (
    candidate_devices,
    detect_preset,
    device_ids,
    map_device,
)

from .conftest import populate_device


async def test_solarman_ids_come_from_its_config_entry(hass: HomeAssistant) -> None:
    device_id = populate_device(hass, "ha_solarman_deye_p3.json")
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
    device_id = populate_device(hass, fixture)

    mapping = map_device(hass, load_preset("lewa_reka"), device_id)

    assert mapping.fields["work_mode"].entity_id == "select.deye_inverter_system_work_mode"
    assert mapping.serial is None
    assert candidate_devices(hass, load_preset("lewa_reka")) == [device_id]
    # Another preset's platform never offers this device.
    assert candidate_devices(hass, load_preset("ha_solarman")) == []


async def test_solarman_ids_need_its_own_config_entry(hass: HomeAssistant) -> None:
    """The device's single config entry (``config_entry_id``) gives the entry id, nothing else."""
    device_id = populate_device(hass, "ha_solarman_deye_p3.json")
    device = dr.async_get(hass).async_get(device_id)
    assert isinstance(device, dr.DeviceEntry)

    ids = device_ids(hass, device, "esphome")  # asked for another platform

    assert ids.entry_id is None
    assert ids.serial is None  # the identifiers are solarman's, not esphome's
    assert ids.mac == "AA:BB:CC:00:11:22"


async def test_detect_preset_keeps_the_given_order(hass: HomeAssistant) -> None:
    populate_device(hass, "lewa_reka_3p.json")
    populate_device(hass, "ha_solarman_deye_p3.json")
    lewa_reka, solarman = load_preset("lewa_reka"), load_preset("ha_solarman")
    sunsynk = load_preset("sunsynk_kellerza")

    assert detect_preset(hass, [sunsynk, solarman, lewa_reka]) == "ha_solarman"
    assert detect_preset(hass, [lewa_reka, solarman]) == "lewa_reka"
    assert detect_preset(hass, [sunsynk]) is None
