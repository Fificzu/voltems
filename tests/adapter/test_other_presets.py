"""Presets for ha-solarman and ESPHome Lewa-Reka (D-158) on synthetic registry snapshots.

The fixtures are built from the integrations' own definitions (item names, units, options), not
captured from a real HA: they prove the unique_id templates and keys, not the inverter's
behaviour. That is why both presets are experimental.
"""

from __future__ import annotations

from datetime import UTC, datetime
import json
from typing import Any

import pytest

from custom_components.voltems.adapter.fields import catalog
from custom_components.voltems.adapter.mapping import (
    DeviceIds,
    EntitySnapshot,
    Features,
    FieldStatus,
    InverterMapping,
    RegistryEntity,
    auto_map,
    features,
    serial_from_identifiers,
    validate,
)
from custom_components.voltems.adapter.preset import load_preset
from custom_components.voltems.adapter.reader import read_state
from custom_components.voltems.adapter.tou import ToUEntities, read_program, sell_active
from custom_components.voltems.planner.model import SlotCharge

from ..conftest import REPO_ROOT

NOW = datetime(2026, 12, 18, 22, 50, tzinfo=UTC)
FIXTURES = {
    "ha_solarman_deye_p3.json": "ha_solarman",
    "ha_solarman_deye_hybrid.json": "ha_solarman",
    "lewa_reka_3p.json": "lewa_reka",
    "lewa_reka_1p.json": "lewa_reka",
}


def _load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (REPO_ROOT / "tests" / "fixtures" / name).read_text(encoding="utf-8")
    )
    return data


def _ids(raw: dict[str, Any]) -> DeviceIds:
    device = raw["device"]
    entry = device["config_entry_id"]
    mac = next((v for k, v in device["connections"] if k == "mac"), None)
    identifiers = [(d, v) for d, v in device["identifiers"]]
    return DeviceIds(
        serial=serial_from_identifiers(identifiers, device["config_entry_domain"], [entry]),
        entry_id=entry.lower(),  # HA's slugify of a ULID
        mac=mac.upper() if mac else None,
    )


def _mapped(name: str) -> tuple[InverterMapping, dict[str, EntitySnapshot]]:
    raw = _load(name)
    entities = [RegistryEntity(**e) for e in raw["entities"]]
    mapping = auto_map(load_preset(FIXTURES[name]), _ids(raw), entities, "device")
    states = {k: EntitySnapshot(v["state"], v["attributes"], NOW) for k, v in raw["states"].items()}
    return mapping, states


@pytest.mark.parametrize("name", FIXTURES)
def test_preset_fills_every_needed_field(name: str) -> None:
    mapping, states = _mapped(name)
    statuses = validate(mapping, states.get)
    definitions = catalog(mapping.capabilities.tou_slots)

    broken = {
        field: status
        for field, status in statuses.items()
        if definitions[field].needed and status is not FieldStatus.OK
    }
    assert broken == {}
    assert features(mapping, statuses) == Features(read=True, tou=True, control=True)


@pytest.mark.parametrize("name", FIXTURES)
def test_program_and_state_read_back(name: str) -> None:
    mapping, states = _mapped(name)
    entities = ToUEntities.from_mapping(mapping)
    assert entities is not None
    program = read_program(states.get, entities)
    assert program is not None
    assert [s.start_min for s in program.slots] == [0, 300, 480, 780, 1020, 1260]
    assert program.slots[0].charge is SlotCharge.GRID
    assert program.slots[1].charge is SlotCharge.NONE
    assert sell_active(states.get, entities) is False


def test_solarman_keys_never_pick_a_lookalike() -> None:
    mapping, _ = _mapped("ha_solarman_deye_p3.json")
    fields = {name: fm.entity_id for name, fm in mapping.fields.items()}
    # "PV Power" exists as a sensor and as a number (max PV power): the key carries the platform.
    assert fields["pv_power"] == "sensor.inverter_pv_power"
    assert fields["battery_power"] == "sensor.inverter_battery_power"
    assert fields["prog1_time"] == "time.inverter_program_1_time"
    assert fields["use_timer"] == "select.inverter_time_of_use"
    assert fields["grid_connected"] == "binary_sensor.inverter_grid"
    # No per-slot Sell entity in ha-solarman (it is a bit of "Program N Charging").
    assert not any(name.endswith("_sell") for name in fields)


def test_solarman_needs_the_platforms_own_config_entry() -> None:
    raw = _load("ha_solarman_deye_p3.json")
    entities = [RegistryEntity(**e) for e in raw["entities"]]
    preset = load_preset("ha_solarman")
    assert auto_map(preset, DeviceIds(serial="2401010001"), entities).fields == {}
    other = DeviceIds(entry_id="01jq8z5y2v3w4x5y6z7a8b9c0e")  # another inverter's entry
    assert auto_map(preset, other, entities).fields == {}


def test_lewa_reka_uses_the_single_phase_names_as_alternatives() -> None:
    three, _ = _mapped("lewa_reka_3p.json")
    single, _ = _mapped("lewa_reka_1p.json")
    assert (
        three.fields["prog1_charge"].entity_id == "switch.deye_inverter_time_of_use_1_grid_charge"
    )
    assert (
        single.fields["prog1_charge"].entity_id
        == "switch.deye_inverter_time_of_use_1_charge_enable"
    )
    assert three.fields["grid_connected"].entity_id == "binary_sensor.deye_inverter_ac_grid_relay"
    assert (
        single.fields["grid_connected"].entity_id
        == "binary_sensor.deye_inverter_grid_connected_status"
    )
    # Three-phase "Sell" is disabled by default in the ESPHome config: not mapped, no block.
    assert "prog1_sell" not in three.fields
    assert single.fields["prog1_sell"].entity_id == "switch.deye_inverter_time_of_use_1_sell_mode"
    # Single-phase "Load Priority" is a read-only binary sensor: never mapped as a setting.
    assert "priority_load" not in single.fields
    assert three.fields["priority_load"].entity_id == "switch.deye_inverter_load_priority"


def test_lewa_reka_mac_is_matched_whatever_its_case() -> None:
    raw = _load("lewa_reka_3p.json")
    entities = [RegistryEntity(**e) for e in raw["entities"]]
    lower = DeviceIds(mac="d8:3b:da:00:11:22")
    assert auto_map(load_preset("lewa_reka"), lower, entities).fields


@pytest.mark.parametrize("name", FIXTURES)
def test_signs_add_up(name: str) -> None:
    """Battery + discharge and grid + import (D-026) on the night snapshot."""
    mapping, states = _mapped(name)
    result = read_state(mapping, states.get, NOW)
    assert result.ok, result.issues
    assert result.state is not None
    s = result.state
    assert s.grid_power_w > 0
    assert s.battery_power_w < 0  # charging
    assert abs(s.pv_power_w + s.grid_power_w + s.battery_power_w - s.load_power_w) < 200


@pytest.mark.parametrize("preset_id", ["ha_solarman", "lewa_reka"])
def test_new_presets_are_experimental(preset_id: str) -> None:
    preset = load_preset(preset_id)
    assert preset.experimental
    assert not preset.capabilities.time_window_constrained
    assert not load_preset("sunsynk_kellerza").experimental
