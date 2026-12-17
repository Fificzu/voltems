"""Smaller fixes from the planner review (D-157)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.voltems.auto_plan import Adopted, Computed, _expected_now
from custom_components.voltems.planner.auto import Plan, PlannedHour, _reserve_served
from custom_components.voltems.planner.dp import Step
from custom_components.voltems.planner.model import DaySchedule
from custom_components.voltems.planner.simulate import Action, HourResult
from custom_components.voltems.planner.strategies import ArbitrageMode, Strategy

from .test_auto import PROFILES, TZ, horizon, next_window, plan

HOUR = datetime(2026, 12, 14, 14, tzinfo=UTC)


def test_sale_does_not_need_the_pv_export_threshold() -> None:
    # PV export in normal work from 1.50 zl, battery sales from 1.10 zl: 1.30 at 18:00 is a
    # sale for the runtime (its Sell hour checks only its own threshold), so the plan sells.
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = horizon(monday, 24, load=0.5, sell_at={18: 1.3})
    nxt = next_window(datetime(2026, 11, 10, 0, tzinfo=TZ))
    p = plan(90, rows, nxt, min_export_price=1.5, sell_margin_pln_kwh=0.0)
    sale = next(h for h in p.hours if h.start.astimezone(TZ).hour == 18)
    assert sale.action is Action.BATTERY_SELL


def _hour(start: datetime, fraction: float = 1.0, soc: float = 40.0) -> PlannedHour:
    return PlannedHour(
        start=start,
        action=Action.GRID_CHARGE,
        level=1.0,
        soc_start=soc,
        soc_end=soc + 15,
        buy=0.6,
        sell=0.3,
        sell_estimated=False,
        pv=0.0,
        load=0.5,
        grid_import=3.0,
        grid_export=0.0,
        cost=1.8,
        reason="grid_charge",
        fraction=fraction,
    )


def _plan(created: datetime, *hours: PlannedHour) -> Plan:
    return Plan(created, Strategy.MAX_PROFIT, ArbitrageMode.OFF, hours, 0.0, 0.0)


def test_plan_made_within_the_hour_expects_soc_from_that_moment() -> None:
    # Adopted at 14:45 with 40 %, 55 % expected at 15:00: at 14:46 the line gives 41 %, not
    # the 51.5 % of a line from the hour's start.
    made = HOUR + timedelta(minutes=45)
    computed = Computed(
        plan=_plan(made, _hour(HOUR, fraction=0.25), _hour(HOUR + timedelta(hours=1), soc=55.0)),
        schedule=DaySchedule((PROFILES.normal,) * 24),
        merges=0,
        loss=0.0,
        v_term=0.0,
        planned_at=0.0,
    )
    expected = computed.expected_soc()
    assert expected == {made.isoformat(): 40.0, (HOUR + timedelta(hours=1)).isoformat(): 55.0}
    adopted = Adopted(computed.schedule, "key", expected)
    now = _plan(HOUR + timedelta(minutes=46), _hour(HOUR, fraction=14 / 60))
    assert _expected_now(adopted, now) == pytest.approx(41.0)


def test_hour_start_points_keep_the_line_from_the_hour_start() -> None:
    points = {HOUR.isoformat(): 40.0, (HOUR + timedelta(hours=1)).isoformat(): 55.0}
    adopted = Adopted(DaySchedule((PROFILES.normal,) * 24), "key", points)
    half = _plan(HOUR + timedelta(minutes=30), _hour(HOUR, fraction=0.5))
    assert _expected_now(adopted, half) == pytest.approx(47.5)
    # Nothing known about this hour: no expectation (no drift), as before.
    later = _plan(HOUR + timedelta(hours=3), _hour(HOUR + timedelta(hours=3)))
    assert _expected_now(adopted, later) is None


def test_single_window_takes_the_cheapest_zone_of_the_whole_horizon() -> None:
    # Consumption known only for 10:00-20:00 (all peak): the plan is cut there, yet the peak is
    # not the cheapest zone of the tariff and must not allow grid charging (D-088).
    monday = datetime(2026, 11, 9, 10, tzinfo=TZ)
    rows = horizon(monday, 30)
    rows[11:] = [replace(r, load=None) for r in rows[11:]]
    assert {r.zone for r in rows[:11]} == {"peak"}
    p = plan(
        30,
        rows,
        next_window(datetime(2026, 11, 10, 16, tzinfo=TZ)),
        arbitrage=ArbitrageMode.SINGLE,
    )
    assert len(p.hours) == 11
    assert not any(h.charge_ok for h in p.hours)
    assert Action.GRID_CHARGE not in {h.action for h in p.hours}


def _step(action: Action, discharge: float = 0.0) -> Step:
    return Step(action, 1.0, 10.0, HourResult(10.0, 0.0, 0.0, discharge, 0.0))


def test_charge_serves_a_reserve_only_if_its_energy_waits_for_it() -> None:
    charge, hold = _step(Action.GRID_CHARGE), _step(Action.HOLD)
    used = _step(Action.SELF_USE, discharge=2.0)
    # Charge, hold, reserve: the charge is for the reserve.
    assert _reserve_served(0, [charge, hold, hold], [0, 0, 50]) == 50
    # Charge, the battery covers the house, a reserve later: a charge for that use, not it.
    assert _reserve_served(0, [charge, used, hold], [0, 0, 50]) == 0
    assert _reserve_served(0, [charge, hold], [0, 0]) == 0
