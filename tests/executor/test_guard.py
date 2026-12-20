"""Guard: every check, every outcome audited, dry-run sink refuses everything."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant, ServiceCall
import pytest
from pytest_homeassistant.common import async_mock_service

from custom_components.voltems.adapter.mapping import EntitySnapshot
from custom_components.voltems.adapter.reader import GridState
from custom_components.voltems.executor.guard import (
    DryRunSink,
    Guard,
    GuardEvent,
    GuardRejected,
    HaServiceSink,
    Rejection,
    Transaction,
    TransactionBusy,
    TransactionLock,
    WriteRequest,
    WriteSink,
    check_value,
)

STATES = {
    "number.deye_prog1_capacity": EntitySnapshot("20", {"min": 15, "max": 100, "step": 1}),
    "number.deye_no_range": EntitySnapshot("20", {}),
    "number.deye_grid_charge_battery_current": EntitySnapshot(
        "100", {"min": 0, "max": 185, "step": 0.5}
    ),
    "select.deye_prog1_charge": EntitySnapshot(
        "Allow Grid", {"options": ["No Grid or Gen", "Allow Grid"]}
    ),
    "select.deye_no_options": EntitySnapshot("Allow Grid", {}),
    "switch.deye_solar_export": EntitySnapshot("off"),
    "number.deye_dead": EntitySnapshot("unavailable", {"min": 0, "max": 1}),
    "sensor.deye_battery_soc": EntitySnapshot("50"),
    "switch.other_integration_control": EntitySnapshot("on"),
}
UNMAPPED = "switch.other_integration_control"  # another integration's entity (D-107)


class RecordingSink:
    def __init__(self) -> None:
        self.requests: list[WriteRequest] = []
        self.error: Exception | None = None

    async def async_write(self, request: WriteRequest) -> None:
        self.requests.append(request)
        if self.error is not None:
            raise self.error


class Harness:
    def __init__(self, sink: WriteSink | None = None) -> None:
        self.sink = sink or RecordingSink()
        self.control = True
        self.grid = GridState.ABSENT
        self.now = datetime(2026, 11, 5, 23, 50)
        self.events: list[GuardEvent] = []
        self.lock = TransactionLock()
        self.guard = Guard(
            sink=self.sink,
            lookup=STATES.get,
            allowed=lambda e: e != UNMAPPED,
            control_enabled=lambda: self.control,
            lock=self.lock,
            now=lambda: self.now,
            daily_limit=3,
            on_event=self.events.append,
            grid=lambda: self.grid,
        )
        self.txn = self.lock.begin("tou")

    async def write(
        self, entity_id: str, value: float | str | bool, txn: Transaction | None = None
    ) -> None:
        await self.guard.async_write(
            WriteRequest("field", entity_id, value), txn if txn is not None else self.txn
        )


async def rejected(h: Harness, entity_id: str, value: float | str | bool) -> Rejection:
    with pytest.raises(GuardRejected) as err:
        await h.write(entity_id, value)
    return err.value.reason


async def test_accepted_write_reaches_the_sink_and_is_audited() -> None:
    h = Harness()
    await h.write("number.deye_prog1_capacity", 30.0)
    assert isinstance(h.sink, RecordingSink)
    assert [r.value for r in h.sink.requests] == [30.0]
    assert [(e.outcome, e.txn_id) for e in h.events] == [("sent", h.txn.id)]


async def test_control_off_is_checked_first() -> None:
    h = Harness()
    h.control = False
    assert await rejected(h, "number.deye_dead", "garbage") is Rejection.CONTROL_OFF
    assert h.events[0].outcome == "control_off"


@pytest.mark.parametrize(
    ("grid", "reason"),
    [(GridState.OFF, Rejection.OFF_GRID), (GridState.UNKNOWN, Rejection.GRID_UNKNOWN)],
)
async def test_no_write_off_grid_or_with_an_unknown_grid(
    grid: GridState, reason: Rejection
) -> None:
    # D-144: a blackout (or a grid state we cannot read) stops every write, before any other check.
    h = Harness()
    h.grid = grid
    assert await rejected(h, "number.deye_prog1_capacity", 30) is reason
    assert isinstance(h.sink, RecordingSink)
    assert not h.sink.requests
    h.grid = GridState.ON
    await h.write("number.deye_prog1_capacity", 30)
    assert h.events[-1].outcome == "sent"


async def test_write_needs_the_active_transaction() -> None:
    h = Harness()
    with pytest.raises(GuardRejected) as err:
        await h.guard.async_write(WriteRequest("f", "switch.deye_solar_export", True), None)
    assert err.value.reason is Rejection.NO_TRANSACTION
    stale = Transaction("old", "tou")
    with pytest.raises(GuardRejected):
        await h.write("switch.deye_solar_export", True, stale)
    with pytest.raises(TransactionBusy):
        h.lock.begin("tou")
    h.lock.end(h.txn)
    assert h.lock.active is None


@pytest.mark.parametrize(
    ("entity_id", "value", "reason"),
    [
        ("number.deye_missing", 1.0, Rejection.ENTITY_UNAVAILABLE),
        ("number.deye_dead", 1.0, Rejection.ENTITY_UNAVAILABLE),
        ("sensor.deye_battery_soc", 1.0, Rejection.WRONG_DOMAIN),
        (UNMAPPED, False, Rejection.NOT_MAPPED),
        ("number.deye_prog1_capacity", 10.0, Rejection.OUT_OF_RANGE),
        ("number.deye_prog1_capacity", 101.0, Rejection.OUT_OF_RANGE),
        ("number.deye_prog1_capacity", 20.5, Rejection.OUT_OF_RANGE),
        ("number.deye_prog1_capacity", True, Rejection.WRONG_TYPE),
        ("number.deye_prog1_capacity", "20", Rejection.WRONG_TYPE),
        ("number.deye_prog1_capacity", float("nan"), Rejection.WRONG_TYPE),
        ("number.deye_no_range", 20.0, Rejection.RANGE_UNKNOWN),
        ("select.deye_prog1_charge", "Allow Gen", Rejection.NOT_AN_OPTION),
        ("select.deye_prog1_charge", 1.0, Rejection.WRONG_TYPE),
        ("select.deye_no_options", "Allow Grid", Rejection.RANGE_UNKNOWN),
        ("switch.deye_solar_export", "on", Rejection.WRONG_TYPE),
    ],
)
async def test_value_checks(entity_id: str, value: float | str | bool, reason: Rejection) -> None:
    h = Harness()
    assert await rejected(h, entity_id, value) is reason
    assert isinstance(h.sink, RecordingSink)
    assert not h.sink.requests
    assert h.events[-1].outcome == reason.value


def test_value_check_refuses_other_domains() -> None:
    # Fail-closed: a value check for a domain the guard does not know is never acceptable.
    assert check_value("light", True, EntitySnapshot("off")) == (Rejection.WRONG_DOMAIN, "light")


def test_time_value_is_a_whole_minute() -> None:
    """ToU start times of ha-solarman and ESPHome (D-158)."""
    snapshot = EntitySnapshot("05:30:00")
    assert check_value("time", "06:00:00", snapshot) is None
    assert check_value("time", "6:00", snapshot) is None
    assert check_value("time", "06:00:30", snapshot) == (Rejection.WRONG_TYPE, "")
    assert check_value("time", "25:00", snapshot) == (Rejection.WRONG_TYPE, "")
    assert check_value("time", 600.0, snapshot) == (Rejection.WRONG_TYPE, "")


async def test_fractional_step_is_respected() -> None:
    h = Harness()
    await h.write("number.deye_grid_charge_battery_current", 133.5)
    assert await rejected(h, "number.deye_grid_charge_battery_current", 133.3) is (
        Rejection.OUT_OF_RANGE
    )


async def test_daily_limit_resets_on_the_next_day() -> None:
    h = Harness()
    for _ in range(3):
        await h.write("switch.deye_solar_export", True)
    assert await rejected(h, "switch.deye_solar_export", True) is Rejection.DAILY_LIMIT
    h.now += timedelta(minutes=15)  # past midnight
    await h.write("switch.deye_solar_export", True)
    assert h.guard.sent_today == 1


async def test_budget_keeps_room_for_a_rollback() -> None:
    # 17.12 review (D-155): a transaction must not start when the limit could cut off the
    # rollback of its own writes; one write needs two places (the write and its undo).
    h = Harness()  # limit 3
    assert h.guard.has_budget(1)
    assert not h.guard.has_budget(2)
    await h.write("switch.deye_solar_export", True)
    assert h.guard.has_budget(1)
    await h.write("switch.deye_solar_export", True)
    assert not h.guard.has_budget(1)
    assert h.guard.has_budget(0)


async def test_write_count_survives_a_restart_of_the_same_day_only() -> None:
    h = Harness()
    await h.write("switch.deye_solar_export", True)
    day, count = h.guard.counter
    assert (day, count) == (h.now.date(), 1)
    restarted = Harness()
    restarted.guard.restore_counter(day, 3)
    assert await rejected(restarted, "switch.deye_solar_export", True) is Rejection.DAILY_LIMIT
    other = Harness()
    other.guard.restore_counter(day - timedelta(days=1), 3)  # yesterday's count: dropped
    assert other.guard.sent_today == 0
    other.guard.restore_counter(day, 0)  # never lowers today's count
    await other.write("switch.deye_solar_export", True)
    other.guard.restore_counter(day, 0)
    assert other.guard.sent_today == 1


async def test_dry_run_sink_refuses_everything() -> None:
    h = Harness(DryRunSink())
    assert await rejected(h, "number.deye_prog1_capacity", 30.0) is Rejection.DRY_RUN
    assert [e.outcome for e in h.events] == ["dry_run"]


async def test_sink_failure_is_wrapped_and_audited() -> None:
    sink = RecordingSink()
    sink.error = RuntimeError("mqtt down")
    h = Harness(sink)
    assert await rejected(h, "number.deye_prog1_capacity", 30.0) is Rejection.SINK_ERROR
    assert "mqtt down" in h.events[-1].detail


# ── HA sink (D-094): real service calls, exercised only on mocked services ─────


async def test_ha_sink_calls_the_write_service_of_each_domain(hass: HomeAssistant) -> None:
    numbers = async_mock_service(hass, "number", "set_value")
    selects = async_mock_service(hass, "select", "select_option")
    switch_on = async_mock_service(hass, "switch", "turn_on")
    switch_off = async_mock_service(hass, "switch", "turn_off")
    times = async_mock_service(hass, "time", "set_value")
    sink = HaServiceSink(hass)
    await sink.async_write(WriteRequest("t", "time.inverter_program_1_time", "05:30:00"))
    assert [c.data for c in times] == [
        {"entity_id": "time.inverter_program_1_time", "time": "05:30:00"}
    ]
    await sink.async_write(WriteRequest("soc", "number.deye_prog1_capacity", 35.0))
    await sink.async_write(WriteRequest("charge", "select.deye_prog1_charge", "Allow Grid"))
    await sink.async_write(WriteRequest("export", "switch.deye_solar_export", True))
    await sink.async_write(WriteRequest("export", "switch.deye_solar_export", False))
    assert [c.data for c in numbers] == [{"entity_id": "number.deye_prog1_capacity", "value": 35.0}]
    assert [c.data for c in selects] == [
        {"entity_id": "select.deye_prog1_charge", "option": "Allow Grid"}
    ]
    assert len(switch_on) == len(switch_off) == 1


async def test_ha_sink_refuses_a_value_of_the_wrong_type(hass: HomeAssistant) -> None:
    calls = async_mock_service(hass, "number", "set_value")
    with pytest.raises(GuardRejected) as err:
        await HaServiceSink(hass).async_write(
            WriteRequest("soc", "number.deye_prog1_capacity", "35")
        )
    assert err.value.reason is Rejection.WRONG_TYPE
    assert not calls


async def test_hanging_service_times_out_as_a_sink_error(hass: HomeAssistant) -> None:
    # 20.12 review: a blocking call without a timeout held the lock (and the 60 s check)
    # forever when the inverter's integration hung.
    release = asyncio.Event()

    async def hang(_call: ServiceCall) -> None:
        await release.wait()

    hass.services.async_register("number", "set_value", hang)
    h = Harness(sink=HaServiceSink(hass, timeout=0.05))
    assert await rejected(h, "number.deye_prog1_capacity", 30.0) is Rejection.SINK_ERROR
    assert (h.events[-1].outcome, h.events[-1].detail) == (Rejection.SINK_ERROR.value, "timeout")
    release.set()


async def test_failing_service_is_a_sink_error(hass: HomeAssistant) -> None:
    # No service registered: HA raises, the guard records sink_error and re-raises.
    h = Harness(sink=HaServiceSink(hass))
    assert await rejected(h, "number.deye_prog1_capacity", 30.0) is Rejection.SINK_ERROR
    assert h.events[-1].outcome == Rejection.SINK_ERROR.value
