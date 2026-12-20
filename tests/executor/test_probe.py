"""Test write of one field (D-106): plan rules, write + readback + restore, failures."""

from __future__ import annotations

from datetime import datetime

import pytest

from custom_components.voltems.executor.guard import (
    Guard,
    GuardEvent,
    TransactionBusy,
    TransactionLock,
)
from custom_components.voltems.executor.probe import (
    ProbeError,
    ProbeField,
    ProbePlan,
    ProbePlanError,
    ProbeRunner,
    ProbeStatus,
    coerce_value,
    plan_probe,
    probe_fields,
    source_value,
)

from ..fakes.fake_inverter import FakeInverter
from .test_tou_writer import CURRENT_PROGRAM

CAPACITY = "number.deye_prog1_capacity"
EXPORT = "switch.deye_solar_export"


class Rig:
    def __init__(self, *, timeout: float = 0.2) -> None:
        self.inverter = FakeInverter(CURRENT_PROGRAM, delay=0.002)
        self.controls = self.inverter.add_controls()
        self.lock = TransactionLock()
        self.events: list[GuardEvent] = []
        self.control = True
        self.guard = guard = Guard(
            sink=self.inverter,
            lookup=self.inverter.read,
            allowed=lambda _: True,
            control_enabled=lambda: self.control,
            lock=self.lock,
            now=lambda: datetime(2026, 11, 14, 11),
            on_event=self.events.append,
        )
        self.runner = ProbeRunner(
            guard=guard, lock=self.lock, io=self.inverter, readback_timeout=timeout
        )

    def fields(self) -> dict[str, ProbeField]:
        observed = {
            "prog1_capacity": CAPACITY,
            "prog1_time": "select.deye_prog1_time",
            "solar_export": self.controls["solar_export"].entity_id,
            "battery_soc": "sensor.deye_battery_soc",  # not a write domain: never offered
        }
        return {f.field: f for f in probe_fields(observed, self.inverter.read)}

    def plan(self, name: str, value: object, hold: int = 0) -> ProbePlan:
        return plan_probe(self.fields(), name, value, hold, reserve_soc=20)

    def state(self, entity_id: str) -> str:
        snapshot = self.inverter.read(entity_id)
        assert snapshot is not None
        return snapshot.state


# ── plan (pure) ───────────────────────────────────────────────────────


def test_only_write_domains_are_offered_with_their_range() -> None:
    fields = Rig().fields()
    assert set(fields) == {"prog1_capacity", "prog1_time", "solar_export"}
    capacity = fields["prog1_capacity"].to_dict()
    assert capacity["domain"] == "number"
    assert {"min", "max", "step"} <= set(capacity)
    assert "options" in fields["prog1_time"].to_dict()


def test_plan_lists_the_write_and_the_restore_as_exact_calls() -> None:
    rig = Rig()
    before = rig.state(CAPACITY)
    plan = rig.plan("prog1_capacity", 35)
    assert plan.before == float(before)
    assert plan.after == 35.0
    write, restore = plan.calls()
    assert (write["role"], write["service"], write["data"]) == (
        "write",
        "number.set_value",
        {"entity_id": CAPACITY, "value": 35.0},
    )
    assert restore["role"] == "restore"
    assert restore["data"] == {"entity_id": CAPACITY, "value": float(before)}
    export = rig.plan("solar_export", rig.state(EXPORT) != "on")
    assert export.calls()[0]["service"].startswith("switch.turn_")


@pytest.mark.parametrize(
    ("name", "value", "hold", "code"),
    [
        ("battery_soc", 30, 0, ProbeError.UNKNOWN_FIELD),
        ("nope", 30, 0, ProbeError.UNKNOWN_FIELD),
        ("prog1_capacity", "30", 0, ProbeError.WRONG_TYPE),
        ("prog1_capacity", True, 0, ProbeError.WRONG_TYPE),
        ("solar_export", 1, 0, ProbeError.WRONG_TYPE),
        ("prog1_capacity", 35, 7, ProbeError.BAD_HOLD),
        ("prog1_capacity", 15, 5, ProbeError.BELOW_RESERVE),  # held below the reserve
    ],
)
def test_plan_refuses(name: str, value: object, hold: int, code: ProbeError) -> None:
    with pytest.raises(ProbePlanError) as err:
        Rig().plan(name, value, hold)
    assert err.value.code is code


