"""Prices in the panel API and the price sensors (Enea G12w on 5.11.2026)."""

from __future__ import annotations

from datetime import UTC, date, datetime
import json
from pathlib import Path
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems.const import DOMAIN, OPT_SELL, OPT_TARIFF
from custom_components.voltems.data.rce import parse_records

from .conftest import async_setup_voltems

TODAY = date(2026, 11, 5)
NOW = datetime(2026, 11, 5, 9, 30, tzinfo=UTC)  # 10:30 local, weekday peak
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "rce" / "2026-11-05.json"
TARIFF: dict[str, Any] = {
    OPT_TARIFF: {
        "osd": "enea",
        "tariff": "G12w",
        "seller": "enea",
        "product": "enea_g12w_2026",
        "meter_clock": "local",
    },
    OPT_SELL: {"multiplier": 1.23, "negative_as_zero": True},
}


@pytest.fixture
async def rce_today(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    freezer.move_to(NOW)
    quarters = parse_records(json.loads(FIXTURE.read_text())["value"])

    async def _fetch(_session: object, day: date) -> dict[datetime, float]:
        return quarters if day == TODAY else {}

    monkeypatch.setattr("custom_components.voltems.data.rce_source.async_fetch_day", _fetch)


@pytest.mark.usefixtures("rce_today")
async def test_prices_get_returns_rows_with_components(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    await async_setup_voltems(hass, sunsynk_device, extra_options=TARIFF)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "voltems/prices/get"})
    result = (await client.receive_json())["result"]

    assert result["day"] == "2026-11-05"
    assert result["rce_complete"] is True
    assert result["tariff"]["tariff"] == "G12w"
    assert result["tariff"]["verified"] is True
    assert result["sell"] == {"multiplier": 1.23, "negative_as_zero": True}
    rows = result["rows"]
    assert len(rows) == 24
    ten = rows[10]  # 10:00 local
    assert ten["start"] == "2026-11-05T09:00:00+00:00"
    assert ten["zone"] == "peak"
    assert round(ten["buy_final_pln_kwh"], 4) == 1.1937
    assert [c["id"] for c in ten["buy_components"]] == [
        "energy",
        "excise",
        "network",
        "quality",
        "oze",
        "cogeneration",
    ]
    assert ten["complete"] is True


@pytest.mark.usefixtures("rce_today")
async def test_tomorrow_without_rce_has_buy_only(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    await async_setup_voltems(hass, sunsynk_device, extra_options=TARIFF)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "voltems/prices/get", "day": "tomorrow"})
    result = (await client.receive_json())["result"]
    assert result["rce_complete"] is False
    assert all(r["sell_final_pln_kwh"] is None for r in result["rows"])
    assert all(r["buy_final_pln_kwh"] is not None for r in result["rows"])
    assert result["rows"][0]["zone"] == "offpeak"  # Friday 00:00


async def test_prices_get_without_entry_is_an_error(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "voltems/prices/get"})
    result = await client.receive_json()
    assert result["success"] is False
    assert result["error"]["code"] == "not_configured"


@pytest.mark.usefixtures("rce_today")
async def test_snapshot_carries_current_prices(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, sunsynk_device: str
) -> None:
    await async_setup_voltems(hass, sunsynk_device, extra_options=TARIFF)
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "voltems/subscribe"})
    await client.receive_json()
    prices = (await client.receive_json())["event"]["prices"]
    assert prices["tariff_configured"] is True
    assert prices["revision"] >= 1
    assert prices["now"]["zone"] == "peak"


@pytest.mark.usefixtures("rce_today")
async def test_price_sensors(hass: HomeAssistant, sunsynk_device: str) -> None:
    await async_setup_voltems(hass, sunsynk_device, extra_options=TARIFF)
    await hass.async_block_till_done()

    buy = hass.states.get("sensor.voltems_buy_price")
    sell = hass.states.get("sensor.voltems_sell_price")
    assert buy is not None
    assert sell is not None
    assert round(float(buy.state), 4) == 1.1937
    assert buy.attributes["zone"] == "peak"
    assert buy.attributes["unit_of_measurement"] == "PLN/kWh"
    # 10:00-11:00 local = UTC 09:00-10:00, quarters ending 09:15..10:00 UTC.
    rce = sell.attributes["rce"]
    assert float(sell.state) == pytest.approx(rce * 1.23)


async def test_sell_price_sensor_unknown_without_rce(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    await async_setup_voltems(hass, sunsynk_device)  # the tariff is set, RCE was never fetched
    buy = hass.states.get("sensor.voltems_buy_price")
    sell = hass.states.get("sensor.voltems_sell_price")
    assert buy is not None
    assert sell is not None
    assert buy.state not in ("unknown", "unavailable")
    assert sell.state == "unknown"
