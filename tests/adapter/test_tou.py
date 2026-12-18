"""Reading the physical ToU program from a real Sunsynk snapshot."""

from __future__ import annotations

import pytest

from custom_components.voltems.adapter.mapping import (
    DeviceIds,
    EntitySnapshot,
    InverterMapping,
    auto_map,
)
from custom_components.voltems.adapter.preset import load_preset
from custom_components.voltems.adapter.tou import (
    ToUEntities,
    observe,
    observed_entities,
    read_int,
    read_program,
)
from custom_components.voltems.planner.model import SlotCharge, format_hmm

from ..conftest import SERIAL, SunsynkDevice
from ..fakes.fake_inverter import FakeInverter


@pytest.fixture
def entities(sunsynk: SunsynkDevice) -> ToUEntities:
    mapping = auto_map(load_preset("sunsynk_kellerza"), DeviceIds(serial=SERIAL), sunsynk.entities)
    result = ToUEntities.from_mapping(mapping)
    assert result is not None
    return result


def test_reads_the_physical_program(sunsynk: SunsynkDevice, entities: ToUEntities) -> None:
    program = read_program(sunsynk.lookup, entities)
    assert program is not None
    assert [format_hmm(t) for t in program.times] == [
        "0:00", "6:00", "9:00", "13:00", "17:00", "21:00",
    ]  # fmt: skip
    assert [s.soc for s in program.slots] == [100, 20, 20, 20, 20, 100]
    assert {s.power_w for s in program.slots} == {8000}
    assert [s.charge for s in program.slots] == [SlotCharge.GRID] + [SlotCharge.NONE] * 4 + [
        SlotCharge.GRID
    ]
    assert entities.charge_option(SlotCharge.GRID) == "Allow Grid"
    assert len(entities.entity_ids) == 24


def test_simulator_publishes_the_same_windows_as_the_add_on(
    sunsynk: SunsynkDevice, entities: ToUEntities
) -> None:
    program = read_program(sunsynk.lookup, entities)
    assert program is not None
    fake = FakeInverter(program)
    for real, simulated in zip(entities.slots, fake.entities.slots, strict=True):
        real_options = sunsynk.states[real.time].attributes["options"]
        fake_snapshot = fake.read(simulated.time)
        assert fake_snapshot is not None
        assert fake_snapshot.attributes["options"] == real_options


@pytest.mark.parametrize(
    ("entity_id", "state"),
    [
        ("select.deye_prog3_time", "unavailable"),
        ("select.deye_prog3_time", "25:00"),
        ("number.deye_prog2_capacity", "unknown"),
        ("number.deye_prog2_capacity", "20.5"),
        ("number.deye_prog6_power", "nan"),
        ("select.deye_prog1_charge", "Something New"),
    ],
)
def test_any_unusable_field_means_no_program(
    sunsynk: SunsynkDevice, entities: ToUEntities, entity_id: str, state: str
) -> None:
    sunsynk.set_state(entity_id, state)
    assert read_program(sunsynk.lookup, entities) is None


def test_missing_entity_means_no_program(sunsynk: SunsynkDevice, entities: ToUEntities) -> None:
    del sunsynk.states["number.deye_prog4_power"]
    assert read_program(sunsynk.lookup, entities) is None


def test_from_mapping_needs_every_slot_field(sunsynk: SunsynkDevice) -> None:
    mapping = auto_map(load_preset("sunsynk_kellerza"), DeviceIds(serial=SERIAL), sunsynk.entities)
    fields = {k: v for k, v in mapping.fields.items() if k != "prog5_charge"}
    broken = InverterMapping(mapping.preset_id, mapping.serial, mapping.capabilities, fields)
    assert ToUEntities.from_mapping(broken) is None


def test_read_int() -> None:
    assert read_int(EntitySnapshot("100.0")) == 100
    assert read_int(EntitySnapshot("7")) == 7
    assert read_int(EntitySnapshot("7.2")) is None
    assert read_int(EntitySnapshot("")) is None
    assert read_int(None) is None


def test_observe_gives_canonical_values(sunsynk: SunsynkDevice) -> None:
    mapping = auto_map(load_preset("sunsynk_kellerza"), DeviceIds(serial=SERIAL), sunsynk.entities)
    values = observe(mapping, sunsynk.lookup)
    assert values["prog1_time"] == "0:00"
    assert values["prog1_charge"] == "grid"
    assert values["prog2_capacity"] == 20.0
    assert values["work_mode"] == "zero_export_load"
    assert values["solar_export"] is False
    assert values["export_limit_power"] == 7500.0
    assert "battery_soc" not in values
    sunsynk.set_state("select.deye_load_limit", "Brand New Mode")
    sunsynk.set_state("switch.deye_solar_export", "unavailable")
    values = observe(mapping, sunsynk.lookup)
    assert values["work_mode"] is None
    assert values["solar_export"] is None
    assert set(observed_entities(mapping).values()) == set(values)
