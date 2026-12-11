"""Coordinator + entities on a registry populated like a real HA."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import async_get_platforms
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.voltems.adapter.mapping import FieldMapping
from custom_components.voltems.const import DOMAIN, SIGNAL_UPDATE
from custom_components.voltems.coordinator import VoltemsCoordinator

from .conftest import async_setup_voltems

ENTITIES = (
    "sensor.voltems_status",
    "binary_sensor.voltems_data_ok",
    "switch.voltems_control",
    "select.voltems_mode",
)

_setup = async_setup_voltems


@pytest.fixture
async def entry(hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path) -> MockConfigEntry:
    return await _setup(hass, sunsynk_device)


async def test_entities_have_documented_ids_and_healthy_state(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    states = {entity_id: hass.states.get(entity_id) for entity_id in ENTITIES}
    assert all(states.values()), states

    status = hass.states.get("sensor.voltems_status")
    assert status is not None
    assert status.state == "ok"
    assert status.attributes["issues"] == []
    assert status.attributes["feature_tou"] is True
    assert status.attributes["friendly_name"] == "VoltEMS Status"
    assert hass.states.get("binary_sensor.voltems_data_ok").state == STATE_ON  # type: ignore[union-attr]
    assert hass.states.get("switch.voltems_control").state == STATE_OFF  # type: ignore[union-attr]
    assert hass.states.get("select.voltems_mode").state == "manual"  # type: ignore[union-attr]
    # D-145: signals for automations exist from the start (no tariff in this setup: unknown).
    surplus = hass.states.get("binary_sensor.voltems_pv_surplus")
    assert surplus is not None
    assert surplus.state == STATE_OFF  # night capture: no PV
    assert "surplus_w" in surplus.attributes
    assert hass.states.get("binary_sensor.voltems_cheap_hour") is not None


async def test_mapped_entity_change_refreshes_after_cooldown(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    hass.states.async_set("sensor.deye_battery_soc", "unavailable", {"unit_of_measurement": "%"})
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    status = hass.states.get("sensor.voltems_status")
    assert status is not None
    assert status.state == "data_unavailable"
    assert "field_status:battery_soc:unavailable" in status.attributes["issues"]
    assert hass.states.get("binary_sensor.voltems_data_ok").state == STATE_OFF  # type: ignore[union-attr]


async def test_silence_becomes_stale_on_tick(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    for _ in range(3):  # 3 minutes without any report from the source
        freezer.tick(timedelta(seconds=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    assert hass.states.get("sensor.voltems_status").state == "stale"  # type: ignore[union-attr]

    # A single fresh power report is enough to recover (D-029).
    hass.states.async_set("sensor.deye_grid_ct_power", "1200", {"unit_of_measurement": "W"})
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.voltems_status").state == "ok"  # type: ignore[union-attr]


async def test_wrong_mapping_is_reported_as_mapping_error(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    await _setup(hass, sunsynk_device, {"battery_soc": FieldMapping("number.deye_prog1_capacity")})
    status = hass.states.get("sensor.voltems_status")
    assert status is not None
    assert status.state == "mapping_error"
    assert "field_status:battery_soc:wrong_domain" in status.attributes["issues"]


@pytest.mark.usefixtures("locked")
async def test_control_switch_stays_off_while_writes_are_locked(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    # D-095: until E4b the switch refuses with the reasons, the first being the write lock.
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.voltems_control"}, blocking=True
        )
    assert err.value.translation_key == "control_blocked"
    assert (err.value.translation_placeholders or {})["reasons"].startswith("writes_locked")
    assert hass.states.get("switch.voltems_control").state == STATE_OFF  # type: ignore[union-attr]


async def test_auto_mode_is_the_shadow_mode(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.voltems_mode", "option": "auto"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get("select.voltems_mode").state == "auto"  # type: ignore[union-attr]
    assert entry.options["mode"] == "auto"
    # Control stays off: AUTO only plans (shadow mode, D-071).
    assert hass.states.get("switch.voltems_control").state == STATE_OFF  # type: ignore[union-attr]


async def test_only_mapped_entities_are_watched(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    coordinator: VoltemsCoordinator = entry.runtime_data.coordinator
    watched = coordinator.watched_entities
    assert "sensor.deye_battery_soc" in watched
    assert "select.deye_prog1_time" in watched
    assert not any("eksport" in e or e.startswith(f"sensor.{DOMAIN}") for e in watched)


async def test_unconfigured_entry_has_no_entities(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=3, data={}, options={})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert all(hass.states.get(entity_id) is None for entity_id in ENTITIES)


async def test_unload_and_reload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.voltems_status").state == "ok"  # type: ignore[union-attr]


async def test_registered_entity_without_state_is_unavailable_not_missing(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """During HA startup MQTT entities exist in the registry before they have a state.

    That must read as "no data yet", never as a broken mapping.
    """
    hass.states.async_remove("sensor.deye_battery_soc")
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    status = hass.states.get("sensor.voltems_status")
    assert status is not None
    assert status.state == "data_unavailable"
    assert "field_status:battery_soc:unavailable" in status.attributes["issues"]


async def test_entity_missing_from_registry_is_a_mapping_error(
    hass: HomeAssistant, sunsynk_device: str, bundle_dir: Path
) -> None:
    await _setup(hass, sunsynk_device, {"battery_soc": FieldMapping("sensor.deleted_soc")})
    status = hass.states.get("sensor.voltems_status")
    assert status is not None
    assert status.state == "mapping_error"
    assert "field_status:battery_soc:missing" in status.attributes["issues"]


# Every class with its own add/remove hooks (HA 2026.11 entity_id change in place, D-129).
HOOKED = (
    "binary_sensor.voltems_tou_in_sync",
    "select.voltems_mode",
    "sensor.voltems_buy_price",
    "sensor.voltems_sell_price",
    "sensor.voltems_pv_forecast_today",
    "binary_sensor.voltems_cheap_hour",
)


def _entity(hass: HomeAssistant, entity_id: str) -> Entity:
    for platform in async_get_platforms(hass, DOMAIN):
        if entity_id in platform.entities:
            return platform.entities[entity_id]
    raise AssertionError(entity_id)


@pytest.mark.parametrize("entity_id", HOOKED)
async def test_entity_id_change_is_in_place(
    hass: HomeAssistant, entry: MockConfigEntry, entity_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    entity = _entity(hass, entity_id)
    added = 0

    async def count_added() -> None:
        nonlocal added
        added += 1

    monkeypatch.setattr(entity, "async_added_to_hass", count_added)
    new_id = entity_id.replace("voltems_", "voltems_renamed_")
    er.async_get(hass).async_update_entity(entity_id, new_entity_id=new_id)
    await hass.async_block_till_done()

    assert added == 0  # not removed and added again
    assert entity.entity_id == new_id
    assert hass.states.get(entity_id) is None
    assert hass.states.get(new_id) is not None


async def test_renamed_entity_still_follows_updates(
    hass: HomeAssistant, entry: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    new_id = "select.voltems_renamed_mode"
    er.async_get(hass).async_update_entity("select.voltems_mode", new_entity_id=new_id)
    await hass.async_block_till_done()
    state = hass.states.get(new_id)
    assert state is not None
    before = state.last_reported  # HA updates it on the same State object

    freezer.tick(timedelta(seconds=5))
    async_dispatcher_send(hass, SIGNAL_UPDATE)
    await hass.async_block_till_done()
    after = hass.states.get(new_id)
    assert after is not None
    assert after.last_reported > before  # the signal still reaches it
