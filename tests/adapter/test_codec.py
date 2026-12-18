"""One canonical value per field, whatever the source domain (D-158)."""

from __future__ import annotations

import pytest

from custom_components.voltems.adapter.codec import (
    CodecError,
    decode,
    encode,
    source_text,
    time_state,
    values_fit,
)
from custom_components.voltems.adapter.fields import FieldDef, catalog

DEFS = catalog(6)
CHARGE = DEFS["prog1_charge"]
TIME = DEFS["prog1_time"]
TIMER = DEFS["use_timer"]
EXPORT = DEFS["solar_export"]
MODE = DEFS["work_mode"]
LIMIT = DEFS["export_limit_power"]
SELL = DEFS["prog1_sell"]

SUNSYNK_CHARGE = {
    "none": "No Grid or Gen",
    "grid": "Allow Grid",
    "gen": "Allow Gen",
    "grid_gen": "Allow Grid & Gen",
}
SWITCH_CHARGE = {"grid": "on", "none": "off"}
WEEK = {"on": "Week", "off": "Disabled"}


@pytest.mark.parametrize(
    ("definition", "domain", "values", "fits"),
    [
        (CHARGE, "select", SUNSYNK_CHARGE, True),
        (CHARGE, "select", {"grid": "Allow Grid"}, False),  # every key needed on a select
        (CHARGE, "switch", SWITCH_CHARGE, True),
        (CHARGE, "switch", {"grid": "on", "gen": "off"}, True),
        (CHARGE, "switch", {"grid": "on", "none": "on"}, False),  # one key per state
        (CHARGE, "switch", {"grid": "on"}, False),
        (CHARGE, "number", None, False),  # not an accepted domain
        (TIMER, "switch", None, True),
        (TIMER, "switch", WEEK, False),  # a bool on a switch has no map
        (TIMER, "select", WEEK, True),
        (TIMER, "select", None, False),
        (TIME, "select", None, True),
        (TIME, "time", None, True),
        (TIME, "time", {"x": "y"}, False),
        (MODE, "switch", None, False),
        (LIMIT, "number", None, True),
        (SELL, "switch", None, True),
        (SELL, "select", None, False),
    ],
)
def test_values_fit(
    definition: FieldDef, domain: str, values: dict[str, str] | None, *, fits: bool
) -> None:
    assert values_fit(definition, domain, values) is fits


def test_time_from_select_option_and_time_entity() -> None:
    assert decode(TIME, "select.deye_prog1_time", None, "5:30") == "5:30"
    assert decode(TIME, "time.inverter_program_1_time", None, "05:30:00") == "5:30"
    assert decode(TIME, "time.inverter_program_1_time", None, "05:30:15") is None
    assert decode(TIME, "time.inverter_program_1_time", None, "unknown") is None
    assert encode(TIME, "time.inverter_program_1_time", None, "5:30") == "05:30:00"
    assert encode(TIME, "select.deye_prog1_time", None, "5:30") == "5:30"
    assert time_state(0) == "00:00:00"


def test_charge_on_a_switch_holds_only_two_values() -> None:
    entity = "switch.deye_inverter_time_of_use_1_grid_charge"
    assert decode(CHARGE, entity, SWITCH_CHARGE, "on") == "grid"
    assert decode(CHARGE, entity, SWITCH_CHARGE, "off") == "none"
    assert encode(CHARGE, entity, SWITCH_CHARGE, "grid") is True
    assert encode(CHARGE, entity, SWITCH_CHARGE, "none") is False
    with pytest.raises(CodecError):
        encode(CHARGE, entity, SWITCH_CHARGE, "gen")  # never guessed


def test_bool_on_a_select_and_on_a_switch() -> None:
    select = "select.inverter_time_of_use"
    assert decode(TIMER, select, WEEK, "Week") is True
    assert decode(TIMER, select, WEEK, "Disabled") is False
    # A day mask that is not the whole week is not "on": the plan runs every day.
    assert decode(TIMER, select, WEEK, "Weekdays") is None
    assert encode(TIMER, select, WEEK, True) == "Week"
    assert decode(EXPORT, "switch.deye_solar_export", None, "on") is True
    assert encode(EXPORT, "switch.deye_solar_export", None, False) is False
    with pytest.raises(CodecError):
        encode(EXPORT, "switch.deye_solar_export", None, "on")
    with pytest.raises(CodecError):  # a bool on a select needs its value map
        encode(TIMER, select, None, True)
    assert decode(TIMER, select, None, "Week") is None


def test_choice_number_and_unknown_states() -> None:
    values = {
        "selling_first": "Export First",
        "zero_export_load": "Zero Export To Load",
        "zero_export_ct": "Zero Export To CT",
    }
    mode = "select.inverter_work_mode"
    assert decode(MODE, mode, values, "Zero Export To CT") == "zero_export_ct"
    assert decode(MODE, mode, values, "Other") is None
    assert encode(MODE, mode, values, "selling_first") == "Export First"
    assert decode(LIMIT, "number.x", None, "7500") == 7500.0
    assert decode(LIMIT, "number.x", None, "nan") is None
    assert decode(LIMIT, "number.x", None, "unavailable") is None
    with pytest.raises(CodecError):
        encode(LIMIT, "number.x", None, True)


def test_source_text_is_what_ha_shows() -> None:
    assert source_text(True) == "on"
    assert source_text(7500.0) == "7500"
    assert source_text(12.5) == "12.5"
    assert source_text("05:30:00") == "05:30:00"
