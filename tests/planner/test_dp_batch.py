"""Vectorised hour simulation equals simulate_hour; origin tracking never sells grid energy."""

from __future__ import annotations

from dataclasses import replace

from hypothesis import given, settings
from hypothesis import strategies as st
import numpy as np
import pytest

from custom_components.voltems.planner.dp import (
    G_STEP_KWH,
    STEP_KWH,
    Batch,
    DpResult,
    _interp,
    origin_step,
    simulate_batch,
)
from custom_components.voltems.planner.simulate import (
    Action,
    Battery,
    HourInputs,
    HourResult,
    origin_after,
    simulate_hour,
)

BATTERY = Battery(capacity_kwh=30, floor_kwh=6, wear_pln_kwh=0.06, sell_margin_pln_kwh=0.3)
kwh = st.floats(min_value=0, max_value=12, allow_nan=False)
price = st.floats(min_value=-0.5, max_value=3, allow_nan=False)


@st.composite
def hour_inputs(draw: st.DrawFn) -> HourInputs:
    return HourInputs(
        pv_kwh=draw(kwh),
        load_kwh=draw(kwh),
        buy=draw(price),
        sell=draw(price),
        export_allowed=draw(st.booleans()),
        max_charge_kwh=draw(st.floats(min_value=1, max_value=10)),
        max_discharge_kwh=draw(st.floats(min_value=1, max_value=10)),
        max_grid_charge_kwh=draw(st.floats(min_value=0, max_value=6)),
        max_export_kwh=draw(st.floats(min_value=0, max_value=8)),
    )


@settings(max_examples=400, deadline=None)
@given(
    e=st.floats(min_value=0, max_value=30),
    action=st.sampled_from(list(Action)),
    level=st.sampled_from([0.25, 0.5, 0.75, 1.0]),
    inputs=hour_inputs(),
)
def test_batch_matches_simulate_hour(
    e: float, action: Action, level: float, inputs: HourInputs
) -> None:
    if action is Action.HOLD:
        ref = simulate_hour(e, Action.SELF_USE, 1.0, inputs, BATTERY, floor_kwh=e)
    else:
        ref = simulate_hour(e, action, level, inputs, BATTERY)
    got = simulate_batch(np.array([[e]]), np.array([[0.0]]), action, level, inputs, BATTERY)
    assert got.e_end[0, 0] == pytest.approx(ref.e_end, abs=1e-9)
    assert got.grid_import[0, 0] == pytest.approx(ref.grid_import, abs=1e-9)
    assert got.grid_export[0, 0] == pytest.approx(ref.grid_export, abs=1e-9)
    assert got.taken[0, 0] == pytest.approx(ref.discharge, abs=1e-9)
    assert got.cost[0, 0] == pytest.approx(ref.cost, abs=1e-9)
    assert got.to_load[0, 0] == pytest.approx(ref.to_load, abs=1e-9)
    assert got.grid_charge[0, 0] == pytest.approx(ref.grid_charge, abs=1e-9)
    assert got.penalty[0, 0] == pytest.approx(ref.penalty, abs=1e-9)


@settings(max_examples=300, deadline=None)
@given(
    e=st.floats(min_value=0, max_value=30),
    action=st.sampled_from(list(Action)),
    level=st.sampled_from([0.25, 0.5, 0.75, 1.0]),
    inputs=hour_inputs(),
)
def test_sale_margin_steers_but_is_never_billed(
    e: float, action: Action, level: float, inputs: HourInputs
) -> None:
    """D-130: the margin is a penalty on battery energy sold, the money stays the same."""
    free = replace(BATTERY, sell_margin_pln_kwh=0.0)
    with_margin = simulate_hour(e, action, level, inputs, BATTERY)
    without = simulate_hour(e, action, level, inputs, free)
    assert with_margin.cost == pytest.approx(without.cost, abs=1e-9)
    assert without.penalty == 0.0
    pv_export_room = max(0.0, inputs.pv_kwh - inputs.load_kwh)
    if action is not Action.BATTERY_SELL:
        assert with_margin.penalty == 0.0  # self-use and PV export are never penalised
    else:
        battery_sold = max(
            0.0, with_margin.grid_export - min(pv_export_room, inputs.max_export_kwh)
        )
        assert with_margin.penalty == pytest.approx(0.3 * battery_sold, abs=1e-6)


