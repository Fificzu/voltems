"""Global parameters per hour on the simulator (D-096): diff-only, safe order, rollback."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

import pytest

from custom_components.voltems.adapter.mapping import FieldMapping
from custom_components.voltems.adapter.tou import Value
from custom_components.voltems.executor.guard import (
    DryRunSink,
    Guard,
    GuardEvent,
    TransactionLock,
    WriteSink,
)
from custom_components.voltems.executor.runtime import (
    RuntimeApplier,
    RuntimePlanError,
    RuntimeResult,
    RuntimeStatus,
    effective_state,
    plan_runtime_writes,
    with_day_constants,
)
from custom_components.voltems.planner.model import RuntimeState, WorkMode

from ..fakes.fake_inverter import WORK_MODES, FakeInverter
from .test_tou_writer import CURRENT_PROGRAM

NORMAL = RuntimeState(
    work_mode=WorkMode.ZERO_EXPORT_CT,
    solar_export=True,
    export_limit_w=7500,
    charge_current_a=180.0,
    discharge_current_a=180.0,
    grid_charge_enabled=True,
    grid_charge_current_a=None,
    sell_stop_soc=None,
)
SELL = RuntimeState(
    work_mode=WorkMode.SELLING_FIRST,
    solar_export=True,
    export_limit_w=5000,
    charge_current_a=180.0,
    discharge_current_a=180.0,
    grid_charge_enabled=True,
    grid_charge_current_a=None,
    sell_stop_soc=40,
)


def test_day_constant_is_set_outside_its_hours() -> None:
    # 27.11 (D-137): every charge hour at 100 A, the inverter still at the previous draft's
    # 75 A. A send at 20:00 (no charging) must set the "set once" value too.
    charge = replace(NORMAL, grid_charge_current_a=100.0)
    day = [charge] * 6 + [NORMAL] * 18
    assert with_day_constants(NORMAL, day).grid_charge_current_a == 100.0
    assert with_day_constants(charge, day) is charge
    # Several currents over the day: changed at their hours, not now.
    mixed = [replace(NORMAL, grid_charge_current_a=75.0)] * 3 + [charge] * 3 + [NORMAL] * 18
    assert with_day_constants(NORMAL, mixed).grid_charge_current_a is None
    # No charging at all: nothing to set.
    assert with_day_constants(NORMAL, [NORMAL] * 24) is NORMAL


def current(inverter: FakeInverter, fields: dict[str, FieldMapping]) -> dict[str, Value | None]:
    """Canonical values as the ToU monitor would read them."""
    options = {v: k for k, v in WORK_MODES.items()}
    values: dict[str, Value | None] = {}
    for name, mapping in fields.items():
        snapshot = inverter.read(mapping.entity_id)
        state = snapshot.state if snapshot else None
        if state in (None, "unknown", "unavailable"):
            values[name] = None
        elif name == "work_mode":
            values[name] = options.get(state)
        elif mapping.entity_id.startswith("switch."):
            values[name] = state == "on"
        else:
            values[name] = float(state)
    return values


class Rig:
    def __init__(self, *, sink: WriteSink | None = None, timeout: float = 0.2) -> None:
        self.inverter = FakeInverter(CURRENT_PROGRAM, delay=0.002)
        self.fields = self.inverter.add_controls()
        self.lock = TransactionLock()
        self.events: list[GuardEvent] = []
        self.guard = guard = Guard(
            sink=sink or self.inverter,
            lookup=self.inverter.read,
            allowed=lambda _: True,
            control_enabled=lambda: True,
            lock=self.lock,
            now=lambda: datetime(2026, 11, 9, 15),
            on_event=self.events.append,
        )
        self.applier = RuntimeApplier(
            guard=guard,
            lock=self.lock,
            io=self.inverter,
            fields=self.fields,
            readback_timeout=timeout,
        )

    def state(self, field: str) -> str:
        snapshot = self.inverter.read(self.fields[field].entity_id)
        assert snapshot is not None
        return snapshot.state

    async def apply(self, state: RuntimeState) -> RuntimeResult:
        result = await self.applier.async_apply(state, current(self.inverter, self.fields))
        await self.inverter.async_idle()
        assert self.lock.active is None
        return result


# ── pure ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("soc", "expected"),
    [
        (80.0, WorkMode.SELLING_FIRST),
        (40.0, WorkMode.ZERO_EXPORT_CT),
        (None, WorkMode.ZERO_EXPORT_CT),
    ],
)
def test_selling_stops_at_the_stop_soc_or_without_soc(
    soc: float | None, expected: WorkMode
) -> None:
    assert effective_state(SELL, soc, WorkMode.ZERO_EXPORT_CT).work_mode is expected
    assert effective_state(NORMAL, None, WorkMode.ZERO_EXPORT_LOAD) is NORMAL


def test_entering_a_sale_switches_the_mode_last_and_leaving_it_first() -> None:
    inverter = FakeInverter(CURRENT_PROGRAM)
    fields = inverter.add_controls()
    now = current(inverter, fields)
    enter = plan_runtime_writes(SELL, now, fields)
    assert [w.field for w in enter] == ["export_limit_power", "work_mode"]
    assert enter[-1].source_after == "Allow Export"
    selling = {**now, "work_mode": "selling_first", "export_limit_power": 5000.0}
    leave = plan_runtime_writes(NORMAL, selling, fields)
    assert [w.field for w in leave] == ["work_mode", "export_limit_power"]


def test_unreadable_or_unmapped_field_means_no_writes() -> None:
    inverter = FakeInverter(CURRENT_PROGRAM)
    fields = inverter.add_controls()
    now = current(inverter, fields)
    with pytest.raises(RuntimePlanError, match="unreadable: export_limit_power"):
        plan_runtime_writes(SELL, {**now, "export_limit_power": None}, fields)
    with pytest.raises(RuntimePlanError, match="not mapped: work_mode"):
        plan_runtime_writes(SELL, now, {k: v for k, v in fields.items() if k != "work_mode"})
    # A field the hour does not care about (None) is left alone even if unreadable.
    assert plan_runtime_writes(NORMAL, {**now, "grid_charge_battery_current": None}, fields) == []


def test_bool_from_a_select_is_written_as_its_option() -> None:
    """A bool setting may be a select with an on/off value map (codec, D-158)."""
    inverter = FakeInverter(CURRENT_PROGRAM)
    fields = inverter.add_controls()
    now = current(inverter, fields)
    fields["solar_export"] = FieldMapping(
        "select.inverter_export_surplus", values={"on": "Enabled", "off": "Disabled"}
    )
    off = replace(NORMAL, solar_export=False)
    writes = plan_runtime_writes(off, {**now, "solar_export": True}, fields)
    export = next(w for w in writes if w.field == "solar_export")
    assert (export.source_before, export.source_after) == ("Enabled", "Disabled")
    fields["solar_export"] = FieldMapping("select.inverter_export_surplus", values=None)
    with pytest.raises(RuntimePlanError):  # no value map: never guessed
        plan_runtime_writes(off, {**now, "solar_export": True}, fields)


# ── on the simulator ───────────────────────────────────────────────────


async def test_applies_a_sale_and_then_writes_nothing() -> None:
    rig = Rig()
    result = await rig.apply(SELL)
    assert result.status is RuntimeStatus.APPLIED
    assert rig.state("work_mode") == "Allow Export"
    assert rig.state("export_limit_power") == "5000"
    assert all(e.outcome == "sent" for e in rig.events)
    assert (await rig.apply(SELL)).status is RuntimeStatus.NOTHING_TO_DO


async def test_dry_run_sink_leaves_the_inverter_untouched() -> None:
    rig = Rig(sink=DryRunSink())
    result = await rig.apply(SELL)
    assert result == RuntimeResult(RuntimeStatus.REJECTED, "dry_run")
    assert rig.state("work_mode") == "Zero Export"
    assert not rig.inverter.calls


async def test_failed_mode_switch_rolls_back_the_export_limit() -> None:
    rig = Rig(timeout=0.05)
    rig.inverter.ignore.add(rig.fields["work_mode"].entity_id)  # accepted, never applied
    result = await rig.apply(SELL)
    assert result.status is RuntimeStatus.ROLLED_BACK
    assert result.reason == "readback_timeout"
    assert rig.state("export_limit_power") == "7500"  # restored
    assert rig.state("work_mode") == "Zero Export"


async def test_run_without_room_for_its_rollback_writes_nothing() -> None:
    rig = Rig()
    rig.guard._daily_limit = 3  # a sale needs 2 writes + 2 undos (D-155)
    result = await rig.apply(SELL)
    assert result == RuntimeResult(RuntimeStatus.REJECTED, "daily_limit")
    assert not rig.inverter.calls


async def test_busy_lock_refuses() -> None:
    rig = Rig()
    rig.lock.begin("tou")
    result = await rig.applier.async_apply(SELL, current(rig.inverter, rig.fields))
    assert result == RuntimeResult(RuntimeStatus.REJECTED, "busy")


async def test_service_error_after_the_value_landed_is_rolled_back() -> None:
    # 20.12 review: the export limit took the value but its call raised; it was not undone.
    rig = Rig()
    rig.inverter.apply_then_reject.add(rig.fields["export_limit_power"].entity_id)
    result = await rig.apply(SELL)
    assert result.status is RuntimeStatus.ROLLED_BACK
    assert result.reason == "sink_error"
    assert rig.state("export_limit_power") == "7500"
    assert rig.state("work_mode") == "Zero Export"
