"""Mode profiles, installation settings, draft rebuilt from the inverter, instruction."""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.voltems.planner.compiler import compile_runtime
from custom_components.voltems.planner.instruction import control_differences, runtime_plan
from custom_components.voltems.planner.model import (
    DaySchedule,
    Installation,
    Limits,
    Mode,
    PvExport,
    SlotCharge,
    ToUProgram,
    WorkMode,
    hour_from_dict,
    hour_to_dict,
    program_from_list,
    program_to_list,
)
from custom_components.voltems.planner.settings import (
    InstallationSettings,
    Profiles,
    default_profiles,
    flat_schedule,
    schedule_from_program,
    unreadable_profile_values,
)

from .test_compiler import REF_PHYSICAL

CONTROLS: dict[str, str | float | bool | None] = {
    "battery_max_charge_current": 180.0,
    "battery_max_discharge_current": 180.0,
    "grid_charge_battery_current": 100.0,
    "export_limit_power": 7500.0,
    "work_mode": "zero_export_load",
    "solar_export": False,
    "grid_charge_enabled": True,
}
LIMITS = Limits(soc_min=15, charge_current_max_a=240, grid_charge_current_max_a=185)
PROFILES = default_profiles(CONTROLS, reserve_soc=20, limits=LIMITS)
INSTALL = Installation(WorkMode.ZERO_EXPORT_LOAD, 8000)


def test_default_profiles_follow_the_inverter_and_agreed_thresholds() -> None:
    normal, charge, sell = PROFILES.normal, PROFILES.charge, PROFILES.sell
    assert (normal.mode, normal.tou_soc, normal.min_sell_price) == (Mode.NORMAL, 20, 0.20)
    assert (normal.charge_current_a, normal.discharge_current_a) == (180.0, 180.0)
    assert normal.export_limit_w == 7500
    assert (charge.tou_soc, charge.grid_charge, charge.grid_charge_current_a) == (100, True, 100.0)
    assert (sell.min_sell_price, sell.sell_stop_soc, sell.tou_soc) == (1.10, 50, 20)


def test_default_profiles_fall_back_to_entity_maxima() -> None:
    profiles = default_profiles({"solar_export": None}, reserve_soc=10, limits=LIMITS)
    assert profiles.normal.charge_current_a == 240
    assert profiles.normal.discharge_current_a == 0.0  # unknown maximum
    assert profiles.normal.tou_soc == 15  # reserve below the inverter minimum


def test_unreadable_profile_values_name_what_the_fallback_would_guess() -> None:
    assert unreadable_profile_values(CONTROLS) == ()
    controls = {**CONTROLS, "battery_max_charge_current": None, "export_limit_power": True}
    assert unreadable_profile_values(controls) == (
        "battery_max_charge_current",
        "export_limit_power",
    )


def test_profiles_round_trip_and_reject_wrong_mode() -> None:
    assert Profiles.from_dict(PROFILES.to_dict()) == PROFILES
    data = PROFILES.to_dict()
    data["sell"] = data["normal"]
    with pytest.raises(ValueError, match="sell"):
        Profiles.from_dict(data)
    assert hour_from_dict(hour_to_dict(PROFILES.sell)) == PROFILES.sell
    with pytest.raises(TypeError):
        hour_from_dict({**hour_to_dict(PROFILES.charge), "grid_charge": "yes"})
    assert program_from_list(program_to_list(REF_PHYSICAL)) == REF_PHYSICAL


def test_installation_resolve() -> None:
    assert InstallationSettings().resolve(REF_PHYSICAL) == (None, ["normal_variant_missing"])
    settings = InstallationSettings(WorkMode.ZERO_EXPORT_LOAD)
    assert settings.resolve(REF_PHYSICAL) == (INSTALL, [])
    assert settings.resolve(None) == (None, ["slot_power_unknown"])
    mixed = ToUProgram((replace(REF_PHYSICAL.slots[0], power_w=5000), *REF_PHYSICAL.slots[1:]))
    assert settings.resolve(mixed) == (None, ["slot_power_unknown"])
    fixed = InstallationSettings(WorkMode.ZERO_EXPORT_CT, 6000)
    assert fixed.resolve(None) == (Installation(WorkMode.ZERO_EXPORT_CT, 6000), [])
    assert InstallationSettings.from_dict(fixed.to_dict()) == fixed
    assert InstallationSettings.from_dict(None) == InstallationSettings()
    with pytest.raises(ValueError, match="selling_first"):
        InstallationSettings.from_dict({"normal_variant": "selling_first"})


def test_draft_from_the_physical_program() -> None:
    draft = schedule_from_program(REF_PHYSICAL, PROFILES)
    modes = [h.mode for h in draft.hours]
    assert modes[:6] == [Mode.CHARGE] * 6
    assert modes[6:21] == [Mode.NORMAL] * 15
    assert modes[21:] == [Mode.CHARGE] * 3
    assert {h.tou_soc for h in draft.hours[6:21]} == {20}
    assert flat_schedule(PROFILES).hours == (PROFILES.normal,) * 24


def test_runtime_plan_for_a_sell_hour() -> None:
    hours = list(schedule_from_program(REF_PHYSICAL, PROFILES).hours)
    hours[17] = PROFILES.sell
    hours[12] = replace(PROFILES.normal, pv_export=PvExport.NEVER)
    schedule = DaySchedule(tuple(hours))
    prices: list[float | None] = [1.5] * 24
    plan = runtime_plan(
        schedule, compile_runtime(schedule, installation=INSTALL, sell_prices=prices)
    )
    assert plan.constant == {
        "export_limit_power": 7500.0,
        "battery_max_charge_current": 180.0,
        "battery_max_discharge_current": 180.0,
        "grid_charge_enabled": True,
        "grid_charge_battery_current": 100.0,
    }
    assert plan.initial == {"solar_export": True, "work_mode": "zero_export_load"}
    assert plan.changes == {
        12: {"solar_export": False},
        13: {"solar_export": True},
        17: {"work_mode": "selling_first"},
        18: {"work_mode": "zero_export_load"},
    }
    assert plan.sell_stops == {17: 50}
    assert 12 not in plan.price_based_hours
    assert 17 in plan.price_based_hours
    diffs = control_differences(plan, CONTROLS)
    assert diffs == {}
    assert control_differences(plan, {**CONTROLS, "export_limit_power": 6000.0}) == {
        "export_limit_power": {"expected": 7500.0, "actual": 6000.0}
    }


def test_flat_constant_plan_has_no_changes() -> None:
    schedule = flat_schedule(PROFILES)
    plan = runtime_plan(
        schedule, compile_runtime(schedule, installation=INSTALL, sell_prices=[None] * 24)
    )
    assert plan.changes == {}
    assert plan.constant["solar_export"] is False  # unknown prices: fail-closed
    assert plan.constant["work_mode"] == "zero_export_load"
    assert "grid_charge_battery_current" not in plan.constant  # irrelevant all day
    assert plan.to_dict()["changes"] == []
    assert SlotCharge.NONE.value == "none"