@settings(max_examples=300, deadline=None)
@given(
    e=st.floats(min_value=0, max_value=30),
    g_share=st.floats(min_value=0, max_value=1),
    level=st.sampled_from([0.25, 0.5, 0.75, 1.0]),
    inputs=hour_inputs(),
)
def test_sale_never_takes_grid_energy(
    e: float, g_share: float, level: float, inputs: HourInputs
) -> None:
    g = e * g_share
    got = simulate_batch(
        np.array([[e]]),
        np.array([[g]]),
        Action.BATTERY_SELL,
        level,
        inputs,
        BATTERY,
        track_origin=True,
    )
    # Non-grid energy before the hour, after the house took grid energy first:
    house = min(max(inputs.load_kwh - inputs.pv_kwh, 0.0), inputs.max_discharge_kwh) / 0.95
    pv_part = max(0.0, e - max(g - house, 0.0) - house)
    battery_export = got.grid_export[0, 0] - min(
        max(inputs.pv_kwh - inputs.load_kwh, 0.0), inputs.max_export_kwh
    )
    assert max(battery_export, 0.0) <= pv_part * 0.95 + 1e-9
    assert got.g_end[0, 0] <= got.e_end[0, 0] + 1e-9


def _result(batch: Batch) -> HourResult:
    return HourResult(
        e_end=float(batch.e_end[0, 0]),
        grid_import=float(batch.grid_import[0, 0]),
        grid_export=float(batch.grid_export[0, 0]),
        discharge=float(batch.taken[0, 0]),
        cost=float(batch.cost[0, 0]),
        to_load=float(batch.to_load[0, 0]),
        grid_charge=float(batch.grid_charge[0, 0]),
    )


@settings(max_examples=400, deadline=None)
@given(
    e=st.floats(min_value=0, max_value=30),
    g_share=st.floats(min_value=0, max_value=1),
    action=st.sampled_from(list(Action)),
    level=st.sampled_from([0.25, 0.5, 0.75, 1.0]),
    inputs=hour_inputs(),
)
def test_origin_after_matches_the_dp_bookkeeping(
    e: float, g_share: float, action: Action, level: float, inputs: HourInputs
) -> None:
    # Replaying a DP hour (which never sells grid energy) gives the same grid energy and no sale.
    g = e * g_share
    got = simulate_batch(
        np.array([[e]]), np.array([[g]]), action, level, inputs, BATTERY, track_origin=True
    )
    floor = e if action is Action.HOLD else None
    g_end, grid_sold = origin_after(e, g, _result(got), BATTERY, floor)
    assert g_end == pytest.approx(float(got.g_end[0, 0]), abs=1e-9)
    assert grid_sold == pytest.approx(0.0, abs=1e-9)


def test_origin_after_counts_grid_energy_taken_by_a_sale() -> None:
    # 20 kWh stored, 12 of them from the grid, floor 6: only 8 kWh of PV energy may be sold.
    inputs = HourInputs(
        pv_kwh=0.0,
        load_kwh=0.0,
        buy=1.0,
        sell=3.0,
        export_allowed=True,
        max_charge_kwh=10.0,
        max_discharge_kwh=10.0,
        max_grid_charge_kwh=5.0,
        max_export_kwh=10.0,
    )
    sale = simulate_hour(20.0, Action.BATTERY_SELL, 1.0, inputs, BATTERY)
    taken = 10.0 / 0.95  # 10 kWh delivered: the inverter does not know the origin
    assert sale.discharge == pytest.approx(taken)
    g_end, grid_sold = origin_after(20.0, 12.0, sale, BATTERY)
    assert grid_sold == pytest.approx(taken - 8.0)
    assert g_end == pytest.approx(12.0 - (taken - 8.0))


