"""Day schedule -> ToU program + runtime parameters."""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise

from hypothesis import given, settings
from hypothesis import strategies as st
import pytest

from custom_components.voltems.adapter.capabilities import Capabilities
from custom_components.voltems.planner.compiler import (
    compile_runtime,
    compile_tou,
    hour_ranges,
    program_covers,
)
from custom_components.voltems.planner.model import (
    DaySchedule,
    HourSetting,
    Installation,
    Limits,
    Mode,
    PvExport,
    SlotCharge,
    ToUProgram,
    ToUSlot,
    WorkMode,
    format_hmm,
    parse_hmm,
)

CAPS = Capabilities(tou_slots=6, time_step_min=15, time_window_constrained=True, soc_min=15)
INSTALL = Installation(normal_variant=WorkMode.ZERO_EXPORT_LOAD, slot_power_w=8000)
LIMITS = Limits(
    soc_min=15,
    charge_current_max_a=240,
    discharge_current_max_a=240,
    grid_charge_current_max_a=185,
    export_limit_max_w=12000,
)

NORMAL = HourSetting(
    mode=Mode.NORMAL,
    tou_soc=20,
    charge_current_a=180,
    discharge_current_a=180,
    export_limit_w=7500,
    min_sell_price=1.1,
)
CHARGE = replace(NORMAL, mode=Mode.CHARGE, tou_soc=100, grid_charge=True, grid_charge_current_a=100)
SELL = replace(NORMAL, mode=Mode.SELL, sell_stop_soc=40)


def day(*parts: tuple[int, int, HourSetting]) -> DaySchedule:
    """Hours [start, end) -> setting; the rest NORMAL."""
    hours = [NORMAL] * 24
    for start, end, setting in parts:
        for h in range(start, end):
            hours[h] = setting
    return DaySchedule(tuple(hours))


# A reference plan: charge 0-6 and 21-24, sell 17-18, normal otherwise.
REF_DAY = day((0, 6, CHARGE), (17, 18, SELL), (21, 24, CHARGE))
REF_PHYSICAL = ToUProgram(
    tuple(
        ToUSlot(start, soc, 8000, charge)
        for start, soc, charge in [
            (0, 100, SlotCharge.GRID),
            (360, 20, SlotCharge.NONE),
            (540, 20, SlotCharge.NONE),
            (780, 20, SlotCharge.NONE),
            (1020, 20, SlotCharge.NONE),
            (1260, 100, SlotCharge.GRID),
        ]
    )
)


def test_hmm_round_trip() -> None:
    assert format_hmm(0) == "0:00"
    assert format_hmm(21 * 60 + 15) == "21:15"
    assert parse_hmm("6:00") == 360
    assert parse_hmm("06:45") == 405
    for bad in ("24:00", "6:60", "6", "x:00", ""):
        assert parse_hmm(bad) is None
    with pytest.raises(ValueError, match="out of range"):
        format_hmm(1440)


def test_schedule_needs_24_hours() -> None:
    with pytest.raises(ValueError, match="24 hours"):
        DaySchedule((NORMAL,) * 23)


