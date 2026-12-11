"""Write order of ToU start times under the add-on's neighbour windows."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st
import pytest

from custom_components.voltems.executor.write_order import (
    TimeWrite,
    WriteOrderError,
    in_window,
    is_cyclic_order,
    is_valid_sequence,
    plan_time_writes,
    window_options,
)


def hm(*values: str) -> list[int]:
    result = []
    for value in values:
        hour, minute = value.split(":")
        result.append(int(hour) * 60 + int(minute))
    return result


REF_PROGRAM = hm("0:00", "6:00", "9:00", "13:00", "17:00", "21:00")


def test_window_options_match_the_live_add_on() -> None:
    # Live 5.11.2026: prog1 offers 21:00...6:00 (37 values), prog3 6:00...13:00 (29).
    prog1 = window_options(REF_PROGRAM, 0, 15)
    assert (len(prog1), prog1[0], prog1[-1]) == (37, hm("21:00")[0], hm("6:00")[0])
    assert 0 in prog1
    prog3 = window_options(REF_PROGRAM, 2, 15)
    assert (len(prog3), prog3[0], prog3[-1]) == (29, 360, 780)
    prog6 = window_options(REF_PROGRAM, 5, 15)
    assert (prog6[0], prog6[-1]) == (hm("17:00")[0], 0)


def test_in_window_is_inclusive_and_cyclic() -> None:
    assert in_window(1260, 1260, 360)
    assert in_window(360, 1260, 360)
    assert in_window(0, 1260, 360)
    assert not in_window(400, 1260, 360)
    assert in_window(100, 100, 100)
    assert not in_window(101, 100, 100)


def test_cyclic_order() -> None:
    assert is_cyclic_order(REF_PROGRAM)
    assert is_cyclic_order(hm("21:00", "1:00", "6:00", "9:00", "13:00", "17:00"))
    assert not is_cyclic_order(hm("0:00", "9:00", "6:00", "13:00", "17:00", "21:00"))


def test_equal_programs_need_no_writes() -> None:
    assert plan_time_writes(REF_PROGRAM, REF_PROGRAM) == []


def test_external_change_of_31_october() -> None:
    # A controller went 0/1/6/13/17/21 -> 0/6/9/13/17/21 in ~6 writes with detours; two suffice.
    before = hm("0:00", "1:00", "6:00", "13:00", "17:00", "21:00")
    writes = plan_time_writes(before, REF_PROGRAM)
    assert sorted(writes, key=lambda w: w.slot) == [TimeWrite(1, 360), TimeWrite(2, 540)]
    assert is_valid_sequence(before, REF_PROGRAM, writes)


def test_dominant_range_reversed() -> None:
    # Long night range becomes short and the day range long, and vice versa.
    before = hm("0:00", "1:00", "2:00", "3:00", "4:00", "5:00")
    after = hm("0:00", "19:00", "20:00", "21:00", "22:00", "23:00")
    writes = plan_time_writes(before, after)
    assert len(writes) == 5
    assert is_valid_sequence(before, after, writes)
    assert [w.slot for w in writes] == [5, 4, 3, 2, 1]


def test_shift_all_boundaries_by_hours_needs_detours_but_succeeds() -> None:
    # A rotation (every start moves forward past its neighbour) has no direct order.
    before = hm("0:00", "4:00", "8:00", "12:00", "16:00", "20:00")
    after = hm("6:00", "10:00", "14:00", "18:00", "22:00", "2:00")
    writes = plan_time_writes(before, after)
    assert len(writes) > 6
    assert is_valid_sequence(before, after, writes)


def test_slot_over_midnight() -> None:
    before = hm("21:00", "1:00", "6:00", "9:00", "13:00", "17:00")
    writes = plan_time_writes(before, REF_PROGRAM)
    assert is_valid_sequence(before, REF_PROGRAM, writes)


def test_rejects_unordered_input() -> None:
    with pytest.raises(WriteOrderError, match="cyclic"):
        plan_time_writes(hm("0:00", "9:00", "6:00", "13:00", "17:00", "21:00"), REF_PROGRAM)
    with pytest.raises(WriteOrderError, match="length"):
        plan_time_writes(REF_PROGRAM, REF_PROGRAM[:5])


def test_limit_is_enforced() -> None:
    before = hm("0:00", "4:00", "8:00", "12:00", "16:00", "20:00")
    after = hm("6:00", "10:00", "14:00", "18:00", "22:00", "2:00")
    with pytest.raises(WriteOrderError, match="within 3"):
        plan_time_writes(before, after, limit=3)


quarters = st.integers(0, 95).map(lambda q: q * 15)
increasing = st.lists(quarters, min_size=6, max_size=6, unique=True).map(sorted)


@settings(max_examples=500)
@given(current=increasing, target=increasing)
def test_increasing_programs_take_one_write_per_changed_slot(
    current: list[int], target: list[int]
) -> None:
    writes = plan_time_writes(current, target)
    assert is_valid_sequence(current, target, writes)
    changed = {i for i in range(6) if current[i] != target[i]}
    assert sorted(w.slot for w in writes) == sorted(changed)


@st.composite
def cyclic(draw: st.DrawFn) -> list[int]:
    times = sorted(draw(st.lists(quarters, min_size=6, max_size=6, unique=True)))
    shift = draw(st.integers(0, 5))
    return times[shift:] + times[:shift]


@settings(max_examples=1000)
@given(current=cyclic(), target=cyclic())
def test_any_cyclic_pair_is_solved_within_the_limit(current: list[int], target: list[int]) -> None:
    # 20 000 random pairs: never refused, at most 9 writes (5.11.2026).
    writes = plan_time_writes(current, target)
    assert len(writes) <= 12
    assert is_valid_sequence(current, target, writes)
