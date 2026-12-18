"""Preset parsing and validation."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from custom_components.voltems.adapter.fields import Polarity, catalog
from custom_components.voltems.adapter.preset import (
    PresetError,
    available_presets,
    load_preset,
    parse_preset,
)


def _minimal(**fields: Any) -> dict[str, Any]:
    return {
        "id": "t",
        "source": {"platform": "mqtt"},
        "capabilities": {"tou_slots": 2, "time_step_min": 15},
        "fields": fields,
    }


@pytest.mark.parametrize("preset_id", available_presets())
def test_shipped_presets_parse(preset_id: str) -> None:
    preset = load_preset(preset_id)
    assert preset.id == preset_id


def test_shipped_presets_include_sunsynk_and_custom() -> None:
    assert {"sunsynk_kellerza", "custom"} <= set(available_presets())


def test_sunsynk_covers_whole_catalog() -> None:
    preset = load_preset("sunsynk_kellerza")
    assert set(preset.sources) == set(catalog(preset.capabilities.tou_slots))
    assert preset.sources["battery_power"].polarity is Polarity.POSITIVE_IS_DISCHARGE
    assert preset.sources["grid_power"].polarity is Polarity.POSITIVE_IS_IMPORT
    assert preset.sources["prog6_time"].key == "prog6_time"
    assert preset.capabilities.time_window_constrained is True


def test_slot_templates_expand_per_slot() -> None:
    preset = parse_preset(_minimal(**{"prog{n}_power": {"key": "p{n}"}}))
    assert {k: v.key for k, v in preset.sources.items()} == {
        "prog1_power": "p1",
        "prog2_power": "p2",
    }


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"no_such_field": {"key": "x"}}, "Unknown field"),
        ({"battery_power": {"key": "x"}}, "polarity is required"),
        ({"battery_power": {"key": "x", "polarity": "positive_is_import"}}, "not allowed"),
        ({"work_mode": {"key": "x", "values": {"selling_first": "A"}}}, "values do not fit"),
        ({"battery_soc": {"entity": "x"}}, "bad source"),
    ],
)
def test_invalid_fields_are_rejected(fields: dict[str, Any], message: str) -> None:
    with pytest.raises(PresetError, match=message):
        parse_preset(_minimal(**fields))


def test_invalid_capabilities_are_rejected() -> None:
    data = _minimal()
    bad = copy.deepcopy(data)
    bad["capabilities"]["time_step_min"] = 7
    with pytest.raises(PresetError):
        parse_preset(bad)
    bad = copy.deepcopy(data)
    bad["capabilities"]["foo"] = 1
    with pytest.raises(PresetError):
        parse_preset(bad)


def test_unknown_preset_id() -> None:
    with pytest.raises(PresetError):
        load_preset("../manifest")
