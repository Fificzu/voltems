"""Electric heating and temperature source settings (D-133)."""

from __future__ import annotations

from custom_components.voltems.data.heating import (
    Candidate,
    HeatingSettings,
    rank_measure,
    suggest,
    validate,
)

# A real HA (24.11): outdoor sensors, a weather entity, indoor and device readings.
CANDIDATES = [
    Candidate("sensor.sypialnia_indoor_temperature", "Sypialnia Indoor temperature", 25.0),
    Candidate("sensor.deye_battery_temperature", "Battery temperature", 28.1),
    Candidate("sensor.czujnik_temperatury_temperatura_2", "Czujnik temperatury 2", 3.8),
    Candidate("sensor.ariston_outside_temp", "Ariston Outside temp", 3.0),
    Candidate("weather.dom", "Dom", 3.6),
]


def test_outdoor_first_weather_next_indoor_last() -> None:
    ranked = [c.entity_id for c in rank_measure(CANDIDATES)]
    assert ranked[0] == "sensor.ariston_outside_temp"
    assert ranked[1] == "weather.dom"
    assert ranked[2] == "sensor.czujnik_temperatury_temperatura_2"
    assert ranked[-2:] == ["sensor.deye_battery_temperature", "sensor.sypialnia_indoor_temperature"]


def test_suggestion_never_picks_an_indoor_sensor() -> None:
    measure = rank_measure(CANDIDATES)
    assert suggest(measure, [CANDIDATES[-1]]) == ("sensor.ariston_outside_temp", "weather.dom")
    indoor_only = rank_measure(CANDIDATES[:2])
    assert suggest(indoor_only, []) == (None, None)


def test_settings_roundtrip_and_defaults() -> None:
    assert HeatingSettings.from_dict(None) == HeatingSettings()
    settings = HeatingSettings(True, "sensor.ariston_outside_temp", "weather.dom")
    assert HeatingSettings.from_dict(settings.to_dict()) == settings
    assert HeatingSettings.from_dict({"electric": True, "measure": ""}).measure is None


def test_validation() -> None:
    ids = {c.entity_id for c in CANDIDATES}
    weather = {"weather.dom"}
    ok = HeatingSettings(True, "sensor.ariston_outside_temp", "weather.dom")
    assert validate(ok, ids, weather) == {}
    assert validate(HeatingSettings(), ids, weather) == {}  # no heating: sources optional
    assert validate(HeatingSettings(True), ids, weather) == {
        "measure": "temperature_source_required"
    }
    bad = HeatingSettings(False, "sensor.gone", "sensor.ariston_outside_temp")
    assert validate(bad, ids, weather) == {
        "measure": "temperature_source_invalid",
        "forecast": "temperature_source_invalid",
    }
