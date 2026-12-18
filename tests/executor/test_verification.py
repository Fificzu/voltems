"""Experimental presets wait for a test write of every write domain (D-158)."""

from __future__ import annotations

from dataclasses import replace

from custom_components.voltems.adapter.capabilities import Capabilities
from custom_components.voltems.adapter.mapping import FieldMapping, InverterMapping
from custom_components.voltems.executor.verification import (
    Verification,
    mapping_key,
    missing,
    record,
    required_domains,
)

MAPPING = InverterMapping(
    preset_id="lewa_reka",
    serial=None,
    capabilities=Capabilities(tou_slots=1),
    fields={
        "battery_soc": FieldMapping("sensor.deye_inverter_battery"),
        "prog1_time": FieldMapping("time.deye_inverter_time_of_use_1_start"),
        "prog1_capacity": FieldMapping("number.deye_inverter_time_of_use_1_soc"),
        "prog1_charge": FieldMapping(
            "switch.deye_inverter_time_of_use_1_grid_charge", values={"grid": "on", "none": "off"}
        ),
        "prog1_sell": FieldMapping("switch.deye_inverter_time_of_use_1_sell"),
        "work_mode": FieldMapping("select.deye_inverter_system_work_mode"),
    },
)


def test_only_writable_fields_count() -> None:
    # Sensors are read only, and so is the Sell switch: never written, never probed.
    assert required_domains(MAPPING) == {"time", "number", "switch", "select"}


def test_every_domain_needs_its_own_restored_test_write() -> None:
    assert missing(None, MAPPING, experimental=True) == ["number", "select", "switch", "time"]
    done = record(None, MAPPING, "number.deye_inverter_time_of_use_1_soc")
    done = record(done, MAPPING, "time.deye_inverter_time_of_use_1_start")
    assert missing(done, MAPPING, experimental=True) == ["select", "switch"]
    assert missing(None, MAPPING, experimental=False) == []


def test_a_changed_writable_entity_starts_over() -> None:
    done = Verification(mapping_key(MAPPING), frozenset({"time", "number", "switch", "select"}))
    assert missing(done, MAPPING, experimental=True) == []
    remapped = replace(
        MAPPING,
        fields={**MAPPING.fields, "work_mode": FieldMapping("select.other_work_mode")},
    )
    assert missing(done, remapped, experimental=True) == ["number", "select", "switch", "time"]
    # A read-only field does not change the key.
    renamed = replace(
        MAPPING, fields={**MAPPING.fields, "battery_soc": FieldMapping("sensor.other_soc")}
    )
    assert mapping_key(renamed) == mapping_key(MAPPING)
    assert record(done, remapped, "select.other_work_mode").domains == {"select"}


def test_round_trip() -> None:
    done = Verification("abc", frozenset({"time", "number"}))
    assert Verification.from_dict(done.to_dict()) == done