def test_sell_hour_shares_the_normal_slot() -> None:
    # Selling is a global work mode (runtime), not a slot property (D-059).
    ranges = hour_ranges(REF_DAY)
    # 21-6 is one range over midnight (D-064).
    assert [(r.start_min // 60, r.end_min // 60) for r in ranges] == [(6, 21), (21, 30)]


def test_reference_day_compiles_to_the_physical_program() -> None:
    result = compile_tou(
        REF_DAY, installation=INSTALL, limits=LIMITS, capabilities=CAPS, current=REF_PHYSICAL
    )
    assert result.ok
    # Splits reuse the inverter's existing boundaries (9:00, 13:00, 17:00): zero writes.
    assert result.program == REF_PHYSICAL


def test_without_current_program_the_longest_range_is_halved() -> None:
    # Slot 6 (21:00) runs over midnight to slot 1 (1:30): the day is always closed.
    result = compile_tou(REF_DAY, installation=INSTALL, limits=LIMITS, capabilities=CAPS)
    assert result.program is not None
    assert [format_hmm(t) for t in result.program.times] == [
        "1:30",
        "6:00",
        "9:45",
        "13:30",
        "17:15",
        "21:00",
    ]
    assert program_covers(result.program, REF_DAY)


def test_too_many_ranges_lists_them() -> None:
    other = replace(NORMAL, tou_soc=50)
    schedule = day(*((h, h + 1, other) for h in range(0, 14, 2)))  # 14 alternating ranges
    result = compile_tou(schedule, installation=INSTALL, limits=LIMITS, capabilities=CAPS)
    assert not result.ok
    (issue,) = result.issues
    assert issue.code == "too_many_ranges"
    assert issue.params == {"count": len(hour_ranges(schedule)), "max": 6}
    assert issue.hours[:3] == (0, 1, 2)


def test_value_issues_are_grouped_per_problem() -> None:
    bad_soc = replace(NORMAL, tou_soc=10)
    no_current = replace(CHARGE, grid_charge_current_a=None)
    low_stop = replace(SELL, tou_soc=30, sell_stop_soc=20)
    schedule = day((0, 2, bad_soc), (2, 3, no_current), (5, 6, low_stop))
    result = compile_tou(schedule, installation=INSTALL, limits=LIMITS, capabilities=CAPS)
    codes = {i.code: i.hours for i in result.issues}
    assert codes == {
        "soc_out_of_range": (0, 1),
        "grid_charge_current_missing": (2,),
        "sell_stop_soc_below_floor": (5,),
    }
    assert result.program is None


def test_unknown_limits_skip_max_checks() -> None:
    huge = replace(NORMAL, charge_current_a=999, export_limit_w=99999)
    result = compile_tou(
        day((0, 24, huge)), installation=INSTALL, limits=Limits(soc_min=15), capabilities=CAPS
    )
    assert result.ok


def test_charge_without_grid_uses_a_none_slot() -> None:
    pv_only = replace(CHARGE, grid_charge=False)
    result = compile_tou(
        day((10, 14, pv_only)), installation=INSTALL, limits=LIMITS, capabilities=CAPS
    )
    assert result.program is not None
    assert {s.charge for s in result.program.slots} == {SlotCharge.NONE}
    assert {s.power_w for s in result.program.slots} == {8000}


def test_unchanged_wrapped_program_compiles_without_writes() -> None:
    wrapped = ToUProgram(
        tuple(
            ToUSlot(t, soc, 8000, charge)
            for t, soc, charge in [
                (360, 20, SlotCharge.NONE),
                (540, 20, SlotCharge.NONE),
                (780, 20, SlotCharge.NONE),
                (1020, 20, SlotCharge.NONE),
                (1140, 20, SlotCharge.NONE),
                (1260, 100, SlotCharge.GRID),
            ]
        )
    )
    result = compile_tou(
        REF_DAY, installation=INSTALL, limits=LIMITS, capabilities=CAPS, current=wrapped
    )
    assert result.program == wrapped


def test_slot_at_wraps_and_skips_empty_slots() -> None:
    program = ToUProgram(
        tuple(ToUSlot(t, 20, 0, SlotCharge.NONE) for t in (360, 360, 540, 780, 1020, 1260))
    )
    assert program.slot_at(0) == 5  # before slot 1 -> last slot (wraps)
    assert program.slot_at(360) == 1  # slot 1 has zero length
    assert program.slot_at(1439) == 5


# ── runtime ─────────────────────────────────────────────────────────────


def prices(value: float | None = 1.5, **overrides: float | None) -> list[float | None]:
    result: list[float | None] = [value] * 24
    for key, price in overrides.items():
        result[int(key[1:])] = price
    return result


def test_runtime_sell_and_normal() -> None:
    states = compile_runtime(REF_DAY, installation=INSTALL, sell_prices=prices())
    sell, normal, charge = states[17], states[12], states[22]
    assert sell.work_mode is WorkMode.SELLING_FIRST
    assert sell.solar_export
    assert sell.sell_stop_soc == 40
    assert normal.work_mode is WorkMode.ZERO_EXPORT_LOAD
    assert normal.solar_export  # by_price, 1.5 >= 1.1
    assert normal.grid_charge_current_a is None
    assert charge.grid_charge_current_a == 100
    assert all(s.grid_charge_enabled for s in states)


def test_runtime_blocks_sell_below_threshold_and_on_unknown_price() -> None:
    states = compile_runtime(REF_DAY, installation=INSTALL, sell_prices=prices(h17=0.9))
    assert states[17].work_mode is WorkMode.ZERO_EXPORT_LOAD
    assert states[17].sell_blocked
    assert not states[17].solar_export
    assert not states[17].price_unknown
    assert states[17].sell_stop_soc is None

    states = compile_runtime(REF_DAY, installation=INSTALL, sell_prices=prices(h17=None))
    assert states[17].sell_blocked
    assert states[17].price_unknown


def test_runtime_pv_export_modes() -> None:
    always = replace(NORMAL, pv_export=PvExport.ALWAYS)
    never = replace(NORMAL, pv_export=PvExport.NEVER)
    no_threshold = replace(NORMAL, min_sell_price=None)
    schedule = day((0, 1, always), (1, 2, never), (2, 3, no_threshold))
    states = compile_runtime(
        schedule, installation=INSTALL, sell_prices=prices(None, h2=0.0, h3=0.5)
    )
    assert states[0].solar_export  # unknown price does not matter for ALWAYS
    assert not states[0].price_unknown
    assert not states[1].solar_export
    assert not states[2].solar_export  # zero price: exporting earns nothing
    assert not states[3].solar_export  # 0.5 < 1.1
    assert states[4].price_unknown
    assert not states[4].solar_export
    assert not any(s.grid_charge_enabled for s in states)


def test_runtime_ct_variant() -> None:
    install = Installation(normal_variant=WorkMode.ZERO_EXPORT_CT, slot_power_w=5000)
    states = compile_runtime(REF_DAY, installation=install, sell_prices=prices())
    assert states[0].work_mode is WorkMode.ZERO_EXPORT_CT


def test_installation_rejects_selling_first_as_normal() -> None:
    with pytest.raises(ValueError, match="variant"):
        Installation(normal_variant=WorkMode.SELLING_FIRST, slot_power_w=8000)


# ── properties ──────────────────────────────────────────────────────────

hour_settings = st.builds(
    lambda mode, soc, grid: HourSetting(
        mode=mode,
        tou_soc=soc,
        charge_current_a=100,
        discharge_current_a=100,
        export_limit_w=5000,
        grid_charge=grid,
        grid_charge_current_a=50,
    ),
    st.sampled_from(list(Mode)),
    st.sampled_from([20, 50, 100]),
    st.booleans(),
)


@st.composite
def schedules(draw: st.DrawFn) -> DaySchedule:
    # A few blocks, so both outcomes (<= 6 and > 6 ranges) are common.
    cuts = sorted(draw(st.lists(st.integers(1, 23), max_size=9, unique=True)))
    bounds = [0, *cuts, 24]
    hours: list[HourSetting] = []
    for start, end in pairwise(bounds):
        hours.extend([draw(hour_settings)] * (end - start))
    return DaySchedule(tuple(hours))


programs = st.lists(
    st.integers(0, 95).map(lambda q: q * 15), min_size=6, max_size=6, unique=True
).map(lambda ts: ToUProgram(tuple(ToUSlot(t, 20, 0, SlotCharge.NONE) for t in sorted(ts))))


@settings(max_examples=300)
@given(schedule=schedules(), current=st.none() | programs)
def test_compiled_program_is_equivalent_or_rejected(
    schedule: DaySchedule, current: ToUProgram | None
) -> None:
    result = compile_tou(
        schedule, installation=INSTALL, limits=LIMITS, capabilities=CAPS, current=current
    )
    count = len(hour_ranges(schedule))
    if count > 6:
        assert not result.ok
        assert [i.code for i in result.issues] == ["too_many_ranges"]
        return
    program = result.program
    assert program is not None
    times = program.times
    assert len(times) == 6
    assert list(times) == sorted(set(times))  # strictly increasing from slot 1 to slot 6
    assert all(t % 15 == 0 for t in times)
    assert program_covers(program, schedule)


@settings(max_examples=300)
@given(schedule=schedules())
def test_recompiling_against_the_own_program_changes_nothing(schedule: DaySchedule) -> None:
    first = compile_tou(schedule, installation=INSTALL, limits=LIMITS, capabilities=CAPS)
    if first.program is None:
        return
    again = compile_tou(
        schedule, installation=INSTALL, limits=LIMITS, capabilities=CAPS, current=first.program
    )
    assert again.program == first.program


def test_runtime_sell_needs_the_sale_margin_too() -> None:
    """D-130: a Manual Sell hour also needs its floor (what the kWh sold costs, plus the margin)."""
    above_threshold = prices(h17=1.3)  # >= the Sell profile's 1.1

    def floors(at17: float | None) -> list[float | None]:
        result: list[float | None] = [0.0] * 24
        result[17] = at17
        return result

    states = compile_runtime(
        REF_DAY, installation=INSTALL, sell_prices=above_threshold, sell_floors=floors(1.4)
    )
    assert states[17].sell_blocked
    assert not states[17].price_unknown
    assert states[17].work_mode is WorkMode.ZERO_EXPORT_LOAD

    states = compile_runtime(
        REF_DAY, installation=INSTALL, sell_prices=above_threshold, sell_floors=floors(1.2)
    )
    assert states[17].work_mode is WorkMode.SELLING_FIRST

    # No BUY price, no cost of the kWh sold: fail closed.
    states = compile_runtime(
        REF_DAY, installation=INSTALL, sell_prices=above_threshold, sell_floors=floors(None)
    )
    assert states[17].sell_blocked
    assert states[17].price_unknown
    assert states[12].work_mode is WorkMode.ZERO_EXPORT_LOAD  # Normal hours are untouched
    assert states[12].solar_export
