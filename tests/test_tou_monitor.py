"""Physical ToU watch on a fake HA: sync sensor, tou/get, external change episodes."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems.audit.model import EventType

from .conftest import async_setup_voltems


async def _tou_get(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> Any:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "voltems/tou/get"})
    result = await client.receive_json()
    assert result["success"] is True
    return result["result"]


def _set(hass: HomeAssistant, entity_id: str, state: str) -> None:
    old = hass.states.get(entity_id)
    assert old is not None
    hass.states.async_set(entity_id, state, old.attributes)


async def test_reads_the_physical_program(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    await async_setup_voltems(hass, sunsynk_device)
    sensor = hass.states.get("binary_sensor.voltems_tou_in_sync")
    assert sensor is not None
    assert sensor.state == "unknown"  # nothing expected yet (E4a: no schedule applied)
    assert sensor.attributes["status"] == "no_expected"

    result = await _tou_get(hass, hass_ws_client)
    assert [s["start"] for s in result["actual"]] == [
        "0:00", "6:00", "9:00", "13:00", "17:00", "21:00",
    ]  # fmt: skip
    assert result["actual"][0] == {"start": "0:00", "soc": 100, "power_w": 8000, "charge": "grid"}
    assert result["controls"]["work_mode"] == "zero_export_load"
    assert result["controls"]["use_timer"] is True
    assert result["episodes"] == []
    assert result["unreadable_fields"] == []


async def test_external_change_becomes_one_episode(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    _set(hass, "select.deye_prog2_time", "1:00")
    _set(hass, "number.deye_prog2_capacity", "85")
    _set(hass, "switch.deye_solar_export", "on")
    _set(hass, "switch.deye_solar_export", "off")
    await hass.async_block_till_done()

    result = await _tou_get(hass, hass_ws_client)
    assert result["actual"][1]["start"] == "1:00"
    assert result["open_episode"]["transitions"] == 4
    assert result["episodes"] == []

    freezer.tick(timedelta(seconds=150))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    result = await _tou_get(hass, hass_ws_client)
    assert result["open_episode"] is None
    (episode,) = result["episodes"]
    assert episode["type"] == "tou_change"
    assert episode["key"] == "tou_change_external"
    assert episode["params"] == {"fields": 2, "transitions": 4}
    assert episode["details"]["changes"]["solar_export"] == {
        "before": False,
        "after": False,
        "transitions": 2,
    }
    assert entry.runtime_data.audit.events([EventType.TOU_CHANGE])


async def test_unavailable_field_makes_the_program_unreadable(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    _set(hass, "number.deye_prog4_power", "unavailable")
    await hass.async_block_till_done()
    result = await _tou_get(hass, hass_ws_client)
    assert result["status"] == "unreadable"
    assert result["actual"] is None
    assert result["unreadable_fields"] == ["prog4_power"]
    # Coming back with the same value is not a change.
    _set(hass, "number.deye_prog4_power", "8000")
    await hass.async_block_till_done()
    assert entry.runtime_data.tou.open_episode is None


async def test_open_episode_is_logged_on_unload(hass: HomeAssistant, sunsynk_device: str) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    audit = entry.runtime_data.audit
    _set(hass, "select.deye_load_limit", "Allow Export")
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    (event,) = audit.events([EventType.TOU_CHANGE])
    assert event.details["changes"]["work_mode"]["after"] == "selling_first"


async def test_attribute_only_update_does_not_bump_the_revision(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    monitor = entry.runtime_data.tou
    revision = monitor.revision
    old = hass.states.get("select.deye_prog3_time")
    assert old is not None
    hass.states.async_set(old.entity_id, old.state, {**old.attributes, "friendly_name": "x"})
    await hass.async_block_till_done()
    assert monitor.revision == revision


async def test_snapshot_copies_the_settings_and_survives_a_reload(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # D-094: a read-only copy of ToU and controls before VoltEMS takes over from another controller.
    entry = await async_setup_voltems(hass, sunsynk_device)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "voltems/tou/snapshot", "label": " przed zmianą "})
    saved = await client.receive_json()
    assert saved["success"] is True
    (copy,) = saved["result"]["snapshots"]
    assert copy["label"] == "przed zmianą"
    assert copy["complete"] is True
    assert copy["values"]["prog1_time"] is not None
    assert "work_mode" in copy["values"]
    (event,) = entry.runtime_data.audit.events([EventType.CONFIG_CHANGE])
    assert event.key == "inverter_snapshot_saved"

    # A field that cannot be read makes the copy partial (kept, never restorable).
    _set(hass, "select.deye_prog2_time", "unavailable")
    await hass.async_block_till_done()
    await client.send_json_auto_id({"type": "voltems/tou/snapshot"})
    partial = (await client.receive_json())["result"]["snapshots"]
    assert [s["complete"] for s in partial] == [False, True]

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await client.send_json_auto_id({"type": "voltems/tou/snapshots"})
    listed = (await client.receive_json())["result"]["snapshots"]
    assert [s["label"] for s in listed] == ["", "przed zmianą"]


async def test_own_writes_are_not_external_changes(
    hass: HomeAssistant, sunsynk_device: str, freezer: FrozenDateTimeFactory
) -> None:
    # D-098: the readback of a write VoltEMS sent is no episode; after the window it would be.
    entry = await async_setup_voltems(hass, sunsynk_device)
    monitor = entry.runtime_data.tou
    monitor.note_own_write("number.deye_prog2_capacity", dt_util.utcnow())
    _set(hass, "number.deye_prog2_capacity", "55")
    await hass.async_block_till_done()
    assert monitor.open_episode is None
    assert monitor.values["prog2_capacity"] == 55.0

    freezer.tick(timedelta(minutes=3))
    _set(hass, "number.deye_prog2_capacity", "60")  # someone else, later
    await hass.async_block_till_done()
    episode = getattr(monitor, "open_episode")  # noqa: B009 - re-read after the change
    assert episode is not None
    assert episode.changes["prog2_capacity"].before == 55.0
