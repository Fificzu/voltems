"""Forecast in the panel API and the PV forecast sensors (real Solcast response of 5.11.2026)."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.voltems.const import OPT_SOLCAST
from custom_components.voltems.data.solcast import Estimate, parse_forecasts

from .conftest import async_setup_voltems

NOW = datetime(2026, 11, 5, 11, 5, tzinfo=UTC)
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "solcast" / "forecasts_2026-11-05.json"
SOLCAST: dict[str, Any] = {
    OPT_SOLCAST: {
        "api_key": "test-key",
        "sites": [{"resource_id": "03a2-cacd-3385-227d", "name": "Dom", "capacity_kw": 12}],
        "daily_budget": 4,
    }
}


@pytest.fixture
async def solcast_live(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> list[int]:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    freezer.move_to(NOW)
    calls: list[int] = []

    async def _fetch(_session: object, _key: str, _site: str) -> dict[datetime, Estimate]:
        calls.append(1)
        return parse_forecasts(json.loads(FIXTURE.read_text())["forecasts"])

    monkeypatch.setattr(
        "custom_components.voltems.data.solcast_source.async_fetch_forecasts", _fetch
    )
    return calls


async def test_forecast_get(
    solcast_live: list[int],
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    sunsynk_device: str,
) -> None:
    await async_setup_voltems(hass, sunsynk_device, extra_options=SOLCAST)
    await hass.async_block_till_done()
    assert solcast_live == [1]  # first configuration: one request

    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "voltems/forecast/get", "day": "tomorrow"})
    result = (await client.receive_json())["result"]
    assert result["day"] == "2026-11-06"
    assert result["solcast"]["status"] == "ok"
    assert result["solcast"]["used_today"] == 1
    assert result["solcast"]["daily_budget"] == 4
    assert result["summary"]["pv_complete"] is True
    assert result["summary"]["pv_p50"] > 0
    assert len(result["rows"]) == 24
    assert result["consumption"]["learning"] is True  # no recorder history in tests

    await client.send_json_auto_id({"type": "voltems/forecast/get"})
    today = (await client.receive_json())["result"]
    # Morning periods were never fetched (first configuration at noon): unknown, not 0.
    assert today["summary"]["pv_complete"] is False
    assert today["rows"][0]["pv_p50"] is None


async def test_pv_forecast_sensors(
    hass: HomeAssistant, sunsynk_device: str, solcast_live: list[int]
) -> None:
    await async_setup_voltems(hass, sunsynk_device, extra_options=SOLCAST)
    await hass.async_block_till_done()
    tomorrow = hass.states.get("sensor.voltems_pv_forecast_tomorrow")
    today = hass.states.get("sensor.voltems_pv_forecast_today")
    assert tomorrow is not None
    assert today is not None
    assert float(tomorrow.state) > 0
    assert tomorrow.attributes["p10"] <= float(tomorrow.state) <= tomorrow.attributes["p90"]
    assert tomorrow.attributes["unit_of_measurement"] == "kWh"
    # First configuration at noon: the morning is unknown, the total covers known hours only.
    assert today.attributes["complete"] is False
    assert float(today.state) > 0
    assert tomorrow.attributes["complete"] is True


async def test_without_solcast_forecast_sensors_are_unavailable(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    await async_setup_voltems(hass, sunsynk_device)
    state = hass.states.get("sensor.voltems_pv_forecast_tomorrow")
    assert state is not None
    assert state.state == "unavailable"