def test_plan_refuses_the_same_value_and_an_unreadable_field() -> None:
    rig = Rig()
    with pytest.raises(ProbePlanError) as same:
        rig.plan("prog1_capacity", float(rig.state(CAPACITY)))
    assert same.value.code is ProbeError.SAME_VALUE
    rig.inverter.set_state(CAPACITY, "unavailable")
    with pytest.raises(ProbePlanError) as unreadable:
        rig.plan("prog1_capacity", 35)
    assert unreadable.value.code is ProbeError.UNREADABLE


def test_below_reserve_is_fine_when_restored_at_once() -> None:
    assert Rig().plan("prog1_capacity", 15).after == 15.0


def test_source_and_user_values_are_strict() -> None:
    assert source_value("number", "12.5") == 12.5
    assert source_value("number", "nan") is None
    assert source_value("switch", "on") is True
    assert source_value("switch", "unknown") is None
    assert source_value("select", "Allow Grid") == "Allow Grid"
    assert coerce_value("number", 3) == 3.0
    with pytest.raises(ProbePlanError):
        coerce_value("select", 3)


def test_time_entities_take_whole_minutes() -> None:
    """ToU start times of ha-solarman and ESPHome (D-158), as the time entity shows them."""
    assert source_value("time", "05:30:00") == "05:30:00"
    assert source_value("time", "05:30:30") is None
    assert coerce_value("time", "6:15") == "06:15:00"
    with pytest.raises(ProbePlanError):
        coerce_value("time", "25:00")


# ── runner (simulator) ────────────────────────────────────────────────


async def test_write_confirm_restore() -> None:
    rig = Rig()
    before = rig.state(CAPACITY)
    result = await rig.runner.async_run(rig.plan("prog1_capacity", 35))
    assert result.status is ProbeStatus.RESTORED
    assert [c.value for c in rig.inverter.calls] == [35.0, float(before)]
    assert rig.inverter.applied == [(CAPACITY, "35"), (CAPACITY, before)]
    assert rig.state(CAPACITY) == before
    assert rig.lock.active is None
    assert all(e.outcome == "sent" for e in rig.events)


async def test_refused_write_changes_nothing() -> None:
    rig = Rig()
    rig.control = False  # e.g. control switched off: the guard refuses
    result = await rig.runner.async_run(rig.plan("prog1_capacity", 35))
    assert result.status is ProbeStatus.REJECTED
    assert result.reason == "control_off"
    assert rig.inverter.calls == []
    assert rig.lock.active is None


async def test_no_test_write_without_room_for_its_restore() -> None:
    rig = Rig()
    rig.guard._daily_limit = 1  # the write fits, its restore would not (D-155)
    result = await rig.runner.async_run(rig.plan("prog1_capacity", 35))
    assert (result.status, result.reason) == (ProbeStatus.REJECTED, "daily_limit")
    assert rig.inverter.calls == []
    assert rig.lock.active is None


async def test_missing_readback_is_rolled_back() -> None:
    rig = Rig(timeout=0.05)
    before = rig.state(CAPACITY)
    rig.inverter.ignore.add(CAPACITY)  # the add-on accepts the call but nothing changes
    result = await rig.runner.async_run(rig.plan("prog1_capacity", 35))
    assert result.status is ProbeStatus.ROLLED_BACK
    assert result.reason == "readback_timeout"
    # The restore is written anyway: the test value could still land later.
    assert [c.value for c in rig.inverter.calls] == [35.0, float(before)]
    assert rig.lock.active is None


