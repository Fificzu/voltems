"""ToU transaction on the simulator: commit, refusals, timeouts and rollback (E4a: no HA)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.voltems.executor.guard import (
    DryRunSink,
    Guard,
    GuardEvent,
    TransactionLock,
    WriteSink,
)
from custom_components.voltems.executor.tou_writer import (
    ToUWriter,
    TxnResult,
    TxnStatus,
    plan_field_writes,
)
from custom_components.voltems.planner.model import SlotCharge, ToUProgram, ToUSlot

from ..fakes.fake_inverter import FakeInverter


def program(*slots: tuple[str, int, SlotCharge]) -> ToUProgram:
    result = []
    for time, soc, charge in slots:
        hour, minute = time.split(":")
        result.append(ToUSlot(int(hour) * 60 + int(minute), soc, 8000, charge))
    return ToUProgram(tuple(result))


G, N = SlotCharge.GRID, SlotCharge.NONE
# Before an external change of 31.10.2026 and after it (today's physical program).
BEFORE = program(
    ("0:00", 100, G), ("1:00", 85, G), ("6:00", 20, N), ("13:00", 20, N), ("17:00", 20, N),
    ("21:00", 100, G),
)  # fmt: skip
CURRENT_PROGRAM = program(
    ("0:00", 100, G), ("6:00", 20, N), ("9:00", 20, N), ("13:00", 20, N), ("17:00", 20, N),
    ("21:00", 100, G),
)  # fmt: skip


class Rig:
    def __init__(
        self,
        start: ToUProgram,
        *,
        sink: WriteSink | None = None,
        timeout: float = 0.2,
        delay: float = 0.0,
        window_delay: float = 0.0,
        free_times: bool = False,
    ) -> None:
        self.inverter = FakeInverter(
            start, delay=delay, window_delay=window_delay, free_times=free_times
        )
        self.lock = TransactionLock()
        self.events: list[GuardEvent] = []
        self.guard = Guard(
            sink=sink or self.inverter,
            lookup=self.inverter.read,
            allowed=lambda _: True,
            control_enabled=lambda: True,
            lock=self.lock,
            now=lambda: datetime(2026, 11, 5, 12),
            on_event=self.events.append,
        )
        self.writer = ToUWriter(
            guard=self.guard,
            lock=self.lock,
            io=self.inverter,
            entities=self.inverter.entities,
            readback_timeout=timeout,
        )

    async def write(self, target: ToUProgram) -> TxnResult:
        result = await self.writer.async_write(target)
        await self.inverter.async_idle()
        assert self.lock.active is None
        return result


async def test_commits_external_change_with_minimal_writes() -> None:
    rig = Rig(BEFORE, delay=0.005, window_delay=0.01)
    result = await rig.write(CURRENT_PROGRAM)
    assert result.status is TxnStatus.COMMITTED
    assert rig.inverter.program() == CURRENT_PROGRAM
    # 2 start times + prog2 SOC + prog2 charge; nothing else touched.
    assert sorted(w.field for w in result.written) == [
        "prog2_capacity",
        "prog2_charge",
        "prog2_time",
        "prog3_time",
    ]
    fields = [w.field for w in result.written]
    assert fields.index("prog3_time") < fields.index("prog2_capacity")  # times first
    assert all(e.outcome == "sent" for e in rig.events)


async def test_equal_program_writes_nothing() -> None:
    rig = Rig(CURRENT_PROGRAM)
    assert (await rig.write(CURRENT_PROGRAM)).status is TxnStatus.NOTHING_TO_DO
    assert not rig.inverter.calls


async def test_busy_lock_refuses() -> None:
    rig = Rig(CURRENT_PROGRAM)
    rig.lock.begin("other")
    assert (await rig.writer.async_write(BEFORE)) == TxnResult(TxnStatus.REJECTED, "busy")


async def test_incomplete_readback_refuses_before_any_write() -> None:
    rig = Rig(BEFORE)
    rig.inverter.set_state("number.deye_prog4_power", "unavailable")
    result = await rig.write(CURRENT_PROGRAM)
    assert result == TxnResult(TxnStatus.REJECTED, "readback_incomplete")
    assert not rig.inverter.calls


async def test_transaction_without_room_for_its_rollback_writes_nothing() -> None:
    # 17.12 review: with two writes left the 4-write change wrote two fields, then the limit
    # refused the third and both undos: FAILED, a program neither old nor new (D-155).
    rig = Rig(BEFORE)
    rig.guard._daily_limit = 7  # 4 writes + 4 undos do not fit
    result = await rig.write(CURRENT_PROGRAM)
    assert result == TxnResult(TxnStatus.REJECTED, "daily_limit")
    assert not rig.inverter.calls
    assert rig.inverter.program() == BEFORE
    rig.guard._daily_limit = 8
    assert (await rig.write(CURRENT_PROGRAM)).status is TxnStatus.COMMITTED


async def test_dry_run_sink_leaves_the_inverter_untouched() -> None:
    rig = Rig(BEFORE, sink=DryRunSink())
    result = await rig.write(CURRENT_PROGRAM)
    assert result == TxnResult(TxnStatus.REJECTED, "dry_run")
    assert rig.inverter.program() == BEFORE
    assert not rig.inverter.calls


async def test_refusal_mid_transaction_rolls_back() -> None:
    rig = Rig(BEFORE, delay=0.002)
    rig.inverter.reject.add("select.deye_prog2_charge")  # last planned write
    result = await rig.write(CURRENT_PROGRAM)
    assert result.status is TxnStatus.ROLLED_BACK
    assert result.reason == "sink_error"
    assert rig.inverter.program() == BEFORE
    # The failed call counts as possibly written (20.12 review): rolled back with the others.
    assert len(result.rolled_back) == len(result.written) == 4


async def test_service_error_after_the_value_landed_is_rolled_back() -> None:
    # 20.12 review: a service that raised after the inverter took the value was not in
    # "done", so it was never undone. Here it is the first write: before, REJECTED with the
    # value left in the inverter.
    rig = Rig(BEFORE)
    plan = plan_field_writes(BEFORE, CURRENT_PROGRAM, rig.inverter.entities)
    rig.inverter.apply_then_reject.add(plan[0].entity_id)
    result = await rig.write(CURRENT_PROGRAM)
    assert result.status is TxnStatus.ROLLED_BACK
    assert result.reason == "sink_error"
    assert rig.inverter.program() == BEFORE


async def test_readback_timeout_rolls_back() -> None:
    rig = Rig(BEFORE, timeout=0.05)
    rig.inverter.ignore.add("number.deye_prog2_capacity")
    result = await rig.write(CURRENT_PROGRAM)
    assert result.status is TxnStatus.ROLLED_BACK
    assert result.reason == "readback_timeout"
    assert rig.inverter.program() == BEFORE


async def test_failed_rollback_is_reported_as_failed() -> None:
    rig = Rig(BEFORE)
    rig.inverter.fail_after = 3  # third write ok, everything after (incl. rollback) fails
    result = await rig.write(CURRENT_PROGRAM)
    assert result.status is TxnStatus.FAILED
    # The three written fields could not be undone; only the failed call (never landed) is
    # "rolled back" (it already shows its old value).
    assert result.rolled_back == result.written[3:]
    assert rig.inverter.program() != BEFORE


async def test_slow_window_republish_is_waited_for() -> None:
    rotated = program(
        ("6:00", 20, N), ("10:00", 20, N), ("14:00", 20, N), ("18:00", 20, N),
        ("22:00", 20, N), ("2:00", 20, N),
    )  # fmt: skip
    start = replace(
        rotated, slots=tuple(replace(s, start_min=i * 240) for i, s in enumerate(rotated.slots))
    )
    rig = Rig(start, delay=0.002, window_delay=0.02)
    result = await rig.write(rotated)
    assert result.status is TxnStatus.COMMITTED
    assert rig.inverter.program() == rotated


# 18.11.2026 22:32: the program in force and the edited draft (D-128).
EVENING = program(
    ("2:00", 100, G), ("6:00", 100, N), ("8:00", 20, N), ("21:00", 28, N), ("22:00", 41, G),
    ("23:00", 41, N),
)  # fmt: skip
EDITED = program(
    ("0:00", 72, G), ("4:00", 85, G), ("5:00", 100, G), ("6:00", 100, N), ("15:00", 20, N),
    ("23:00", 56, G),
)  # fmt: skip


async def test_stale_windows_stop_before_the_dependent_write() -> None:
    """The add-on never republishes windows: prog3 is not written, the rest is restored."""
    rig = Rig(EVENING, timeout=0.05)
    rig.inverter.stale_windows = True
    result = await rig.write(EDITED)
    assert result.status is TxnStatus.ROLLED_BACK
    assert result.reason == "time_window_stale"
    # prog1 and prog2 fit the windows on offer; prog3 needs prog2's new window.
    assert [w.field for w in result.written] == ["prog1_time", "prog2_time"]
    assert [w.field for w in result.rolled_back] == ["prog1_time", "prog2_time"]
    assert rig.inverter.program() == EVENING
    assert "select.deye_prog3_time" not in {c.entity_id for c in rig.inverter.calls}
    assert all(e.outcome == "sent" for e in rig.events)  # no pointless guard refusal


async def test_windows_republished_late_still_commit() -> None:
    """Each start time waits for its window (on the add-on ~10 s, here scaled down)."""
    rig = Rig(EVENING, delay=0.002, window_delay=0.03, timeout=0.3)
    result = await rig.write(EDITED)
    assert result.status is TxnStatus.COMMITTED
    assert rig.inverter.program() == EDITED


quarters = st.integers(0, 95).map(lambda q: q * 15)
programs = st.builds(
    lambda times, socs, charges: ToUProgram(
        tuple(ToUSlot(t, s, 8000, c) for t, s, c in zip(sorted(times), socs, charges, strict=True))
    ),
    st.lists(quarters, min_size=6, max_size=6, unique=True),
    st.lists(st.integers(15, 100), min_size=6, max_size=6),
    st.lists(st.sampled_from([G, N]), min_size=6, max_size=6),
)


@settings(max_examples=60, deadline=None)
@given(start=programs, target=programs, fail_at=st.none() | st.integers(0, 20))
def test_any_change_commits_or_restores_the_start(
    start: ToUProgram, target: ToUProgram, fail_at: int | None
) -> None:
    async def run() -> None:
        rig = Rig(start)
        rig.inverter.fail_after = fail_at
        result = await rig.write(target)
        if result.status in (TxnStatus.COMMITTED, TxnStatus.NOTHING_TO_DO):
            assert rig.inverter.program() == target
        elif fail_at is not None and result.status is TxnStatus.FAILED:
            pass  # rollback writes fail too: reported, nothing to assert about the state
        else:
            assert result.status in (TxnStatus.ROLLED_BACK, TxnStatus.REJECTED)
            assert rig.inverter.program() == start

    asyncio.run(run())


# ── ha-solarman / ESPHome: free start times, a switch for grid charge, Sell (D-158) ─────


async def test_free_times_and_switch_charge_commit() -> None:
    rig = Rig(CURRENT_PROGRAM, free_times=True)
    result = await rig.write(BEFORE)

    assert result.status is TxnStatus.COMMITTED
    assert rig.inverter.program() == BEFORE
    calls = {c.entity_id: c.value for c in rig.inverter.calls}
    assert calls["time.deye_time_of_use_2_start"] == "01:00:00"
    assert calls["switch.deye_time_of_use_2_grid_charge"] is True
    assert not any("_sell" in c.entity_id for c in rig.inverter.calls)


async def test_value_a_switch_cannot_hold_writes_nothing() -> None:
    rig = Rig(CURRENT_PROGRAM, free_times=True)
    first = CURRENT_PROGRAM.slots[0]
    target = ToUProgram((replace(first, charge=SlotCharge.GEN), *CURRENT_PROGRAM.slots[1:]))

    result = await rig.write(target)

    assert (result.status, result.reason) == (TxnStatus.REJECTED, "not_an_option")
    assert rig.inverter.calls == []


async def test_slot_selling_blocks_the_program() -> None:
    rig = Rig(CURRENT_PROGRAM, free_times=True)
    sell = rig.inverter.entities.slots[2].sell
    assert sell is not None
    rig.inverter.set_state(sell, "on")

    result = await rig.write(BEFORE)

    assert (result.status, result.reason) == (TxnStatus.REJECTED, "tou_sell_active")
    assert rig.inverter.calls == []

    rig.inverter.set_state(sell, "unavailable")  # unreadable Sell: fail-closed too
    result = await rig.write(BEFORE)
    assert (result.status, result.reason) == (TxnStatus.REJECTED, "readback_incomplete")
    assert rig.inverter.calls == []
