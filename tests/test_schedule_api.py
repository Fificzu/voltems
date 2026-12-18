"""Manual schedule over websocket: draft, validation, instruction, "set by hand", settings."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems.audit.model import EventType
from custom_components.voltems.const import OPT_INSTALLATION, OPT_PROFILES
from custom_components.voltems.planner.sell_floor import FloorHour
from custom_components.voltems.schedule_context import ScheduleContext

from .conftest import async_setup_voltems


class Panel:
    def __init__(self, client: Any) -> None:
        self.client = client

    async def call(self, type_: str, **data: Any) -> dict[str, Any]:
        await self.client.send_json_auto_id({"type": f"voltems/{type_}", **data})
        response: dict[str, Any] = await self.client.receive_json()
        return response


async def panel(hass: HomeAssistant, ws: WebSocketGenerator) -> Panel:
    return Panel(await ws(hass))


async def test_first_draft_is_rebuilt_from_the_inverter(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    # v3 -> v4 migration: the reference installation is on LOAD (D-060).
    assert entry.version == 5
    assert entry.options[OPT_INSTALLATION]["normal_variant"] == "zero_export_load"

    response = await (await panel(hass, hass_ws_client)).call("schedule/get")
    assert response["success"] is True
    view = response["result"]
    modes = [h["mode"] for h in view["draft"]]
    assert modes[:6] == ["charge"] * 6
    assert modes[6:21] == ["normal"] * 15
    validation = view["validation"]
    assert validation["ok"] is True
    assert (validation["range_count"], validation["max_slots"]) == (2, 6)
    assert validation["ranges"][1] == {
        "start_hour": 21,
        "end_hour": 30,
        "soc": 100,
        "charge": "grid",
    }
    instruction = view["instruction"]
    # The rebuilt draft compiles to exactly what the inverter has: nothing to click.
    assert instruction["tou_writes"] == 0
    assert not any(any(s["changed"].values()) for s in instruction["slots"])
    assert view["installation"]["slot_power_effective_w"] == 8000
    assert view["profiles_saved"] is False
    assert view["profiles"]["sell"]["min_sell_price"] == 1.1
    assert view["applied"] is None
    assert view["sync_status"] == "no_expected"


async def test_edit_validate_and_mark_applied(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ui = await panel(hass, hass_ws_client)
    view = (await ui.call("schedule/get"))["result"]
    hours = view["draft"]
    hours[17] = view["profiles"]["sell"]
    hours[10] = {**view["profiles"]["normal"], "tou_soc": 40}

    view = (await ui.call("schedule/save", hours=hours))["result"]
    assert view["validation"]["range_count"] == 4
    instruction = view["instruction"]
    assert instruction["tou_writes"] == 3  # prog3/prog4 start + prog3 SOC
    # No RCE in tests: selling at 17:00 is blocked (fail-closed) and says why.
    assert instruction["hours"][17] == {
        "sell_price": None,
        "solar_export": False,
        "sell_blocked": True,
        "price_unknown": True,
    }
    assert instruction["runtime"]["changes"] == []
    # Tariff prices are known, RCE is not (tests): BUY per hour, SELL unknown.
    assert len(view["prices"]) == 24
    assert all(p["buy"] is not None and p["sell"] is None for p in view["prices"])

    response = await ui.call("schedule/mark_applied")
    assert response["success"] is True
    assert response["result"]["applied"]["matches_draft"] is True
    await hass.async_block_till_done()
    sensor = hass.states.get("binary_sensor.voltems_tou_in_sync")
    assert sensor is not None
    assert sensor.state == "off"  # not set by hand yet: the inverter still has its previous program
    assert sensor.attributes["differences"] == ["prog3_time", "prog3_capacity", "prog4_time"]
    (event,) = entry.runtime_data.audit.events([EventType.CONFIG_CHANGE])
    assert event.key == "schedule_marked_applied"

    # Back to the inverter's program and confirm it: now in sync.
    view = (await ui.call("schedule/reset", source="inverter"))["result"]
    assert view["applied"]["matches_draft"] is False
    assert (await ui.call("schedule/mark_applied"))["success"] is True
    await hass.async_block_till_done()
    sensor = hass.states.get("binary_sensor.voltems_tou_in_sync")
    assert sensor is not None
    assert sensor.state == "on"

    view = (await ui.call("schedule/reset", source="applied"))["result"]
    assert view["applied"]["matches_draft"] is True


async def test_invalid_input_is_refused(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    await async_setup_voltems(hass, sunsynk_device)
    ui = await panel(hass, hass_ws_client)
    view = (await ui.call("schedule/get"))["result"]
    bad = [{**h, "mode": "turbo"} for h in view["draft"]]
    assert (await ui.call("schedule/save", hours=bad))["error"]["code"] == "invalid_schedule"
    assert (await ui.call("schedule/save", hours=view["draft"][:23]))["success"] is False

    # 7 ranges: shown with conflicts, cannot be marked as applied.
    hours = view["draft"]
    for hour in (7, 9, 11, 13):
        hours[hour] = {**hours[hour], "tou_soc": 60}
    view = (await ui.call("schedule/save", hours=hours))["result"]
    assert view["validation"]["ok"] is False
    assert view["validation"]["issues"][0]["code"] == "too_many_ranges"
    assert view["instruction"] is None
    assert (await ui.call("schedule/mark_applied"))["error"]["code"] == "schedule_invalid"


async def test_settings_are_saved_to_options(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ui = await panel(hass, hass_ws_client)
    view = (await ui.call("schedule/get"))["result"]
    profiles = view["profiles"]
    bad = {**profiles, "normal": {**profiles["normal"], "tou_soc": 5}}
    response = await ui.call("schedule/settings", profiles=bad)
    assert response["error"]["code"] == "invalid_profile"

    profiles["sell"]["sell_stop_soc"] = 60
    response = await ui.call(
        "schedule/settings",
        profiles=profiles,
        installation={"normal_variant": "zero_export_ct", "slot_power_w": 6000},
    )
    assert response["success"] is True
    assert response["result"]["profiles_saved"] is True
    assert response["result"]["installation"]["slot_power_effective_w"] == 6000
    assert entry.options[OPT_PROFILES]["sell"]["sell_stop_soc"] == 60
    backup = entry.runtime_data.backups.list()[0]
    assert backup.reason == "schedule_settings"
    assert OPT_PROFILES not in backup.options  # the state before the change
    assert entry.state.name == "LOADED"  # options saved without a reload

    response = await ui.call("schedule/settings", installation={"normal_variant": "selling_first"})
    assert response["error"]["code"] == "invalid_settings"


async def test_unreadable_inverter_values_block_unsaved_default_profiles(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    # Review of hacs/default#16217: without saved profiles, an unreadable current would be
    # replaced by the entity maximum; nothing compiles from that guess (fail-closed).
    await async_setup_voltems(hass, sunsynk_device)
    hass.states.async_set("number.deye_battery_max_charge_current", "unavailable")
    await hass.async_block_till_done()
    ui = await panel(hass, hass_ws_client)
    view = (await ui.call("schedule/get"))["result"]
    assert view["validation"]["ok"] is False
    assert "profiles_unreadable" in {i["code"] for i in view["validation"]["issues"]}

    # Saved profiles do not depend on the reading.
    response = await ui.call("schedule/settings", profiles=view["profiles"])
    assert response["success"] is True
    view = (await ui.call("schedule/get"))["result"]
    assert "profiles_unreadable" not in {i["code"] for i in view["validation"]["issues"]}


async def test_prices_of_each_hours_next_occurrence(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # D-111, D-114: an hour already gone today runs next tomorrow and shows tomorrow's prices
    # (15.11 at 21:51 the list showed Sunday's 0.79 for a sale that runs Monday at 1.58).
    await hass.config.async_set_time_zone("Europe/Warsaw")
    entry = await async_setup_voltems(hass, sunsynk_device)
    now = dt_util.parse_datetime("2026-11-15T21:30:00+01:00")
    assert now is not None

    def day(date: Any) -> list[SimpleNamespace]:
        offset = 0.0 if date == now.date() else 1.0
        start = dt_util.start_of_local_day(date)
        return [
            SimpleNamespace(
                start=dt_util.as_utc(start + timedelta(hours=h)),
                buy_final_pln_kwh=0.6 + offset,
                sell_final_pln_kwh=None if (offset and h == 23) else 0.4 + offset + h / 100,
                buy_distribution_pln_kwh=0.15,
                zone=None,
            )
            for h in range(24)
        ]

    monkeypatch.setattr(entry.runtime_data.prices, "day", day)
    ctx = ScheduleContext(hass, entry, entry.runtime_data)
    prices = ctx.prices_next(now)
    assert list(prices[15]) == [pytest.approx(1.6), pytest.approx(1.55), True]
    assert list(prices[21]) == [pytest.approx(0.6), pytest.approx(0.61), False]
    assert prices[22][2] is False
    assert [p[2] for p in prices].count(True) == 21
    # The view carries them with the flag.
    ui = await panel(hass, hass_ws_client)
    view = (await ui.call("schedule/get"))["result"]
    assert set(view["prices"][0]) == {"buy", "sell", "tomorrow"}
    assert "estimate" in view  # D-117 (None here: no consumption forecast in tests)


async def test_manual_sell_floor_weighs_the_deposit(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    """D-131, D-132: the floor on the published SELL is the weighed cost plus margin over d."""
    entry = await async_setup_voltems(hass, sunsynk_device)
    ctx = ScheduleContext(hass, entry, entry.runtime_data)
    battery = entry.runtime_data.battery
    profiles = ctx.profiles
    sell = replace(profiles.sell, tou_soc=20, sell_stop_soc=20)
    # A sale at 7:00 down to 20 %, then a day at the peak price: all of it is bought back.
    hours = [
        FloorHour(sell, 1.1937, 0.3859, 0.8, 1.0, 0.0),
        *(FloorHour(profiles.normal, 1.1937, 0.3859, 0.8, 1.0, 0.0) for _ in range(13)),
        FloorHour(profiles.normal, 0.5858, 0.1535, 0.8, 1.0, 0.0),
    ]
    floors = ctx.sell_floors(hours, cyclic=False)
    peak_weighed = 0.3859 + (1.1937 - 0.3859) * 0.8
    assert floors[0] == pytest.approx((peak_weighed + battery.sell_margin_pln_kwh) / 0.8)
