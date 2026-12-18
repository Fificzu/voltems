"""Reading InverterState from the Sunsynk snapshot: normalisation, freshness, fail-closed."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.voltems.adapter.fields import FieldGroup, Polarity, catalog
from custom_components.voltems.adapter.mapping import (
    DeviceIds,
    EntitySnapshot,
    FieldStatus,
    InverterMapping,
    auto_map,
)
from custom_components.voltems.adapter.preset import load_preset
from custom_components.voltems.adapter.reader import (
    HEARTBEAT_FIELDS,
    READ_FIELDS,
    GridState,
    IssueCode,
    ReadIssue,
    grid_state,
    read_state,
)

from ..conftest import SERIAL, SunsynkDevice

NOW = datetime(2026, 11, 4, 21, 50, 21, tzinfo=UTC)


@pytest.fixture
def mapping(sunsynk: SunsynkDevice) -> InverterMapping:
    return auto_map(load_preset("sunsynk_kellerza"), DeviceIds(serial=SERIAL), sunsynk.entities)


@pytest.fixture(autouse=True)
def fresh(sunsynk: SunsynkDevice) -> None:
    """Every entity reported 18 s ago, like in the real capture."""
    for entity_id, snap in sunsynk.states.items():
        sunsynk.states[entity_id] = replace(snap, last_reported=NOW - timedelta(seconds=18))


def test_reads_real_snapshot_with_canonical_signs(
    mapping: InverterMapping, sunsynk: SunsynkDevice
) -> None:
    result = read_state(mapping, sunsynk.lookup, NOW)

    assert result.ok, result.issues
    state = result.state
    assert state is not None
    assert state.battery_soc == pytest.approx(72.1)
    # Night, charging from grid: battery negative (charge), grid positive (import).
    assert state.battery_power_w == pytest.approx(-5270.417)
    assert state.grid_power_w == pytest.approx(8744.75)
    assert state.pv_power_w == 0
    # D-026: load ≈ pv + grid + battery, minus conversion losses (~200 W here).
    balance = state.pv_power_w + state.grid_power_w + state.battery_power_w
    assert 0 <= balance - state.load_power_w < 300
    assert state.energy.pv_kwh == pytest.approx(3239.9)
    assert state.energy.load_kwh == pytest.approx(15.5)
    assert state.pv_strings_w == (0.0, 0.0, None, None)
    assert state.grid_phases_w[0] == pytest.approx(2916.333)
    assert state.battery_temperature_c == pytest.approx(28.835)
    assert state.fault is None
    assert state.addon_state == "ok"
    assert state.heartbeat_at == NOW - timedelta(seconds=18)


def test_inverted_polarity_is_normalised(mapping: InverterMapping, sunsynk: SunsynkDevice) -> None:
    flipped = replace(
        mapping,
        fields={
            **mapping.fields,
            "battery_power": replace(
                mapping.fields["battery_power"], polarity=Polarity.POSITIVE_IS_CHARGE
            ),
        },
    )
    state = read_state(flipped, sunsynk.lookup, NOW).state
    assert state is not None
    assert state.battery_power_w == pytest.approx(5270.417)


def test_kilowatts_are_converted(mapping: InverterMapping, sunsynk: SunsynkDevice) -> None:
    sunsynk.set_state("sensor.deye_load_power", "3.25", unit_of_measurement="kW")
    state = read_state(mapping, sunsynk.lookup, NOW).state
    assert state is not None
    assert state.load_power_w == pytest.approx(3250)


def test_stale_when_no_power_reported_recently(
    mapping: InverterMapping, sunsynk: SunsynkDevice
) -> None:
    old = NOW - timedelta(seconds=121)
    for entity_id, snap in sunsynk.states.items():
        sunsynk.states[entity_id] = replace(snap, last_reported=old)

    result = read_state(mapping, sunsynk.lookup, NOW)
    assert not result.ok
    assert ReadIssue(IssueCode.STALE) in result.issues


def test_one_fresh_power_is_enough(mapping: InverterMapping, sunsynk: SunsynkDevice) -> None:
    """pv_power stays 0 all night and is never re-reported; that must not mean stale."""
    old = NOW - timedelta(hours=1)
    for entity_id, snap in sunsynk.states.items():
        sunsynk.states[entity_id] = replace(snap, last_reported=old)
    grid = sunsynk.states["sensor.deye_grid_ct_power"]
    sunsynk.states["sensor.deye_grid_ct_power"] = replace(grid, last_reported=NOW)

    assert read_state(mapping, sunsynk.lookup, NOW).ok


def test_missing_timestamps_mean_stale(mapping: InverterMapping, sunsynk: SunsynkDevice) -> None:
    for entity_id, snap in sunsynk.states.items():
        sunsynk.states[entity_id] = replace(snap, last_reported=None)
    assert ReadIssue(IssueCode.STALE) in read_state(mapping, sunsynk.lookup, NOW).issues


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
def test_unavailable_required_field_fails_closed(
    mapping: InverterMapping, sunsynk: SunsynkDevice, state: str
) -> None:
    sunsynk.set_state("sensor.deye_battery_soc", state)
    result = read_state(mapping, sunsynk.lookup, NOW)

    assert result.state is None
    assert (
        ReadIssue(IssueCode.FIELD_STATUS, "battery_soc", FieldStatus.UNAVAILABLE) in result.issues
    )


def test_non_numeric_required_field(mapping: InverterMapping, sunsynk: SunsynkDevice) -> None:
    sunsynk.set_state("sensor.deye_total_grid_import", "abc")
    result = read_state(mapping, sunsynk.lookup, NOW)
    assert result.issues == (ReadIssue(IssueCode.NOT_NUMERIC, "grid_import_energy"),)


@pytest.mark.parametrize("value", ["120", "-1", "nan", "inf"])
def test_soc_out_of_range_or_not_finite(
    mapping: InverterMapping, sunsynk: SunsynkDevice, value: str
) -> None:
    sunsynk.set_state("sensor.deye_battery_soc", value)
    assert not read_state(mapping, sunsynk.lookup, NOW).ok


def test_unmapped_required_field(mapping: InverterMapping, sunsynk: SunsynkDevice) -> None:
    fields = {k: v for k, v in mapping.fields.items() if k != "load_power"}
    result = read_state(replace(mapping, fields=fields), sunsynk.lookup, NOW)
    assert ReadIssue(IssueCode.FIELD_STATUS, "load_power", FieldStatus.MISSING) in result.issues


def test_broken_optional_field_does_not_block(
    mapping: InverterMapping, sunsynk: SunsynkDevice
) -> None:
    sunsynk.set_state("sensor.deye_battery_temperature", "unavailable")
    state = read_state(mapping, sunsynk.lookup, NOW).state
    assert state is not None
    assert state.battery_temperature_c is None


def test_read_fields_match_catalog() -> None:
    required = {n for n, d in catalog(6).items() if d.group is FieldGroup.READ}
    assert set(READ_FIELDS) == required
    assert set(HEARTBEAT_FIELDS) <= required


def test_entity_snapshot_defaults() -> None:
    assert EntitySnapshot("1").last_reported is None


GRID = "binary_sensor.deye_grid_connected"


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("on", GridState.ON),
        ("off", GridState.OFF),
        ("unavailable", GridState.UNKNOWN),  # fail-closed (D-144)
        ("unknown", GridState.UNKNOWN),
    ],
)
def test_grid_state_from_the_mapped_binary_sensor(
    mapping: InverterMapping, sunsynk: SunsynkDevice, state: str, expected: GridState
) -> None:
    assert mapping.fields["grid_connected"].entity_id == GRID
    sunsynk.states[GRID] = replace(sunsynk.states[GRID], state=state)
    assert grid_state(mapping, sunsynk.lookup) is expected


def test_grid_state_unmapped_or_missing(mapping: InverterMapping, sunsynk: SunsynkDevice) -> None:
    unmapped = replace(
        mapping, fields={k: v for k, v in mapping.fields.items() if k != "grid_connected"}
    )
    assert grid_state(unmapped, sunsynk.lookup) is GridState.ABSENT  # the check is off
    assert grid_state(mapping, lambda _e: None) is GridState.UNKNOWN
