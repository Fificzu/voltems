"""Automatic mapping and field validation against a real Sunsynk registry snapshot."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest

from custom_components.voltems.adapter.fields import Polarity, catalog
from custom_components.voltems.adapter.mapping import (
    DeviceIds,
    EntitySnapshot,
    Features,
    FieldMapping,
    FieldStatus,
    InverterMapping,
    RegistryEntity,
    auto_map,
    features,
    serial_from_identifiers,
    validate,
)
from custom_components.voltems.adapter.preset import load_preset

from ..conftest import SERIAL, SunsynkDevice

Lookup = Callable[[str], EntitySnapshot | None]


@pytest.fixture
def mapping(sunsynk: SunsynkDevice) -> InverterMapping:
    serial = serial_from_identifiers(sunsynk.identifiers, "mqtt")
    return auto_map(load_preset("sunsynk_kellerza"), DeviceIds(serial=serial), sunsynk.entities)


def test_serial_comes_from_device_identifier(sunsynk: SunsynkDevice) -> None:
    assert serial_from_identifiers(sunsynk.identifiers, "mqtt") == SERIAL
    assert serial_from_identifiers(sunsynk.identifiers, "zha") is None


def test_preset_fills_every_field_without_manual_fixes(
    mapping: InverterMapping, lookup: Lookup
) -> None:
    """E1 done-criterion: Sunsynk preset fills all required fields on the reference HA."""
    statuses = validate(mapping, lookup)
    groups = catalog(mapping.capabilities.tou_slots)

    # The reference add-on's firmware has no per-slot Sell switch (optional, D-158).
    sell = {f"prog{n}_sell" for n in range(1, 7)}
    assert set(mapping.fields) == set(groups) - sell
    not_ok = {
        name: status
        for name, status in statuses.items()
        if status is not FieldStatus.OK and groups[name].needed
    }
    assert not_ok == {}
    # Two PV strings in the reference; unused 3/4 are reported, not hidden, and block nothing.
    assert statuses["pv3_power"] is FieldStatus.UNAVAILABLE
    assert statuses["pv4_power"] is FieldStatus.UNAVAILABLE
    assert features(mapping, statuses) == Features(True, True, True)


def test_expected_entities_are_picked(mapping: InverterMapping) -> None:
    fields = mapping.fields
    assert fields["grid_power"].entity_id == "sensor.deye_grid_ct_power"
    assert fields["pv_power"].entity_id == "sensor.deye_pv_power"
    assert fields["load_energy"].entity_id == "sensor.deye_day_load_energy"
    assert fields["pv_energy"].entity_id == "sensor.deye_total_pv_energy"
    assert fields["work_mode"].entity_id == "select.deye_load_limit"
    assert fields["prog3_time"].entity_id == "select.deye_prog3_time"


def test_matching_survives_renamed_entity_ids(sunsynk: SunsynkDevice) -> None:
    renamed = [
        replace(e, entity_id=e.entity_id.replace("deye_", "falownik_")) for e in sunsynk.entities
    ]
    result = auto_map(load_preset("sunsynk_kellerza"), DeviceIds(serial=SERIAL), renamed)
    assert result.fields["battery_soc"].entity_id == "sensor.falownik_battery_soc"


def test_other_platforms_and_disabled_entities_are_ignored(sunsynk: SunsynkDevice) -> None:
    # The reference's utility_meter helpers live on the same device and must never be picked.
    assert any(e.platform == "utility_meter" for e in sunsynk.entities)
    decoy = RegistryEntity("sensor.helper_soc", f"{SERIAL}_battery_soc", "template")
    disabled = [
        replace(e, disabled=True) if e.entity_id == "sensor.deye_pv_power" else e
        for e in sunsynk.entities
    ]
    result = auto_map(load_preset("sunsynk_kellerza"), DeviceIds(serial=SERIAL), [decoy, *disabled])

    assert result.fields["battery_soc"].entity_id == "sensor.deye_battery_soc"
    assert "pv_power" not in result.fields
    assert all(fm.entity_id.split(".", 1)[1].startswith("deye_") for fm in result.fields.values())


def test_wrong_or_missing_serial_maps_nothing(sunsynk: SunsynkDevice) -> None:
    preset = load_preset("sunsynk_kellerza")
    assert auto_map(preset, DeviceIds(serial="9999999999"), sunsynk.entities).fields == {}
    assert auto_map(preset, None, sunsynk.entities).fields == {}


def test_custom_preset_maps_nothing(sunsynk: SunsynkDevice, lookup: Lookup) -> None:
    custom = auto_map(load_preset("custom"), DeviceIds(serial=SERIAL), sunsynk.entities)
    statuses = validate(custom, lookup)

    assert custom.fields == {}
    assert set(statuses.values()) == {FieldStatus.MISSING}
    assert features(custom, statuses) == Features(False, False, False)


def _with(mapping: InverterMapping, name: str, field: FieldMapping) -> InverterMapping:
    return replace(mapping, fields={**mapping.fields, name: field})


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
def test_unavailable_required_field_disables_read_and_everything(
    mapping: InverterMapping, sunsynk: SunsynkDevice, state: str
) -> None:
    sunsynk.set_state("sensor.deye_battery_soc", state)
    statuses = validate(mapping, sunsynk.lookup)

    assert statuses["battery_soc"] is FieldStatus.UNAVAILABLE
    assert features(mapping, statuses) == Features(False, False, False)


def test_broken_tou_field_disables_only_tou(mapping: InverterMapping, lookup: Lookup) -> None:
    broken = _with(mapping, "prog2_power", FieldMapping("number.does_not_exist"))
    result = features(broken, validate(broken, lookup))
    assert (result.read, result.tou, result.control) == (True, False, True)


@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        ("kW", FieldStatus.OK),
        ("W", FieldStatus.OK),
        ("MW", FieldStatus.WRONG_UNIT),
        (None, FieldStatus.WRONG_UNIT),
    ],
)
def test_power_units(
    mapping: InverterMapping, sunsynk: SunsynkDevice, unit: str | None, expected: FieldStatus
) -> None:
    sunsynk.set_state("sensor.deye_load_power", "3.2", unit_of_measurement=unit)
    assert validate(mapping, sunsynk.lookup)["load_power"] is expected


def test_wrong_domain(mapping: InverterMapping, lookup: Lookup) -> None:
    broken = _with(mapping, "battery_soc", FieldMapping("number.deye_prog1_capacity"))
    assert validate(broken, lookup)["battery_soc"] is FieldStatus.WRONG_DOMAIN


def test_polarity_is_required_for_signed_fields(mapping: InverterMapping, lookup: Lookup) -> None:
    broken = _with(mapping, "grid_power", FieldMapping("sensor.deye_grid_ct_power"))
    assert validate(broken, lookup)["grid_power"] is FieldStatus.MISSING_POLARITY


def test_select_value_not_in_options(mapping: InverterMapping, sunsynk: SunsynkDevice) -> None:
    sunsynk.set_state("select.deye_load_limit", "Essentials", options=["Essentials", "Zero Export"])
    assert validate(mapping, sunsynk.lookup)["work_mode"] is FieldStatus.UNKNOWN_OPTIONS


@pytest.mark.parametrize("options", [["0:00", "0:10"], ["25:00"], ["noon"], []])
def test_time_options_must_match_step(
    mapping: InverterMapping, sunsynk: SunsynkDevice, options: list[str]
) -> None:
    sunsynk.set_state("select.deye_prog1_time", "0:00", options=options)
    assert validate(mapping, sunsynk.lookup)["prog1_time"] is FieldStatus.UNKNOWN_OPTIONS


def test_mapping_roundtrips_through_options_dict(mapping: InverterMapping) -> None:
    restored = InverterMapping.from_dict(mapping.to_dict())
    assert restored == mapping
    assert restored.fields["battery_power"].polarity is Polarity.POSITIVE_IS_DISCHARGE
