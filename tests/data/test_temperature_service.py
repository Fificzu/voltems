"""Outdoor temperature sources and the v3 consumption forecast in the service (D-133)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
import pytest

from custom_components.voltems.data import forecast_service as forecast_module
from custom_components.voltems.data.heating import HeatingSettings
from custom_components.voltems.data.open_meteo import OpenMeteoError, parse_hourly, rounded
from custom_components.voltems.data.temperature_service import (
    TemperatureService,
    forecast_rows,
    hourly_means,
)

from ..conftest import async_setup_voltems

H = timedelta(hours=1)
T0 = datetime(2026, 11, 24, 10, tzinfo=UTC)


def test_open_meteo_rounds_the_location_and_parses_gmt_hours() -> None:
    assert rounded(53.4123, 18.4467) == (53.4, 18.4)
    payload = {
        "hourly": {
            "time": ["2026-11-24T10:00", "2026-11-24T11:00", "2026-11-24T12:00"],
            "temperature_2m": [2.5, None, 3.0],
        }
    }
    assert parse_hourly(payload) == {T0: 2.5, T0 + 2 * H: 3.0}
    with pytest.raises(OpenMeteoError):
        parse_hourly({"error": True, "reason": "bad"})


def test_hourly_means_carry_the_last_value_over_quiet_hours() -> None:
    samples = [(T0 + timedelta(minutes=5), 2.0), (T0 + timedelta(minutes=35), 4.0)]
    means = hourly_means(samples, T0, T0 + 3 * H)
    assert means == {T0: 3.0, T0 + H: 4.0, T0 + 2 * H: 4.0}


def test_weather_forecast_rows() -> None:
    response = {
        "weather.dom": {
            "forecast": [
                {"datetime": "2026-11-24T11:00:00+00:00", "temperature": 3.5},
                {"datetime": "2026-11-24T12:00:00+00:00", "temperature": None},
                {"datetime": "not a date", "temperature": 1.0},
            ]
        }
    }
    assert forecast_rows(response, "weather.dom") == {T0 + H: 3.5}
    assert forecast_rows({}, "weather.dom") == {}


class _Temperature:
    """Stand-in for the service: a constant 2 degC, measured and forecast."""

    def __init__(self, hours: list[datetime]) -> None:
        self.settings = HeatingSettings(True, "sensor.outside", "weather.dom")
        self.active = True
        self.open_meteo_used = False
        self.history = {h: 2.0 for h in hours}
        self.forecast: dict[datetime, float] = {}

    async def async_refresh(self, now: datetime) -> None:
        self.forecast = {now + k * H: 2.0 for k in range(-2, 48)}


async def test_service_runs_v3_with_enough_temperature_days(
    hass: HomeAssistant, sunsynk_device: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hass.config.async_set_time_zone("Europe/Warsaw")
    entry = await async_setup_voltems(hass, sunsynk_device)
    service = entry.runtime_data.forecast
    now = dt_util.utcnow()
    hours = [now.replace(minute=0, second=0, microsecond=0) - k * H for k in range(1, 30 * 24)]
    load = {h: 1.0 for h in hours}

    async def _changes(_hass: Any, _id: str, start: datetime, _end: datetime) -> dict[Any, float]:
        return {h: v for h, v in load.items() if h >= start}

    monkeypatch.setattr(forecast_module, "async_hourly_changes", _changes)
    assert service.model == "v2"
    service.temperature = _Temperature(hours)
    await service.async_refresh_history()
    assert service.model == "v3"
    assert service.temperature_days >= 14
    today = dt_util.as_local(now).date()
    rows, _ = service.day(today)
    assert sum(r.load or 0 for r in rows) == pytest.approx(24.0, rel=0.05)
    assert service.consumption_accuracy == pytest.approx(1.0, abs=0.02)

    # Heating off: back to v2.
    service.temperature = TemperatureService(hass, HeatingSettings())
    await service.async_refresh_history()
    assert service.model == "v2"
