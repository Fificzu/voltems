"""Panel websocket subscription."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems.const import DOMAIN

from .conftest import async_setup_voltems


async def _subscribe(hass_ws_client: WebSocketGenerator, hass: HomeAssistant, **kw: Any) -> Any:
    client = await hass_ws_client(hass, **kw)
    await client.send_json_auto_id({"type": "voltems/subscribe"})
    result = await client.receive_json()
    return client, result


async def test_subscribe_streams_snapshot(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    await async_setup_voltems(hass, sunsynk_device)
    client, result = await _subscribe(hass_ws_client, hass)
    assert result["success"] is True

    event = (await client.receive_json())["event"]
    assert event["configured"] is True
    assert event["status"] == "ok"
    assert event["mode"] == "manual"
    assert event["control_enabled"] is False
    assert event["features"] == {"read": True, "tou": True, "control": True}
    assert event["battery"] == {"capacity_kwh": 30, "reserve_soc": 20, "soc_min": 15}
    state = event["state"]
    assert state["battery_soc"] == 72.1
    assert state["grid_power_w"] == 8744.75
    assert state["pv_strings_w"] == [0.0, 0.0, None, None]
    # Daily counters of the inverter (no recorder needed, D-035).
    assert event["today"]["source"] == "inverter"
    assert event["today"]["grid_import_kwh"] == 14.0


async def test_updates_are_pushed(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    freezer: FrozenDateTimeFactory,
) -> None:
    await async_setup_voltems(hass, sunsynk_device)
    client, _ = await _subscribe(hass_ws_client, hass)
    await client.receive_json()  # initial snapshot

    hass.states.async_set("sensor.deye_grid_ct_power", "-1500", {"unit_of_measurement": "W"})
    freezer.tick(timedelta(seconds=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    event = (await client.receive_json())["event"]
    assert event["state"]["grid_power_w"] == -1500


async def test_subscription_survives_entry_reload(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    client, _ = await _subscribe(hass_ws_client, hass)
    await client.receive_json()

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    # Without any coordinator tick: the loaded-state change itself must push a fresh snapshot.
    events = []
    while True:
        event = (await asyncio.wait_for(client.receive_json(), timeout=2))["event"]
        events.append(event["configured"])
        if event["configured"]:
            break
    assert events[-1] is True


async def test_unconfigured_entry(hass: HomeAssistant, hass_ws_client: WebSocketGenerator) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=3, data={}, options={})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    client, result = await _subscribe(hass_ws_client, hass)
    assert result["success"] is True
    assert (await client.receive_json())["event"] == {
        "v": 1,
        "configured": False,
        "setup": {"inverter": False, "battery": False, "tariff": False, "installation": False},
    }


async def test_requires_admin(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
    sunsynk_device: str,
) -> None:
    await async_setup_voltems(hass, sunsynk_device)
    _, result = await _subscribe(hass_ws_client, hass, access_token=hass_read_only_access_token)
    assert result["success"] is False
    assert result["error"]["code"] == "unauthorized"
