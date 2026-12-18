"""Today's kWh: inverter daily counters first, recorder statistics as fallback (D-035)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant

from custom_components.voltems.adapter.mapping import DeviceIds, EntitySnapshot
from custom_components.voltems.adapter.preset import load_preset
from custom_components.voltems.ha_adapter import map_device
from custom_components.voltems.today import (
    async_statistics_changes,
    combine,
    day_counter_values,
)

from .conftest import SERIAL, SunsynkDevice

MIDNIGHT = datetime(2026, 11, 4, 23, 0, tzinfo=UTC)  # 00:00 Europe/Warsaw


def _mapping(sunsynk: SunsynkDevice) -> Any:
    from custom_components.voltems.adapter.mapping import auto_map  # noqa: PLC0415

    return auto_map(load_preset("sunsynk_kellerza"), DeviceIds(serial=SERIAL), sunsynk.entities)


def _reported(sunsynk: SunsynkDevice, when: datetime) -> None:
    for entity_id, snap in sunsynk.states.items():
        sunsynk.states[entity_id] = replace(snap, last_reported=when)


def test_daily_counters_are_used_when_reported_today(sunsynk: SunsynkDevice) -> None:
    _reported(sunsynk, MIDNIGHT + timedelta(minutes=30))
    values = day_counter_values(_mapping(sunsynk), sunsynk.lookup, MIDNIGHT)
    assert values == {
        "pv_kwh": 7.3,
        "load_kwh": 15.5,
        "grid_import_kwh": 14.0,
        "grid_export_kwh": 0.0,
        "battery_charge_kwh": 13.3,
        "battery_discharge_kwh": 9.3,
    }


def test_counter_not_reset_yet_is_ignored(sunsynk: SunsynkDevice) -> None:
    """Before the inverter resets it, a daily counter still shows yesterday's total."""
    _reported(sunsynk, MIDNIGHT - timedelta(minutes=3))
    values = day_counter_values(_mapping(sunsynk), sunsynk.lookup, MIDNIGHT)
    assert set(values.values()) == {None}


def test_unavailable_counter_is_ignored(sunsynk: SunsynkDevice) -> None:
    _reported(sunsynk, MIDNIGHT + timedelta(minutes=30))
    sunsynk.states["sensor.deye_day_pv_energy"] = EntitySnapshot(
        "unavailable", {"unit_of_measurement": "kWh"}, MIDNIGHT + timedelta(minutes=30)
    )
    assert day_counter_values(_mapping(sunsynk), sunsynk.lookup, MIDNIGHT)["pv_kwh"] is None


def test_combine_prefers_counters_and_reports_the_source() -> None:
    day = {"pv_kwh": 7.3, "load_kwh": None, "grid_import_kwh": 4.2}
    stats = {"pv_kwh": 9.9, "load_kwh": 1.3, "grid_import_kwh": 5.3, "grid_export_kwh": -1.0}
    summary = combine(MIDNIGHT, day, stats)

    assert summary.pv_kwh == 7.3
    assert summary.grid_import_kwh == 4.2  # the counter wins over statistics
    assert summary.load_kwh == 1.3  # fallback
    assert summary.grid_export_kwh is None  # negative change rejected
    assert summary.source == "mixed"
    assert combine(MIDNIGHT, {"pv_kwh": 1.0}, {}).source == "inverter"
    assert combine(MIDNIGHT, {}, {"pv_kwh": 1.0}).source == "statistics"
    assert combine(MIDNIGHT, {}, {}).source is None
    assert summary.to_dict()["since"] == MIDNIGHT.isoformat()


async def test_statistics_without_recorder(hass: HomeAssistant, sunsynk_device: str) -> None:
    mapping = map_device(hass, load_preset("sunsynk_kellerza"), sunsynk_device)
    assert await async_statistics_changes(hass, mapping, MIDNIGHT, ["pv_kwh"]) == {}


async def test_statistics_query_only_requested_totals_in_kwh(
    hass: HomeAssistant, sunsynk_device: str
) -> None:
    mapping = map_device(hass, load_preset("sunsynk_kellerza"), sunsynk_device)
    calls: list[tuple[str, Any, Any, Any]] = []

    def fake_stat(
        _hass: Any, start: Any, end: Any, statistic_id: str, types: Any, units: Any
    ) -> dict[str, float]:
        calls.append((statistic_id, start, types, units))
        return {"change": 1.5}

    class _Recorder:
        async def async_add_executor_job(self, func: Any) -> Any:
            return func()

    hass.config.components.add("recorder")
    with (
        patch("homeassistant.components.recorder.get_instance", return_value=_Recorder()),
        patch("homeassistant.components.recorder.statistics.statistic_during_period", fake_stat),
    ):
        result = await async_statistics_changes(
            hass, mapping, MIDNIGHT, ["pv_kwh", "grid_import_kwh"]
        )

    assert result == {"pv_kwh": 1.5, "grid_import_kwh": 1.5}
    assert [c[0] for c in calls] == ["sensor.deye_total_pv_energy", "sensor.deye_total_grid_import"]
    assert all(start == MIDNIGHT and units == {"energy": "kWh"} for _, start, _, units in calls)
