"""AUTO settings and the planner limits derived from them (pure, D-148)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.voltems.planner.auto_settings import AutoSettings, planner_settings
from custom_components.voltems.planner.model import Installation, Limits, WorkMode
from custom_components.voltems.planner.settings import default_profiles
from custom_components.voltems.planner.strategies import ArbitrageMode, Strategy
from custom_components.voltems.setup_logic import BatterySettings

BATTERY = BatterySettings(capacity_kwh=30, reserve_soc=20, wear_cost_pln_kwh=0.06)
LIMITS = Limits(soc_min=15, charge_current_max_a=240, grid_charge_current_max_a=185)
PROFILES = default_profiles(
    {
        "battery_max_charge_current": 180.0,
        "battery_max_discharge_current": 180.0,
        "grid_charge_battery_current": 100.0,
        "export_limit_power": 7500.0,
    },
    reserve_soc=20,
    limits=LIMITS,
)


def test_arbitrage_switch_migrates_to_the_single_window() -> None:
    # Options saved before D-088 keep the on/off switch: on becomes the single window.
    assert AutoSettings.from_dict({"arbitrage": True}).arbitrage == "single"
    assert AutoSettings.from_dict({"arbitrage": False}).arbitrage == "off"
    assert AutoSettings.from_dict({"arbitrage": "full"}).to_dict()["arbitrage"] == ("full")
    with pytest.raises(ValueError):  # noqa: PT011
        AutoSettings.from_dict({"arbitrage": "yolo"})


def test_storm_settings_are_validated() -> None:
    # D-146: options saved before the storm reserve load with it off.
    assert AutoSettings.from_dict({"strategy": "balanced"}).storm_entity is None
    loaded = AutoSettings.from_dict(
        {"storm_entity": "binary_sensor.imgw_burze", "storm_reserve_soc": 60}
    )
    assert (loaded.storm_entity, loaded.storm_reserve_soc) == ("binary_sensor.imgw_burze", 60)
    for bad in ({"storm_entity": "sensor.x"}, {"storm_reserve_soc": 101}, {"storm_entity": 3}):
        with pytest.raises(ValueError):  # noqa: PT011
            AutoSettings.from_dict(bad)


def test_planner_limits_come_from_the_profiles_and_the_battery() -> None:
    auto = AutoSettings(strategy=Strategy.BALANCED, arbitrage=ArbitrageMode.FULL)
    settings = planner_settings(
        auto,
        battery=BATTERY,
        profiles=PROFILES,
        installation=Installation(WorkMode.ZERO_EXPORT_LOAD, 8000),
        soc_min=15,
        voltage=51.2,
    )
    assert (settings.strategy, settings.arbitrage) == (Strategy.BALANCED, ArbitrageMode.FULL)
    assert (settings.capacity_kwh, settings.reserve_soc, settings.soc_min) == (30, 20, 15)
    assert settings.wear_pln_kwh == pytest.approx(0.06)
    assert settings.max_charge_kw == pytest.approx(180 * 51.2 / 1000)
    assert settings.max_discharge_kw == pytest.approx(8.0)  # capped by the slot power
    assert settings.slot_power_w == 8000  # the replay caps each hour's discharge (D-154)
    assert settings.max_grid_charge_kw == pytest.approx(100 * 51.2 / 1000)
    assert settings.max_export_kw == pytest.approx(7.5)
    # 20.12 (Filip): the DP weighs every sale; the Sell profile's threshold is Manual's.
    assert PROFILES.sell.min_sell_price
    assert settings.min_sell_price == 0.0
    # ... unless AUTO is told to keep it too (D-165).
    keeping = planner_settings(
        replace(auto, sell_threshold=True),
        battery=BATTERY,
        profiles=PROFILES,
        installation=Installation(WorkMode.ZERO_EXPORT_LOAD, 8000),
        soc_min=15,
        voltage=51.2,
    )
    assert keeping.min_sell_price == pytest.approx(PROFILES.sell.min_sell_price)


def test_sell_threshold_choice_round_trips_and_defaults_off() -> None:
    assert AutoSettings().sell_threshold is False
    assert AutoSettings.from_dict({"strategy": "max_profit"}).sell_threshold is False
    on = AutoSettings(sell_threshold=True)
    assert AutoSettings.from_dict(on.to_dict()) == on
    with pytest.raises(TypeError):
        AutoSettings.from_dict({"sell_threshold": "yes"})


def test_unknown_voltage_falls_back_to_nominal_and_no_installation_means_no_cap() -> None:
    settings = planner_settings(
        AutoSettings(),
        battery=BATTERY,
        profiles=replace(PROFILES, normal=replace(PROFILES.normal, discharge_current_a=200.0)),
        installation=None,
        soc_min=15,
        voltage=None,
    )
    assert settings.voltage_v == pytest.approx(51.2)
    assert settings.max_discharge_kw == pytest.approx(200 * 51.2 / 1000)
    assert settings.slot_power_w is None


def test_each_action_plans_with_its_own_profiles_limits() -> None:
    # D-156: a sale exports what the Sell profile allows, not the larger of Sell and Normal.
    profiles = replace(
        PROFILES,
        normal=replace(PROFILES.normal, export_limit_w=7500),
        charge=replace(PROFILES.charge, charge_current_a=50.0, discharge_current_a=60.0),
        sell=replace(PROFILES.sell, export_limit_w=3000, discharge_current_a=100.0),
    )
    settings = planner_settings(
        AutoSettings(),
        battery=BATTERY,
        profiles=profiles,
        installation=Installation(WorkMode.ZERO_EXPORT_LOAD, 8000),
        soc_min=15,
        voltage=50.0,
    )
    assert settings.max_export_kw == pytest.approx(7.5)  # Normal: PV export in normal work
    assert settings.sell_limits is not None
    assert settings.sell_limits.export_kw == pytest.approx(3.0)
    assert settings.sell_limits.discharge_kw == pytest.approx(5.0)
    assert settings.charge_limits is not None
    assert settings.charge_limits.charge_kw == pytest.approx(2.5)
    assert settings.charge_limits.discharge_kw == pytest.approx(3.0)
