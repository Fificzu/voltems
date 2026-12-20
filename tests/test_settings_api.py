"""Panel settings commands: battery, tariff, PV forecast (D-080)."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems import settings_logic
from custom_components.voltems.audit.model import EventType
from custom_components.voltems.const import OPT_BATTERY, OPT_HEATING, OPT_SOLCAST, OPT_TARIFF
from custom_components.voltems.data import temperature_service
from custom_components.voltems.data.solcast import Site, SolcastAuthError

from .conftest import async_setup_voltems

SITE = Site(resource_id="abcd-1234", name="Dach", capacity_kw=9.9)


async def call(ws: Any, type_: str, **data: Any) -> Any:
    await ws.send_json_auto_id({"type": f"voltems/settings/{type_}", **data})
    response = await ws.receive_json()
    assert response["success"] is True, response
    return response["result"]


@pytest.fixture
def solcast_api(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    keys: list[str] = []

    async def _sites(_session: object, key: str) -> list[Site]:
        keys.append(key)
        if key == "bad":
            raise SolcastAuthError("HTTP 401")
        return [SITE]

    monkeypatch.setattr(settings_logic, "async_fetch_sites", _sites)
    return keys


async def test_get_reports_sections_without_secrets(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    await async_setup_voltems(
        hass,
        sunsynk_device,
        extra_options={
            OPT_SOLCAST: {"api_key": "secret-key", "sites": [SITE.to_dict()], "daily_budget": 6}
        },
    )
    ws = await hass_ws_client(hass)
    view = await call(ws, "get")
    assert view["ready"] == {
        "inverter": True,
        "battery": True,
        "tariff": True,
        "installation": True,  # set by the v3 -> v4 migration of the fixture entry
    }
    assert view["inverter"]["preset"] == "sunsynk_kellerza"
    assert view["battery"]["capacity_kwh"] > 0
    assert view["tariff"]["tariff"] == "G12w"
    assert view["solcast"] == {"configured": True, "sites": ["Dach"], "daily_budget": 6}
    assert "secret-key" not in str(view)
    assert any(o["id"] == "enea" for o in view["osds"])


async def test_battery_is_validated_saved_backed_up_and_logged(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    bad = await call(ws, "battery", battery={"capacity_kwh": 0, "reserve_soc": 20, "cycles": 6000})
    assert bad["saved"] is False
    assert bad["errors"]["capacity_kwh"] == "invalid_capacity"

    runtime = entry.runtime_data
    ok = await call(
        ws,
        "battery",
        battery={"capacity_kwh": 32, "reserve_soc": 25, "cycles": 6000, "wear_cost_pln_kwh": 0.1},
    )
    assert ok == {"saved": True, "errors": {}}
    assert runtime.backups.list()[0].reason == "panel_settings"
    (event,) = runtime.audit.events([EventType.CONFIG_CHANGE])
    assert event.key == "config_settings"
    await hass.async_block_till_done()  # reload
    assert entry.options[OPT_BATTERY]["capacity_kwh"] == 32
    assert entry.options[OPT_BATTERY]["reserve_soc"] == 25


async def test_tariff_from_products(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    products = await call(ws, "products", osd="enea")
    assert products
    g12w = next(p for p in products if p["tariff"] == "G12w")
    sell = {"multiplier": 1.23, "negative_as_zero": True}
    bad = await call(ws, "tariff", osd="enea", product="nope/nope", meter_clock="local", sell=sell)
    assert bad["errors"] == {"base": "tariff_invalid"}
    unknown_entity = await call(
        ws,
        "tariff",
        osd="enea",
        product=g12w["value"],
        meter_clock="local",
        sell=sell,
        dynamic={"entity_id": "sensor.not_a_price", "role": "all_in"},
    )
    assert unknown_entity["errors"] == {"dynamic": "dynamic_invalid"}
    ok = await call(ws, "tariff", osd="enea", product=g12w["value"], meter_clock="local", sell=sell)
    assert ok["saved"] is True
    await hass.async_block_till_done()
    assert entry.options[OPT_TARIFF]["tariff"] == "G12w"
    view = await call(ws, "get")
    assert view["ready"]["tariff"] is True
    assert view["tariff"]["product"] == g12w["value"]
    assert view["tariff"]["tariff"] == "G12w"
    assert view["tariff"]["seller_name"] == g12w["seller"]
    assert view["sell"]["multiplier"] == 1.23


async def test_solcast_key_is_checked_and_kept_write_only(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    solcast_api: list[str],
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    bad = await call(ws, "solcast", api_key="bad", daily_budget=10)
    assert bad["errors"] == {"base": "solcast_invalid_auth"}
    ok = await call(ws, "solcast", api_key=" good ", daily_budget=10)
    assert ok["saved"] is True
    await hass.async_block_till_done()
    assert entry.options[OPT_SOLCAST]["api_key"] == "good"
    # An empty key keeps the stored one; only the budget changes.
    await call(ws, "solcast", api_key="", daily_budget=8)
    await hass.async_block_till_done()
    assert entry.options[OPT_SOLCAST] == {
        "api_key": "good",
        "sites": [SITE.to_dict()],
        "daily_budget": 8,
    }
    assert solcast_api == ["bad", "good"]
    await call(ws, "solcast", daily_budget=8, disable=True)
    await hass.async_block_till_done()
    assert OPT_SOLCAST not in entry.options


async def test_solcast_budget_must_cover_every_site(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 20.12 review: with fewer requests than sites, an update never fitted the budget and the
    # forecast stayed "waiting" without a word.
    async def _sites(_session: object, _key: str) -> list[Site]:
        return [SITE, Site("site-2", "Garaż", 3.0)]

    monkeypatch.setattr(settings_logic, "async_fetch_sites", _sites)
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    small = await call(ws, "solcast", api_key="good", daily_budget=1)
    assert small["errors"] == {"base": "solcast_budget_below_sites"}
    assert OPT_SOLCAST not in entry.options
    assert (await call(ws, "solcast", api_key="good", daily_budget=2))["saved"] is True


async def test_installation_variant_is_stored(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    entry = await async_setup_voltems(hass, sunsynk_device)
    ws = await hass_ws_client(hass)
    ok = await call(ws, "installation", normal_variant="zero_export_ct")
    assert ok["saved"] is True
    await hass.async_block_till_done()
    assert entry.options["installation"]["normal_variant"] == "zero_export_ct"
    await ws.send_json_auto_id(
        {"type": "voltems/settings/installation", "normal_variant": "selling_first"}
    )
    assert (await ws.receive_json())["success"] is False


async def test_heating_sources_are_offered_and_stored(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-133: outdoor sensors with statistics and weather entities; the choice is validated."""
    entry = await async_setup_voltems(hass, sunsynk_device)
    hass.states.async_set(
        "sensor.ariston_outside_temp",
        "3.0",
        {"device_class": "temperature", "state_class": "measurement", "friendly_name": "Outside"},
    )
    hass.states.async_set(
        "sensor.living_room", "21", {"device_class": "temperature"}
    )  # no statistics: not offered
    hass.states.async_set("weather.dom", "cloudy", {"temperature": 3.6, "friendly_name": "Dom"})
    ws = await hass_ws_client(hass)
    offered = await call(ws, "temperature_candidates")
    measure = [c["entity_id"] for c in offered["measure"]]
    assert measure[:2] == ["sensor.ariston_outside_temp", "weather.dom"]
    assert "sensor.living_room" not in measure
    # Open-Meteo is opt-in: last on both lists, never suggested (D-133).
    assert [c["entity_id"] for c in offered["forecast"]] == ["weather.dom", "open_meteo"]
    assert measure[-1] == "open_meteo"
    assert offered["suggested"] == {
        "measure": "sensor.ariston_outside_temp",
        "forecast": "weather.dom",
    }

    refused = await call(ws, "heating", electric=True)
    assert refused == {"saved": False, "errors": {"measure": "temperature_source_required"}}
    saved = await call(
        ws,
        "heating",
        electric=True,
        measure="sensor.ariston_outside_temp",
        forecast="weather.dom",
    )
    assert saved["saved"] is True
    await hass.async_block_till_done()
    assert entry.options[OPT_HEATING] == {
        "electric": True,
        "measure": "sensor.ariston_outside_temp",
        "forecast": "weather.dom",
    }
    fetched: list[tuple[float, float]] = []

    async def _fetch(_session: object, lat: float, lon: float) -> dict[Any, float]:
        fetched.append((lat, lon))
        return {}

    monkeypatch.setattr(temperature_service, "async_fetch", _fetch)
    with_open_meteo = await call(
        ws, "heating", electric=True, measure="open_meteo", forecast="open_meteo"
    )
    assert with_open_meteo["saved"] is True
    await hass.async_block_till_done()
    view = await call(ws, "get")
    assert view["heating"]["electric"] is True
