"""Pure wizard logic: battery validation, wear cost, form <-> mapping."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from custom_components.voltems.adapter.fields import catalog
from custom_components.voltems.adapter.mapping import (
    DeviceIds,
    FieldMapping,
    FieldStatus,
    auto_map,
    validate,
)
from custom_components.voltems.adapter.preset import load_preset
from custom_components.voltems.setup_logic import (
    BatterySettings,
    lacks_preset_values,
    mapping_from_form,
    mapping_to_form,
    parse_battery,
    read_error,
    wear_cost,
)

from .conftest import SERIAL, SunsynkDevice

_OK: dict[str, Any] = {"capacity_kwh": 31, "reserve_soc": 20, "price_pln": 1}


def test_wear_cost_matches_the_reference_example() -> None:
    # 11 000 zł / (31 kWh * 6000 cycles) ≈ 0.06 zł/kWh (docs/04-planner.md)
    assert wear_cost(11000, 31, 6000) == pytest.approx(0.0591)


@pytest.mark.parametrize(
    ("form", "errors"),
    [
        (
            {"capacity_kwh": 0, "reserve_soc": 20, "price_pln": 1},
            {"capacity_kwh": "invalid_capacity"},
        ),
        (
            {"capacity_kwh": 31, "reserve_soc": 14, "price_pln": 1},
            {"reserve_soc": "reserve_below_min"},
        ),
        (
            {"capacity_kwh": 31, "reserve_soc": 20, "price_pln": 1, "cycles": 50},
            {"cycles": "invalid_cycles"},
        ),
        ({"capacity_kwh": 31, "reserve_soc": 20}, {"base": "wear_required"}),
        (
            {"capacity_kwh": 31, "reserve_soc": 20, "price_pln": 1, "sell_margin_pln_kwh": -0.1},
            {"sell_margin_pln_kwh": "invalid_sell_margin"},
        ),
        (
            {"capacity_kwh": 31, "reserve_soc": 20, "price_pln": 1, "sell_margin_pln_kwh": 5.5},
            {"sell_margin_pln_kwh": "invalid_sell_margin"},
        ),
    ],
)
def test_parse_battery_errors(form: dict[str, Any], errors: dict[str, str]) -> None:
    settings, got = parse_battery(form, soc_min=15)
    assert settings is None
    assert got == errors


def test_parse_battery_ok_and_roundtrip() -> None:
    settings, errors = parse_battery(
        {"capacity_kwh": 31, "reserve_soc": 20, "price_pln": 11000, "cycles": 6000}, soc_min=15
    )
    assert errors == {}
    assert settings is not None
    assert BatterySettings.from_dict(settings.to_dict()) == settings


FORM = {"capacity_kwh": 31, "reserve_soc": 20, "price_pln": 11000, "cycles": 6000}


def test_sell_margin_defaults_and_survives_the_ha_wizard() -> None:
    """D-130: 0.30 by default; the HA wizard has no such field and keeps the stored one."""
    settings, _ = parse_battery(FORM, soc_min=15)
    assert settings is not None
    assert settings.sell_margin_pln_kwh == 0.30
    custom = replace(settings, sell_margin_pln_kwh=0.5)
    kept, _ = parse_battery(FORM, soc_min=15, current=custom)
    assert kept is not None
    assert kept.sell_margin_pln_kwh == 0.5
    edited, _ = parse_battery({**FORM, "sell_margin_pln_kwh": 0.15}, soc_min=15, current=custom)
    assert edited is not None
    assert edited.sell_margin_pln_kwh == 0.15
    # Stored before D-130 (no key): the default.
    old = {k: v for k, v in settings.to_dict().items() if k != "sell_margin_pln_kwh"}
    assert BatterySettings.from_dict(old).sell_margin_pln_kwh == 0.30


def test_zero_manual_wear_cost_is_allowed() -> None:
    settings, _ = parse_battery(
        {"capacity_kwh": 31, "reserve_soc": 20, "wear_cost_pln_kwh": 0}, soc_min=15
    )
    assert settings is not None
    assert settings.wear_cost_pln_kwh == 0


def test_form_roundtrip_keeps_mapping(sunsynk: SunsynkDevice) -> None:
    preset = load_preset("sunsynk_kellerza")
    mapping = auto_map(preset, DeviceIds(serial=SERIAL), sunsynk.entities, "dev1")
    assert mapping_from_form(preset, mapping, mapping_to_form(mapping)) == mapping


def test_cleared_selector_unmaps_field(sunsynk: SunsynkDevice) -> None:
    preset = load_preset("sunsynk_kellerza")
    mapping = auto_map(preset, DeviceIds(serial=SERIAL), sunsynk.entities)
    form = mapping_to_form(mapping)
    del form["control"]["priority_load"]
    assert "priority_load" not in mapping_from_form(preset, mapping, form).fields


def test_read_error_distinguishes_unavailable_from_bad_mapping(sunsynk: SunsynkDevice) -> None:
    mapping = auto_map(load_preset("sunsynk_kellerza"), DeviceIds(serial=SERIAL), sunsynk.entities)
    sunsynk.set_state("sensor.deye_battery_soc", "unknown")
    assert read_error(mapping, validate(mapping, sunsynk.lookup)) == "read_fields_unavailable"

    bad = replace(
        mapping, fields={**mapping.fields, "load_power": FieldMapping("number.deye_prog1_power")}
    )
    statuses = validate(bad, sunsynk.lookup)
    assert statuses["load_power"] is FieldStatus.WRONG_DOMAIN
    assert read_error(bad, statuses) == "read_fields_invalid"


@pytest.mark.parametrize(
    ("name", "entity_id", "status", "expected"),
    [
        # Choice fields need a value map whatever the domain: only a preset has one.
        ("work_mode", "select.deye_work_mode", FieldStatus.UNKNOWN_OPTIONS, True),
        ("prog1_charge", "select.deye_prog1_charge", FieldStatus.UNKNOWN_OPTIONS, True),
        ("prog1_charge", "switch.deye_tou_1_grid_charge", FieldStatus.UNKNOWN_OPTIONS, True),
        ("use_timer", "select.deye_use_timer", FieldStatus.UNKNOWN_OPTIONS, True),
        # A bool on a switch needs no map: its unknown options are a real problem.
        ("use_timer", "switch.deye_use_timer", FieldStatus.UNKNOWN_OPTIONS, False),
        # Time windows that do not fit are a real problem too.
        ("prog1_time", "select.deye_prog1_time", FieldStatus.UNKNOWN_OPTIONS, False),
        ("prog1_charge", "select.deye_prog1_charge", FieldStatus.UNAVAILABLE, False),
    ],
)
def test_lacks_preset_values(
    name: str, entity_id: str, status: FieldStatus, expected: bool
) -> None:
    definition = catalog(6)[name]
    assert lacks_preset_values(definition, FieldMapping(entity_id), status) is expected


def test_a_preset_value_map_is_not_lacking() -> None:
    definition = catalog(6)["prog1_charge"]
    mapped = FieldMapping("switch.deye_tou_1_grid_charge", values={"grid": "on", "none": "off"})
    assert not lacks_preset_values(definition, mapped, FieldStatus.UNKNOWN_OPTIONS)
    assert not lacks_preset_values(definition, None, FieldStatus.MISSING)


def test_deposit_value_by_season_or_by_hand() -> None:
    """D-131: auto by default; a typed value when the box is cleared; the HA wizard keeps it."""
    settings, _ = parse_battery(FORM, soc_min=15)
    assert settings is not None
    assert settings.deposit_auto
    assert settings.deposit_on(date(2026, 11, 23)) == 0.8
    assert settings.deposit_on(date(2027, 6, 1)) == 0.6
    manual, _ = parse_battery({**FORM, "deposit_auto": False, "deposit_value": 0.5}, soc_min=15)
    assert manual is not None
    assert manual.deposit_on(date(2027, 6, 1)) == 0.5
    kept, _ = parse_battery(FORM, soc_min=15, current=manual)
    assert kept is not None
    assert not kept.deposit_auto
    assert kept.deposit_value == 0.5
    _, errors = parse_battery({**FORM, "deposit_value": 1.2}, soc_min=15)
    assert errors == {"deposit_value": "invalid_deposit_value"}
