"""AUTO's replay of a schedule runs each hour like the inverter (D-154)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import random

import pytest

from custom_components.voltems.planner.auto import (
    Plan,
    PlannedHour,
    fit_slots,
    merge_candidates,
    schedule_cost,
)
from custom_components.voltems.planner.estimate import EstimateHour, EstimateLimits, _simulate
from custom_components.voltems.planner.model import DaySchedule, HourSetting, Mode, PvExport
from custom_components.voltems.planner.simulate import EFF_DISCHARGE, Action
from custom_components.voltems.planner.strategies import ArbitrageMode, Strategy

from .test_auto import CAPS, INSTALL, LIMITS, PROFILES, SETTINGS, TZ

START = datetime(2026, 11, 9, 0, tzinfo=TZ)  # Monday
NORMAL = replace(PROFILES.normal, tou_soc=SETTINGS.floor_soc, min_sell_price=0.2)
SELL = replace(
    PROFILES.sell,
    tou_soc=SETTINGS.floor_soc,
    export_limit_w=7500,
    sell_stop_soc=None,
    min_sell_price=SETTINGS.min_sell_price,  # 1.10
)


def replay_plan(
    *,
    soc: float = 80.0,
    load: float = 0.3,
    sell: dict[int, float | None] | None = None,
    pv: dict[int, float] | None = None,
    hours: int = 48,
) -> Plan:
    """A plan of ``hours`` from Monday 0:00 (hour index -> SELL, PV); BUY 1.00 zl."""
    rows = [
        PlannedHour(
            start=(START + timedelta(hours=i)).astimezone(UTC),
            action=Action.SELF_USE,
            level=1.0,
            soc_start=soc,
            soc_end=soc,
            buy=1.0,
            sell=(sell or {}).get(i, 0.3),
            sell_estimated=False,
            pv=(pv or {}).get(i, 0.0),
            load=load,
            grid_import=0.0,
            grid_export=0.0,
            cost=0.0,
            reason="self_use",
        )
        for i in range(hours)
    ]
    return Plan(START, Strategy.MAX_PROFIT, ArbitrageMode.OFF, tuple(rows), 0.0, 0.0)


def day(**changed: HourSetting) -> DaySchedule:
    return DaySchedule(tuple(changed.get(f"h{h}", NORMAL) for h in range(24)))


TOMORROW_PV = {24 + h: 4.0 for h in range(9, 15)}  # refills the battery before 17:00


@pytest.mark.parametrize("tomorrow", [0.4, None])
def test_template_sale_does_not_sell_tomorrow_below_the_threshold(tomorrow: float | None) -> None:
    # 17:00 sells today at 1.20 zl; the template repeats tomorrow, when 17:00 pays 0.40 zl (or is
    # unknown): the runtime keeps normal work then. The replay sold the battery there, so the
    # schedule with today's sale cost more than the one without and slot fitting dropped it.
    plan = replay_plan(sell={17: 1.2, 41: tomorrow}, pv=TOMORROW_PV)
    with_sale = schedule_cost(day(h17=SELL), plan, SETTINGS, TZ, 0.9)
    without = schedule_cost(day(), plan, SETTINGS, TZ, 0.9)
    assert with_sale.soc_path[18] < with_sale.soc_path[17] - 20  # today: sold
    drop = with_sale.soc_path[41] - with_sale.soc_path[42]
    assert drop == pytest.approx(100 * 0.3 / EFF_DISCHARGE / SETTINGS.capacity_kwh)  # house only
    assert with_sale.cost < without.cost


def test_fitting_keeps_todays_sale() -> None:
    # Ten ranges: floors just above the base one (never reached, merging them costs nothing)
    # and the sale. Before D-154 the cheapest merge was the one that dropped the sale.
    plan = replay_plan(sell={17: 1.2, 41: 0.4}, pv=TOMORROW_PV)
    floors = {f"h{h}": replace(NORMAL, tou_soc=21 + i) for i, h in enumerate((2, 4, 6, 8))}
    schedule = day(**floors, h17=replace(SELL, tou_soc=26))
    fitted = fit_slots(
        schedule,
        plan,
        settings=SETTINGS,
        tz=TZ,
        installation=INSTALL,
        limits=LIMITS,
        capabilities=CAPS,
        v_term=0.9,
    )
    assert fitted is not None
    assert fitted.merges > 0
    assert fitted.schedule.hours[17].mode is Mode.SELL


def test_charging_slot_above_its_target_covers_the_house() -> None:
    # A charge setting merged over hours already above its target: the inverter treats the
    # target as a floor and runs the house from the battery (the replay left it idle).
    charge = replace(PROFILES.charge, tou_soc=50, grid_charge=True, grid_charge_current_a=50.0)
    plan = replay_plan(soc=80.0, load=1.0, hours=24)
    run = schedule_cost(DaySchedule((charge,) * 24), plan, SETTINGS, TZ)
    assert run.soc_path[1] == pytest.approx(80 - 100 * 1.0 / EFF_DISCHARGE / 30)
    assert run.soc_end == pytest.approx(50.0, abs=0.5)  # down to the target, not below


def test_replay_limits_are_the_hours_own() -> None:
    # The hour's 20 A discharge (about 1 kW), not the Normal profile's 180 A.
    slow = replace(NORMAL, discharge_current_a=20.0)
    plan = replay_plan(soc=80.0, load=3.0, hours=24)
    run = schedule_cost(DaySchedule((slow,) * 24), plan, SETTINGS, TZ)
    kw = 20.0 * SETTINGS.voltage_v / 1000
    assert run.soc_path[1] == pytest.approx(80 - 100 * kw / EFF_DISCHARGE / 30)


def test_merge_takes_the_neighbours_hour_at_the_border() -> None:
    # 14:00 sells and 15-16 work normally on the same slot SOC: one range. Extended over 17:00
    # it must copy 16:00 (its border), not the sale at 14:00 (its first hour).
    raised = replace(NORMAL, tou_soc=40)
    schedule = day(h14=SELL, **{f"h{h}": raised for h in range(17, 24)})
    extended = [c for c in merge_candidates(schedule) if c.hours[17] != raised]
    assert extended
    assert all(c.hours[17] == NORMAL for c in extended)
    # The other way: the raised range after it gives its first hour (17:00) to the range.
    assert any(c.hours[14] == raised and c.hours[16] == raised for c in merge_candidates(schedule))


def _random_schedule(rng: random.Random) -> DaySchedule:
    hours: list[HourSetting] = []
    for _ in range(24):
        kind = rng.choice(("normal", "normal", "charge", "sell"))
        soc = rng.choice((15, 30, 50, 70, 90))
        base = replace(
            NORMAL,
            tou_soc=soc,
            discharge_current_a=rng.choice((40.0, 180.0)),
            export_limit_w=rng.choice((3000, 7500)),
            pv_export=rng.choice(list(PvExport)),
        )
        if kind == "charge":
            base = replace(base, mode=Mode.CHARGE, grid_charge=True, grid_charge_current_a=60.0)
        elif kind == "sell":
            stop = rng.choice((None, soc, soc + 10))
            base = replace(base, mode=Mode.SELL, sell_stop_soc=stop, min_sell_price=1.0)
        hours.append(base)
    return DaySchedule(tuple(hours))


@pytest.mark.parametrize("seed", range(25))
def test_auto_replay_runs_a_schedule_like_the_manual_estimate(seed: int) -> None:
    # One rule (slot.slot_run) for both simulations: on the same schedule and hours (no wear,
    # no sale floor, no terminal value, the same battery floor) they follow the same path.
    rng = random.Random(seed)
    schedule = _random_schedule(rng)
    settings = replace(SETTINGS, reserve_soc=15, wear_pln_kwh=0.0, sell_margin_pln_kwh=0.0)
    prices = [rng.choice((None, 0.0, 0.5, 1.2, 2.0)) for _ in range(30)]
    pvs = [rng.choice((0.0, 0.0, 2.0, 6.0)) for _ in range(30)]
    loads = [rng.choice((0.3, 1.0, 4.0)) for _ in range(30)]
    buys = [rng.choice((0.6, 1.2)) for _ in range(30)]
    soc = rng.choice((20.0, 55.0, 95.0))
    start = START + timedelta(hours=rng.randrange(24))
    planned = [
        PlannedHour(
            start=(start + timedelta(hours=i)).astimezone(UTC),
            action=Action.SELF_USE,
            level=1.0,
            soc_start=soc,
            soc_end=soc,
            buy=buys[i],
            sell=prices[i],
            sell_estimated=False,
            pv=pvs[i],
            load=loads[i],
            grid_import=0.0,
            grid_export=0.0,
            cost=0.0,
            reason="self_use",
        )
        for i in range(30)
    ]
    plan = Plan(start, Strategy.MAX_PROFIT, ArbitrageMode.OFF, tuple(planned), 0.0, 0.0)
    auto = schedule_cost(schedule, plan, settings, TZ)
    manual, manual_cost = _simulate(
        schedule,
        [
            EstimateHour(h.start, h.buy, h.sell, False, h.pv, h.load, sell_floor=0.0)
            for h in planned
        ],
        soc,
        EstimateLimits(capacity_kwh=30, soc_min=15, voltage_v=settings.voltage_v),
        TZ,
    )
    assert settings.floor_soc == 15
    assert list(auto.soc_path) == pytest.approx([h.soc_start for h in manual], abs=1e-6)
    assert auto.soc_end == pytest.approx(manual[-1].soc_end, abs=1e-6)
    assert auto.cost == pytest.approx(manual_cost, abs=1e-6)
