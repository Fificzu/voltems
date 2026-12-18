"""Grid charging and sales plan with their own profiles' limits (D-156)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

import pytest

from custom_components.voltems.planner.auto import (
    ActionLimits,
    PlannedHour,
    hour_setting,
    plan_schedule,
    schedule_cost,
)
from custom_components.voltems.planner.power import charge_kw
from custom_components.voltems.planner.simulate import Action

from .test_auto import PROFILES, SETTINGS, TZ, horizon, next_window, plan


def test_sale_exports_no_more_than_the_sell_profile_allows() -> None:
    # 3.00 zl at 18:00: the battery sells, at most the Sell profile's 3 kW (before: 7.5 kW,
    # the larger of the Sell and Normal limits).
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = horizon(monday, 24, load=0.5, sell_at={18: 3.0})
    limits = ActionLimits(charge_kw=9.0, discharge_kw=9.0, export_kw=3.0)
    p = plan(90, rows, next_window(datetime(2026, 11, 10, 0, tzinfo=TZ)), sell_limits=limits)
    sale = next(h for h in p.hours if h.start.astimezone(TZ).hour == 18)
    assert sale.action is Action.BATTERY_SELL
    assert sale.grid_export == pytest.approx(3.0, abs=1e-6)


def test_grid_charge_is_capped_by_the_charge_profile() -> None:
    # The Charge profile allows 2 kW of charging: the plan cannot use the 5 kW grid current.
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = horizon(monday, 24, load=0.5)
    limits = ActionLimits(charge_kw=2.0, discharge_kw=9.0, export_kw=7.5)
    p = plan(20, rows, next_window(datetime(2026, 11, 10, 0, tzinfo=TZ)), charge_limits=limits)
    charging = [h for h in p.hours if h.action is Action.GRID_CHARGE]
    assert charging
    assert max(h.grid_import - h.load for h in charging) == pytest.approx(2.0, abs=1e-6)


@pytest.mark.parametrize(("current_a", "voltage_v"), [(3, 45.2), (100, 53.5), (37, 51.3)])
def test_full_grid_charge_never_rounds_past_the_profile_current(
    current_a: int, voltage_v: float
) -> None:
    # Review of hacs/default#16217: the full level of the Charge profile's current must give
    # that current back, not one ampere more from float error.
    settings = replace(
        SETTINGS, voltage_v=voltage_v, max_grid_charge_kw=charge_kw(current_a, voltage_v)
    )
    start = datetime(2026, 11, 10, 2, tzinfo=TZ)
    hour = PlannedHour(
        start, Action.GRID_CHARGE, 1.0, 20.0, 60.0, 0.5, None, False, 0.0, 0.5, 5.0, 0.0, 2.5, ""
    )
    assert hour_setting(hour, PROFILES, settings).grid_charge_current_a == current_a


def test_sale_hour_keeps_the_sell_profiles_export_limit() -> None:
    profiles = replace(PROFILES, sell=replace(PROFILES.sell, export_limit_w=3000))
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = horizon(monday, 24, load=0.5, sell_at={18: 3.0})
    p = plan(90, rows, next_window(datetime(2026, 11, 10, 0, tzinfo=TZ)))
    sale = next(h for h in p.hours if h.action is Action.BATTERY_SELL)
    assert hour_setting(sale, profiles, SETTINGS).export_limit_w == 3000


def test_replay_follows_the_plan_with_different_profiles() -> None:
    # The DP and the replay of the schedule built from it use the same limits per action, so
    # with the plan's own data the schedule reaches the plan's SOC (no merging needed here).
    profiles = replace(
        PROFILES,
        sell=replace(PROFILES.sell, export_limit_w=3000),
        charge=replace(PROFILES.charge, charge_current_a=60.0),
    )
    v = SETTINGS.voltage_v
    settings = replace(
        SETTINGS,
        sell_limits=ActionLimits(180 * v / 1000, 9.0, 3.0),
        charge_limits=ActionLimits(60 * v / 1000, 9.0, 7.5),
    )
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = horizon(monday, 24, load=0.5, sell_at={18: 3.0})
    nxt = next_window(datetime(2026, 11, 10, 0, tzinfo=TZ))
    p = plan(30, rows, nxt, sell_limits=settings.sell_limits, charge_limits=settings.charge_limits)
    run = schedule_cost(plan_schedule(p, profiles, settings, TZ), p, settings, TZ)
    planned = [h.soc_start for h in p.hours]
    assert {h.action for h in p.hours} >= {Action.GRID_CHARGE, Action.BATTERY_SELL}
    assert list(run.soc_path) == pytest.approx(planned, abs=1.5)