async def test_service_error_after_the_value_landed_is_restored() -> None:
    # 20.12 review: the call raised after the inverter took the test value: REJECTED left it.
    rig = Rig()
    before = rig.state(CAPACITY)
    rig.inverter.apply_then_reject.add(CAPACITY)
    result = await rig.runner.async_run(rig.plan("prog1_capacity", 35))
    assert result.status is ProbeStatus.ROLLED_BACK
    assert result.reason == "sink_error"
    assert rig.state(CAPACITY) == before
    assert rig.lock.active is None


async def test_failed_restore_escalates() -> None:
    rig = Rig()
    rig.inverter.fail_after = 1  # the write goes through, the restore call fails
    result = await rig.runner.async_run(rig.plan("prog1_capacity", 35))
    assert result.status is ProbeStatus.FAILED
    assert result.reason == "sink_error"
    assert rig.state(CAPACITY) == "35"  # the test value is still there: escalate
    assert rig.lock.active is None


async def test_restore_without_readback_escalates() -> None:
    rig = Rig(timeout=0.05)
    rig.inverter.ignore.add(CAPACITY)
    rig.inverter.fail_after = 1
    result = await rig.runner.async_run(rig.plan("prog1_capacity", 35))
    assert result.status is ProbeStatus.FAILED
    assert result.reason == "readback_timeout, restore: sink_error"


async def test_hold_keeps_the_lock_until_released() -> None:
    rig = Rig()
    before = rig.state(CAPACITY)
    result = await rig.runner.async_run(rig.plan("prog1_capacity", 35, hold=5))
    assert result.status is ProbeStatus.HOLDING
    assert rig.state(CAPACITY) == "35"
    assert rig.runner.holding is not None
    with pytest.raises(TransactionBusy):
        rig.lock.begin("runtime")  # the 60 s check and sends wait
    again = await rig.runner.async_run(rig.plan("prog1_capacity", 40))
    assert (again.status, again.reason) == (ProbeStatus.REJECTED, "busy")
    released = await rig.runner.async_release()
    assert released is not None
    assert released.status is ProbeStatus.RESTORED
    assert rig.state(CAPACITY) == before
    assert rig.lock.active is None
    assert await rig.runner.async_release() is None


async def test_restore_skips_a_value_already_back() -> None:
    rig = Rig()
    before = rig.state(CAPACITY)
    await rig.runner.async_run(rig.plan("prog1_capacity", 35, hold=5))
    rig.inverter.set_state(CAPACITY, before)  # someone set it back by hand
    released = await rig.runner.async_release()
    assert released is not None
    assert released.status is ProbeStatus.RESTORED
    assert len(rig.inverter.calls) == 1


def test_probe_field_serialises_only_range_attributes() -> None:
    field = ProbeField(
        "prog1_capacity",
        CAPACITY,
        "number",
        "20",
        {"min": 15, "max": 100, "step": 1, "unit_of_measurement": "%", "secret": "x"},
    )
    assert field.to_dict() == {
        "field": "prog1_capacity",
        "entity_id": CAPACITY,
        "domain": "number",
        "state": "20",
        "min": 15,
        "max": 100,
        "step": 1,
        "unit": "%",
    }


def test_stored_plan_reads_back_strictly() -> None:
    plan = ProbePlan("prog1_capacity", "number.deye_prog1_capacity", 20.0, 35.0, 15)
    assert ProbePlan.from_dict(plan.to_dict()) == plan
    # JSON may keep a whole number as an int: still the number domain's float.
    assert ProbePlan.from_dict({**plan.to_dict(), "before": 20}).before == 20.0
    switch = ProbePlan("solar_export", "switch.deye_solar_export", True, False, 5)
    assert ProbePlan.from_dict(switch.to_dict()) == switch
    for broken in (
        {**plan.to_dict(), "after": "35"},  # a number as text: not guessed
        {**plan.to_dict(), "entity_id": "sensor.deye_soc"},
        {k: v for k, v in plan.to_dict().items() if k != "before"},
    ):
        with pytest.raises((KeyError, ValueError, ProbePlanError)):
            ProbePlan.from_dict(broken)