def test_dp_passes_are_compared_with_the_sale_margin() -> None:
    """D-130: make_plan picks between DP passes by objective; the margin must be part of it."""
    assert DpResult((), cost=1.0, terminal_value=0.5, penalty=0.2).objective == pytest.approx(0.7)


@pytest.mark.parametrize(
    ("current_a", "voltage_v", "measured_pp"),
    [
        (100, 54.3, 16.35),  # 19.11 0:00-1:00, 52 -> 68.35 %
        (65, 53.4, 10.4),  # 16.11 0:00-4:00, 10.25 / 10.35 / 11.05 / 10.15 % an hour
    ],
)
def test_measured_charge_hours_are_replayed(
    current_a: float, voltage_v: float, measured_pp: float
) -> None:
    """D-130: grid -> SOC at 0.90 reproduces the reference nights within 1 point of SOC."""
    battery = Battery(capacity_kwh=30, floor_kwh=6)
    inputs = HourInputs(
        pv_kwh=0,
        load_kwh=0.4,
        buy=0.59,
        sell=0.6,
        export_allowed=False,
        max_charge_kwh=current_a * voltage_v / 1000,
        max_discharge_kwh=9,
        max_grid_charge_kwh=current_a * voltage_v / 1000,
        max_export_kwh=7.5,
    )
    result = simulate_hour(15.0, Action.GRID_CHARGE, 1.0, inputs, battery)
    gained_pp = 100 * (result.e_end - 15.0) / 30
    assert gained_pp == pytest.approx(measured_pp, abs=1.0)


@given(
    e=st.floats(min_value=0, max_value=10, allow_nan=False),
    share=st.floats(min_value=0, max_value=1, allow_nan=False),
)
def test_origin_interpolation_is_exact_for_a_value_linear_in_the_real_states(
    e: float, share: float
) -> None:
    # 17.12 review: a row's last grid node holds g = e (6.2 in the 6.2 kWh row), but the weight
    # assumed 6.5. A value linear in (e, g) over the real states must interpolate exactly.
    ne, ng = round(10 / STEP_KWH) + 1, int(10 // G_STEP_KWH) + 1
    e_axis = (np.arange(ne) * STEP_KWH)[:, None]
    g_state = np.minimum((np.arange(ng) * G_STEP_KWH)[None, :], e_axis)
    table = 2.0 * e_axis + 3.0 * g_state
    g = e * share
    got = float(_interp(table, np.array([[e]]), np.array([[g]]))[0, 0])
    # Within a row the grid energy is linear in the real nodes; across rows the cap moves
    # with e, so the tolerance allows the e-direction blend near the cap.
    assert got == pytest.approx(2.0 * e + 3.0 * g, abs=3.0 * STEP_KWH + 1e-9)


def test_origin_interpolation_at_the_row_cap() -> None:
    ne, ng = 63, 15  # nodes up to 7.0 kWh: the 6.2 row repeats 6.2 from node 13 on
    e_axis = (np.arange(ne) * STEP_KWH)[:, None]
    g_state = np.minimum((np.arange(ng) * G_STEP_KWH)[None, :], e_axis)
    table = 3.0 * g_state
    got = float(_interp(table, np.array([[6.2]]), np.array([[6.2]]))[0, 0])
    assert got == pytest.approx(3.0 * 6.2)  # before: 0.6 x 6.0 + 0.4 x 6.2 -> 18.24


def test_origin_grid_stays_at_half_a_kwh_up_to_40_kwh() -> None:
    # 20.12 review: the origin grid grows with the square of the capacity (100 kWh: 1.3 s).
    assert origin_step(10) == origin_step(31) == origin_step(40) == G_STEP_KWH
    assert origin_step(100) == pytest.approx(1.25)
