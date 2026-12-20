"""AUTO planner scenarios (04): real situations, checked on the decisions, not on numbers."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
import math
import random
import time
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.adapter.capabilities import Capabilities
from custom_components.voltems.auto_plan import (
    FIT_DEVIATION_PP,
    SOC_DRIFT_FORCE_PP,
    Adopted,
    adopt_reason,
    fit_notes,
)
from custom_components.voltems.planner.auto import (
    RESERVE_AT_PP,
    Plan,
    PlanError,
    PlanHourInput,
    PlannedHour,
    PlannerSettings,
    cheapest_zone_hours,
    fit_slots,
    forbidden_charge_hours,
    grid_sale_tolerance,
    hour_setting,
    make_plan,
    plan_schedule,
    schedule_cost,
    terminal_price,
)
from custom_components.voltems.planner.compiler import compile_tou, hour_ranges
from custom_components.voltems.planner.inputs import cheap_days, reserve_floors, storm_floors
from custom_components.voltems.planner.model import (
    DaySchedule,
    Installation,
    Limits,
    Mode,
    WorkMode,
)
from custom_components.voltems.planner.settings import default_profiles
from custom_components.voltems.planner.simulate import EFF_CHARGE, EFF_DISCHARGE, Action
from custom_components.voltems.planner.strategies import ArbitrageMode, Strategy, params

TZ = ZoneInfo("Europe/Warsaw")
PEAK, OFFPEAK = 1.1937, 0.5858  # Enea G12w BUY from a real invoice
SETTINGS = PlannerSettings(
    strategy=Strategy.MAX_PROFIT,
    arbitrage=ArbitrageMode.OFF,
    capacity_kwh=30,
    reserve_soc=20,
    wear_pln_kwh=0.06,
    sell_margin_pln_kwh=0.30,
    min_export_price=0.20,
    min_sell_price=1.10,
    max_charge_kw=9.0,
    max_discharge_kw=9.0,
    max_grid_charge_kw=5.0,
    max_export_kw=7.5,
    soc_min=15,
)
CAPS = Capabilities(tou_slots=6, time_step_min=15, time_window_constrained=True, soc_min=15)
INSTALL = Installation(WorkMode.ZERO_EXPORT_LOAD, 8000)
LIMITS = Limits(soc_min=15, charge_current_max_a=240, grid_charge_current_max_a=185)
PROFILES = default_profiles(
    {
        "battery_max_charge_current": 180.0,
        "battery_max_discharge_current": 180.0,
        "grid_charge_battery_current": 100.0,
        "export_limit_power": 7500.0,
    },
    reserve_soc=20,
    limits=LIMITS,
)


def g12w(local: datetime) -> float:
    weekday = local.weekday() < 5
    return PEAK if weekday and 6 <= local.hour < 21 else OFFPEAK


def horizon(
    start_local: datetime,
    hours: int,
    *,
    pv: float | list[float] = 0.0,
    load: float = 1.0,
    sell: float | None = 0.6,
    sell_at: dict[int, float] | None = None,
) -> list[PlanHourInput]:
    rows = []
    for i in range(hours):
        local = start_local + timedelta(hours=i)
        pv_kwh = pv[local.hour] if isinstance(pv, list) else pv
        price = (sell_at or {}).get(local.hour, sell)
        rows.append(
            PlanHourInput(
                start=local.astimezone(UTC),
                buy=g12w(local),
                sell=price,
                sell_estimated=False,
                pv_p10=pv_kwh * 0.5,
                pv_p50=pv_kwh,
                load=load,
                zone="offpeak" if g12w(local) == OFFPEAK else "peak",
            )
        )
    return rows


def next_window(start_local: datetime) -> list[float | None]:
    return [g12w(start_local + timedelta(hours=i)) for i in range(24)]


def plan(soc: float, rows: list[PlanHourInput], nxt: list[float | None], **kw: object) -> Plan:
    result = make_plan(rows[0].start, soc, rows, nxt, replace(SETTINGS, **kw))  # type: ignore[arg-type]
    assert isinstance(result, Plan)
    return result


def actions(p: Plan) -> list[Action]:
    return [h.action for h in p.hours]


# ── a real weekend (D-071) ─────────────────────────────────────────────


def test_no_night_charging_before_a_cheap_weekend() -> None:
    # Friday 21:00 after selling the battery down to 20 %; Saturday is off-peak all day.
    friday = datetime(2026, 11, 6, 21, tzinfo=TZ)
    rows = horizon(friday, 27, pv=0.3)
    sunday = datetime(2026, 11, 8, 0, tzinfo=TZ)
    p = plan(20, rows, next_window(sunday))
    assert Action.GRID_CHARGE not in actions(p)


def test_weekday_night_charges_for_the_peak() -> None:
    # Monday 21:00, Tuesday is a working day with the expensive 6-21 peak.
    monday = datetime(2026, 11, 9, 21, tzinfo=TZ)
    rows = horizon(monday, 27, pv=0.3)
    p = plan(20, rows, next_window(datetime(2026, 11, 11, 0, tzinfo=TZ)))
    night = [h for h in p.hours if h.start.astimezone(TZ).hour in (21, 22, 23, 0, 1, 2, 3, 4, 5)]
    assert any(h.action is Action.GRID_CHARGE for h in night)
    day = [h for h in p.hours if 6 <= h.start.astimezone(TZ).hour < 21]
    assert not any(h.action is Action.GRID_CHARGE for h in day)
    assert p.hours[-1].soc_end >= 20 - 1e-6


# ── summer and prices ───────────────────────────────────────────────────

SUNNY = [0.0] * 6 + [1, 2, 4, 6, 7, 8, 8, 7, 6, 4, 2, 1] + [0.0] * 6


def test_zero_rce_blocks_export_and_fills_the_battery() -> None:
    saturday = datetime(2026, 6, 13, 0, tzinfo=TZ)  # off-peak all day, no grid charge needed
    rows = horizon(saturday, 24, pv=SUNNY, sell=0.0)
    p = plan(30, rows, next_window(saturday + timedelta(days=1)))
    assert sum(h.grid_export for h in p.hours) == pytest.approx(0)
    assert max(h.soc_end for h in p.hours) > 90
    assert any(h.reason == "export_blocked" for h in p.hours)


def test_high_evening_sell_is_used_but_never_below_the_floor() -> None:
    weekday = datetime(2026, 6, 10, 0, tzinfo=TZ)
    rows = horizon(weekday, 24, pv=SUNNY, sell=0.4, sell_at={18: 2.2, 19: 2.4, 20: 2.1})
    p = plan(50, rows, next_window(weekday + timedelta(days=1)))
    evening = [h for h in p.hours if h.start.astimezone(TZ).hour in (18, 19, 20)]
    assert any(h.action is Action.BATTERY_SELL for h in evening)
    assert min(h.soc_end for h in p.hours) >= 20 - 1e-6
    sell_hour = next(h for h in evening if h.action is Action.BATTERY_SELL)
    assert sell_hour.reason == "battery_sell"


def test_pv_export_at_the_floor_keeps_selling_first_without_a_stop() -> None:
    # 26.11 (D-136): the battery is at its floor, the day SELL beats storing the PV for the
    # evening, so the plan exports the PV surplus ("battery_sell" selling nothing). A stop at
    # the floor would make the runtime switch to normal work at once and charge the battery.
    weekday = datetime(2026, 11, 26, 10, tzinfo=TZ)
    pv = [0.0] * 10 + [1.5, 1.6, 1.7, 1.6] + [0.0] * 10
    rows = horizon(weekday, 12, pv=pv, load=0.2, sell=1.9)
    p = plan(20, rows, next_window(datetime(2026, 11, 27, 0, tzinfo=TZ)))
    exports = [h for h in p.hours if h.reason == "pv_export"]
    assert exports
    for h in exports:
        assert h.action is Action.BATTERY_SELL
        setting = hour_setting(h, PROFILES, SETTINGS)
        assert setting.sell_stop_soc is None  # the inverter keeps the slot SOC itself
        assert setting.tou_soc == SETTINGS.floor_soc


def test_hold_reasons_name_the_real_cause() -> None:
    # Live plan of Saturday 7.11 (D-078): off-peak all day, so "later the price is higher" is
    # never true. Before the 17:00 sale the battery is held for it.
    saturday = datetime(2026, 11, 7, 14, tzinfo=TZ)
    rows = horizon(saturday, 10, load=1.0, sell=0.6, sell_at={17: 1.75})
    p = plan(50, rows, next_window(datetime(2026, 11, 8, 0, tzinfo=TZ)), wear_pln_kwh=0.1)
    by_hour = {h.start.astimezone(TZ).hour: h for h in p.hours}
    assert by_hour[17].action is Action.BATTERY_SELL
    before = [h for hour, h in by_hour.items() if hour < 17 and h.action is Action.HOLD]
    assert before
    for h in before:
        assert h.reason == "hold_for_sale"
        assert h.reason_params == {"at": by_hour[17].start.isoformat(), "sell": 1.75}
    # After the sale the battery is at its floor: nothing to hold (D-103: a hold must be worth
    # more than 1 grosz, the tiny leftover is not).
    assert all(h.action is Action.SELF_USE for hour, h in by_hour.items() if hour > 17)


def test_hold_for_wear_when_using_the_battery_costs_more_than_buying() -> None:
    # Off-peak all day, nothing worth selling, expensive wear: the house runs on the grid and
    # the battery waits for Monday's peak (D-153: the second window after the horizon).
    saturday = datetime(2026, 11, 7, 14, tzinfo=TZ)
    rows = horizon(saturday, 6, load=1.0, sell=0.3)
    nxt = next_window(datetime(2026, 11, 8, 0, tzinfo=TZ))
    monday = next_window(datetime(2026, 11, 9, 0, tzinfo=TZ))
    p = plan(60, rows, [*nxt, *monday], wear_pln_kwh=0.5)
    holds = [h for h in p.hours if h.action is Action.HOLD]
    assert holds
    assert {h.reason for h in holds} == {"hold_wear"}
    assert holds[0].reason_params == {"buy": OFFPEAK, "wear": 0.5}


# Live inputs of 9.11 (UTC hours: BUY, SELL, PV, load) on which the single-window plan read
# S H S H in the morning before D-103.
LIVE_0911 = (
    (0.59, 1.11, 0, 0.39), (0.59, 1.08, 0, 0.31), (0.59, 1.07, 0, 0.44),
    (0.59, 1.09, 0, 0.77), (0.59, 1.37, 0, 0.71), (1.19, 2.33, 0, 1.17),
    (1.19, 2.36, 0.14, 1.56), (1.19, 2.29, 0.59, 1.38), (1.19, 1.58, 1.28, 1.36),
    (1.19, 1.02, 2.0, 1.18), (1.19, 0.84, 2.36, 1.11), (1.19, 1.05, 2.58, 0.79),
    (1.19, 1.56, 2.2, 0.86), (1.19, 2.65, 1.41, 0.64), (1.19, 3.76, 0.35, 0.76),
    (1.19, 3.68, 0, 0.95), (1.19, 3.44, 0, 1.07), (1.19, 2.99, 0, 1.68),
    (1.19, 2.93, 0, 0.79), (1.19, 2.39, 0, 0.42), (0.59, 1.89, 0, 0.51),
    (0.59, 1.58, 0, 0.66), (0.59, 1.19, 0, 0.54), (0.59, 1.13, 0, 0.35),
)  # fmt: skip


def test_near_tie_holds_do_not_flip_the_plan() -> None:
    # D-103: hold and normal work about equal must not alternate hour by hour (each hold hour is
    # its own ToU range); a hold has to be worth more than HOLD_MARGIN_PLN.
    start = datetime(2026, 11, 9, 0, tzinfo=UTC)
    rows = [
        PlanHourInput(
            start + timedelta(hours=i),
            buy,
            sell,
            False,
            pv * 0.5,
            pv,
            load,
            "offpeak" if buy < 1 else "peak",
        )
        for i, (buy, sell, pv, load) in enumerate(LIVE_0911 * 2)
    ]
    settings = replace(SETTINGS, arbitrage=ArbitrageMode.SINGLE)
    p = make_plan(start, 72, rows, [OFFPEAK] * 24, settings, tz=TZ)
    assert isinstance(p, Plan)
    morning = [h.action for h in p.hours[5:13]]  # 6:00-14:00 local, before the sale
    flips = sum(1 for a, b in pairwise(morning) if a is not b)
    # Live it was S H S H (3 flips) on 2-grosz ties. With the measured charge efficiency (D-130)
    # one hold at 7:00 is worth about 13 grosz, more than HOLD_MARGIN_PLN: a real decision.
    assert flips <= 2, morning


def test_hold_before_a_dearer_hour_names_the_price() -> None:
    weekday = datetime(2026, 11, 10, 4, tzinfo=TZ)  # off-peak until 6, then the G12w peak
    # A low battery: what is left is worth more at the peak than at the off-peak price.
    p = plan(35, horizon(weekday, 6), next_window(datetime(2026, 11, 11, 0, tzinfo=TZ)))
    holds = [h for h in p.hours if h.action is Action.HOLD]
    assert holds
    assert {h.reason for h in holds} == {"hold"}
    assert holds[0].reason_params == {"buy": OFFPEAK, "later": PEAK}


def test_balanced_never_sells_from_the_battery() -> None:
    weekday = datetime(2026, 6, 10, 0, tzinfo=TZ)
    rows = horizon(weekday, 24, pv=SUNNY, sell=0.4, sell_at={19: 3.0})
    p = plan(80, rows, next_window(weekday + timedelta(days=1)), strategy=Strategy.BALANCED)
    assert Action.BATTERY_SELL not in actions(p)


def test_without_arbitrage_grid_energy_is_not_sold() -> None:
    # No PV, all the energy in the battery came from the grid: only arbitrage may sell it.
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = horizon(monday, 24, pv=0.0, load=0.5, sell=0.3, sell_at={19: 3.5, 20: 3.5})
    nxt = next_window(monday + timedelta(days=1))
    e0 = SETTINGS.capacity_kwh * 0.5
    plain = make_plan(rows[0].start, 50, rows, nxt, SETTINGS, grid_kwh=e0)
    assert isinstance(plain, Plan)
    assert sum(h.grid_export for h in plain.hours) == pytest.approx(0, abs=1e-6)
    arbitrage = plan(50, rows, nxt, arbitrage=ArbitrageMode.FULL)
    assert Action.GRID_CHARGE in actions(arbitrage)
    assert Action.BATTERY_SELL in actions(arbitrage)
    assert arbitrage.objective <= plain.objective + 1e-9


def _monday_sale(grid_kwh: float) -> Plan:
    # Sunday 23:00 (the live plan of 8.11): cheap night, a winter PV day, 3.76 zl at 15:00.
    sunday = datetime(2026, 11, 8, 23, tzinfo=TZ)
    winter = [0.0] * 8 + [0.6, 1.3, 2.0, 2.4, 2.6, 2.2, 1.4, 0.3] + [0.0] * 8
    rows = horizon(sunday, 24, pv=winter, load=0.8, sell=1.1, sell_at={15: 3.76, 16: 3.68})
    nxt = next_window(datetime(2026, 11, 9, 23, tzinfo=TZ))
    result = make_plan(rows[0].start, 35, rows, nxt, SETTINGS, grid_kwh=grid_kwh)
    assert isinstance(result, Plan)
    return result


def test_replayed_schedule_counts_the_grid_energy_it_would_sell() -> None:
    # The adopted schedule sold PV energy; the statistics now show the battery holds grid
    # energy (e.g. a grid charge seen late). Replayed, the old schedule sells grid energy, so
    # the hysteresis must not keep it (D-087). Its own plan's schedule stays clean.
    before = _monday_sale(0.0)
    after = _monday_sale(SETTINGS.capacity_kwh * 0.35)
    old = plan_schedule(before, PROFILES, SETTINGS, TZ)
    new = plan_schedule(after, PROFILES, SETTINGS, TZ)
    tolerance = grid_sale_tolerance(SETTINGS)
    assert schedule_cost(old, before, SETTINGS, TZ).grid_sold_kwh < tolerance
    assert schedule_cost(new, after, SETTINGS, TZ).grid_sold_kwh < tolerance
    assert schedule_cost(old, after, SETTINGS, TZ).grid_sold_kwh > 5 * tolerance
    # With arbitrage grid energy may be sold: nothing is counted.
    arbitrage = replace(SETTINGS, arbitrage=ArbitrageMode.FULL)
    assert schedule_cost(old, after, arbitrage, TZ).grid_sold_kwh == 0


def test_replayed_sale_stops_at_the_planned_soc() -> None:
    p = _monday_sale(0.0)
    sale = next(h for h in p.hours if h.action is Action.BATTERY_SELL)
    setting = hour_setting(sale, PROFILES, SETTINGS)
    assert setting.sell_stop_soc == math.ceil(sale.soc_end - 1e-6)  # never below the plan
    # The full export limit: the stop sets the amount, a lower house use is made up (D-135).
    assert setting.export_limit_w == round(SETTINGS.max_export_kw * 1000)
    assert schedule_cost(plan_schedule(p, PROFILES, SETTINGS, TZ), p, SETTINGS, TZ).cost == (
        pytest.approx(p.cost, abs=0.5)  # same sale as planned (it used to run to the floor)
    )


def test_holding_grid_energy_is_not_holding_for_the_sale() -> None:
    # The battery holds grid energy only: the night hold keeps it for the dearer day, while the
    # sale at 15:00 takes PV energy anyway; "hold for the sale" would be wrong (D-087).
    p = _monday_sale(SETTINGS.capacity_kwh * 0.35)
    holds = [h for h in p.hours if h.action is Action.HOLD and h.start.astimezone(TZ).hour < 6]
    assert holds
    assert all(h.reason == "hold" for h in holds)
    assert Action.BATTERY_SELL in actions(p)


def test_sells_pv_in_the_evening_and_charges_at_night_for_the_peak() -> None:
    # The reference routine (D-085): the evening sale of PV energy and the night grid charge for
    # the next morning's peak fit in one plan; v1 had to choose one of them.
    tuesday = datetime(2026, 11, 10, 12, tzinfo=TZ)
    winter = [0.0] * 9 + [0.5, 1.0, 1.5, 1.5, 1.0, 0.5] + [0.0] * 9  # November: PV < load
    rows = horizon(tuesday, 36, pv=winter, load=1.0, sell=0.4, sell_at={17: 1.8, 18: 1.8})
    p = plan(60, rows, next_window(datetime(2026, 11, 12, 0, tzinfo=TZ)))
    by_time = [(h.start.astimezone(TZ), h) for h in p.hours]
    evening = [h for t, h in by_time if t.day == 10 and t.hour in (17, 18)]
    night = [
        h for t, h in by_time if (t.day == 10 and t.hour >= 22) or (t.day == 11 and t.hour < 6)
    ]
    assert any(h.action is Action.BATTERY_SELL for h in evening)
    assert any(h.action is Action.GRID_CHARGE for h in night)
    # Sold energy never exceeds what the battery held before any grid charge (60 % + PV).
    sold = sum(h.grid_export for t, h in by_time if t.day == 10 and t.hour < 22)
    assert sold <= SETTINGS.capacity_kwh * (1 - 0.2) + 1e-6


def test_safety_keeps_a_bigger_reserve() -> None:
    monday = datetime(2026, 11, 9, 6, tzinfo=TZ)
    rows = horizon(monday, 18, pv=0.2, load=1.5)
    p = plan(60, rows, next_window(monday + timedelta(days=1)), strategy=Strategy.SAFETY)
    assert min(h.soc_end for h in p.hours) >= 40 - 1e-6


# ── fail-closed and inputs ──────────────────────────────────────────────


def test_unknown_soc_or_prices_give_no_plan() -> None:
    rows = horizon(datetime(2026, 11, 9, 6, tzinfo=TZ), 5)
    assert make_plan(rows[0].start, None, rows, [], SETTINGS) == PlanError("soc_unknown")
    no_buy = [replace(rows[0], buy=None), *rows[1:]]
    assert make_plan(rows[0].start, 50, no_buy, [], SETTINGS) == PlanError("no_prices")
    no_load = [replace(r, load=None) for r in rows]
    assert make_plan(rows[0].start, 50, no_load, [], SETTINGS) == PlanError("no_consumption")


def test_missing_data_is_noted() -> None:
    rows = horizon(datetime(2026, 11, 9, 6, tzinfo=TZ), 6)
    rows = [replace(r, pv_p50=None, pv_p10=None, sell=None) for r in rows[:4]] + [
        replace(rows[4], sell_estimated=True),
        replace(rows[5], buy=None),
    ]
    p = make_plan(rows[0].start, 50, rows, [], SETTINGS)
    assert isinstance(p, Plan)
    assert len(p.hours) == 5
    assert set(p.notes) == {"horizon_truncated", "pv_missing", "sell_estimated", "sell_unknown"}


def _use(buy: float) -> float:
    """PLN a stored kWh saves on the house at ``buy`` (SETTINGS' wear)."""
    return buy * EFF_DISCHARGE - SETTINGS.wear_pln_kwh


def test_terminal_price_is_the_cheaper_of_refilling_and_using() -> None:
    # D-153. A weekday of G12w: refilling at night is cheaper than the peak it would cover.
    weekday: list[float | None] = [*([OFFPEAK] * 8), *([PEAK] * 16)]
    assert terminal_price(weekday, [], SETTINGS) == pytest.approx(OFFPEAK / EFF_CHARGE * 0.9)
    # G11: nothing to refill for, a stored kWh only saves the flat price, after losses and wear.
    assert terminal_price([1.0] * 24, [], SETTINGS) == pytest.approx(_use(1.0) * 0.9)
    # No price after the horizon: its own prices stand in.
    assert terminal_price([None], [1.0, 2.0], SETTINGS) == pytest.approx(_use(1.5) * 0.9)
    assert terminal_price([], [], SETTINGS) == 0.0


def test_terminal_price_carries_the_weekend_to_monday() -> None:
    # D-153: before a cheap Sunday, energy kept for Monday saves Monday's night charge.
    sunday: list[float | None] = [OFFPEAK] * 24
    monday = next_window(datetime(2026, 11, 9, 0, tzinfo=TZ))
    refill = OFFPEAK / EFF_CHARGE * 0.9
    assert terminal_price([*sunday, *monday], [], SETTINGS) == pytest.approx(refill)
    # Sunday alone (Monday unknown): only its own use counts.
    alone = pytest.approx(_use(OFFPEAK) * 0.9)
    assert terminal_price(sunday, [], SETTINGS) == alone
    assert terminal_price([*sunday, *([None] * 24)], [], SETTINGS) == alone
    # Thursday: Saturday and Sunday lie between the horizon and Monday's charging night.
    carried = pytest.approx(refill)
    assert terminal_price([*sunday, *sunday, *monday], [], SETTINGS) == carried
    # Only three windows: a fourth day does not count.
    assert terminal_price([*sunday, *sunday, *sunday, *monday], [], SETTINGS) == alone


@pytest.mark.parametrize("strategy", list(Strategy))
def test_energy_left_is_never_worth_more_than_refilling_or_using_it(strategy: Strategy) -> None:
    # D-153: above the refill, charging at the end of the horizon looked like profit (SAFETY's
    # x1.2 charged to 100 %); above the use, holding beat using on a flat tariff.
    settings = replace(SETTINGS, strategy=strategy)
    weekday: list[float | None] = [*([OFFPEAK] * 8), *([PEAK] * 16)]
    assert terminal_price(weekday, [], settings) <= OFFPEAK / EFF_CHARGE + 1e-9
    assert terminal_price([1.0] * 24, [], settings) <= _use(1.0) + 1e-9
    for arbitrage in ArbitrageMode:
        assert params(strategy, arbitrage=arbitrage).v_term_coef <= 1.0


@pytest.mark.parametrize("strategy", list(Strategy))
def test_flat_tariff_runs_the_house_on_the_battery(strategy: Strategy) -> None:
    # G11 (D-153): every strategy held the battery for 48 h and SAFETY charged it to 100 % at
    # the end; the battery has to cover the house down to the strategy's floor.
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = [replace(r, buy=1.0, zone="all") for r in horizon(monday, 48, sell=0.3)]
    settings = replace(SETTINGS, strategy=strategy)
    p = plan(80, rows, [1.0] * 48, strategy=strategy)
    assert Action.GRID_CHARGE not in actions(p)
    assert p.hours[-1].soc_end == pytest.approx(settings.floor_soc, abs=1.0)


def test_cheap_weekend_keeps_the_battery_for_monday() -> None:
    # G12w Saturday and Sunday off-peak: using the battery and refilling it on Monday night at
    # the same price only loses efficiency and wear (D-071, D-153).
    saturday = datetime(2026, 11, 14, 0, tzinfo=TZ)
    rows = horizon(saturday, 48, sell=0.3)
    nxt = [
        *next_window(datetime(2026, 11, 16, 0, tzinfo=TZ)),
        *next_window(datetime(2026, 11, 17, 0, tzinfo=TZ)),
    ]
    p = plan(80, rows, nxt, strategy=Strategy.BALANCED)
    assert Action.GRID_CHARGE not in actions(p)
    assert p.hours[-1].soc_end == pytest.approx(80, abs=1.0)


def test_truncated_horizon_values_the_end_by_the_hours_after_it() -> None:
    # D-153: the hours right after a horizon cut short (unknown consumption) come next, not the
    # day after the full horizon.
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = horizon(monday, 30)
    rows[10:] = [replace(r, load=None) for r in rows[10:]]
    p = plan(50, rows, [5.0] * 48)
    assert len(p.hours) == 10
    # The cut-off hours have the night (0.5858): refilling there sets the price, not 5.00 zl.
    assert p.v_term == pytest.approx(OFFPEAK / EFF_CHARGE * 0.9)


def test_dp_runs_fast_enough() -> None:
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = horizon(monday, 48, pv=SUNNY, sell=0.5, sell_at={19: 2.0})
    started = time.perf_counter()
    plan(50, rows, next_window(monday + timedelta(days=2)))
    # One pass over 48 h x 301 x 61 states (origin tracking), vectorised: ~0.2 s on a laptop.
    assert time.perf_counter() - started < 3


# ── schedule and slots ──────────────────────────────────────────────────


def test_plan_becomes_a_schedule_that_fits() -> None:
    monday = datetime(2026, 11, 9, 21, tzinfo=TZ)
    rows = horizon(monday, 27, pv=0.3)
    p = plan(20, rows, next_window(datetime(2026, 11, 11, 0, tzinfo=TZ)))
    schedule = plan_schedule(p, PROFILES, SETTINGS, TZ)
    charge_hours = [h for h in schedule.hours if h.mode is Mode.CHARGE]
    assert charge_hours
    assert all(h.grid_charge and h.grid_charge_current_a for h in charge_hours)
    fitted = fit_slots(
        schedule,
        p,
        settings=SETTINGS,
        tz=TZ,
        installation=INSTALL,
        limits=LIMITS,
        capabilities=CAPS,
    )
    assert fitted is not None
    assert compile_tou(fitted.schedule, installation=INSTALL, limits=LIMITS, capabilities=CAPS).ok


def test_too_many_ranges_are_merged_with_the_smallest_loss() -> None:
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = horizon(monday, 24, pv=0.0)
    p = plan(50, rows, next_window(monday + timedelta(days=1)))
    hours = list(plan_schedule(p, PROFILES, SETTINGS, TZ).hours)
    for h in range(0, 24, 2):  # force 12+ ranges by alternating the floor
        hours[h] = replace(hours[h], tou_soc=30 + h)
    busy = DaySchedule(tuple(hours))
    assert len(hour_ranges(busy)) > 6
    fitted = fit_slots(
        busy, p, settings=SETTINGS, tz=TZ, installation=INSTALL, limits=LIMITS, capabilities=CAPS
    )
    assert fitted is not None
    assert len(hour_ranges(fitted.schedule)) <= 6
    assert fitted.merges > 0
    assert fitted.loss_pln >= 0
    # Merging only adopts neighbouring settings: the cost stays finite and comparable.
    assert schedule_cost(fitted.schedule, p, SETTINGS, TZ).cost < 1e6


# ── reserve on cheap days (D-086) ───────────────────────────────────────


def _weekend_rows(
    start: datetime, hours: int, pv: float | list[float] = 0.0
) -> list[PlanHourInput]:
    return horizon(start, hours, pv=pv, load=1.0, sell=0.6)


def test_reserve_is_charged_on_friday_night_and_kept_over_the_weekend() -> None:
    friday = datetime(2026, 11, 13, 18, tzinfo=TZ)
    rows = _weekend_rows(friday, 54)  # Friday 18:00 -> Monday 00:00
    days = {date(2026, 11, 14), date(2026, 11, 15)}
    reserve = reserve_floors(rows, TZ, days, 50, 0)
    result = make_plan(
        rows[0].start,
        25,
        rows,
        next_window(datetime(2026, 11, 16, 0, tzinfo=TZ)),
        SETTINGS,
        reserve=reserve,
    )
    assert isinstance(result, Plan)
    by_time = [(h.start.astimezone(TZ), h) for h in result.hours]
    friday_night = [h for t, h in by_time if t.day == 13 and t.hour >= 21]
    assert any(h.action is Action.GRID_CHARGE for h in friday_night)
    assert any(h.reason == "reserve_charge" for h in friday_night)
    weekend = [h for t, h in by_time if t.day in (14, 15)]
    assert min(h.soc_end for h in weekend) >= 50 - 1
    assert all(h.reserve_soc == 50 for h in weekend)
    assert any(h.reason == "reserve_hold" for h in weekend)
    assert sum(h.grid_import for h in weekend) >= 0.9 * 48  # the house runs on the grid
    assert "reserve_incomplete" not in result.notes
    # The schedule keeps the reserve as the slot SOC on those days.
    saturday_noon = next(h for t, h in by_time if t.day == 14 and t.hour == 12)
    assert hour_setting(saturday_noon, PROFILES, SETTINGS).tou_soc >= 50


def test_reserve_ready_later_lets_pv_fill_it() -> None:
    friday = datetime(2026, 11, 13, 18, tzinfo=TZ)
    # Summer-like Saturday: PV fills the battery. Its export is worth less than a night refill
    # (0.3 vs 0.59 / 0.9), so storing PV beats charging from the grid.
    rows = horizon(friday, 30, pv=SUNNY, load=1.0, sell=0.3)
    days = {date(2026, 11, 14)}
    at_midnight = make_plan(
        rows[0].start, 25, rows, [], SETTINGS, reserve=reserve_floors(rows, TZ, days, 50, 0)
    )
    at_ten = make_plan(
        rows[0].start, 25, rows, [], SETTINGS, reserve=reserve_floors(rows, TZ, days, 50, 10)
    )
    assert isinstance(at_midnight, Plan)
    assert isinstance(at_ten, Plan)

    def charged(p: Plan) -> float:
        return sum(h.grid_import for h in p.hours if h.action is Action.GRID_CHARGE)

    assert charged(at_ten) < charged(at_midnight)


def test_reserve_out_of_reach_is_noted() -> None:
    friday_late = datetime(2026, 11, 13, 23, tzinfo=TZ)
    rows = _weekend_rows(friday_late, 6)
    weak = replace(SETTINGS, max_grid_charge_kw=1.0)
    result = make_plan(
        rows[0].start,
        20,
        rows,
        [],
        weak,
        reserve=reserve_floors(rows, TZ, {date(2026, 11, 14)}, 80, 0),
    )
    assert isinstance(result, Plan)
    assert "reserve_incomplete" in result.notes
    assert result.hours[-1].soc_end > 20  # it still did what it could


def test_reserve_is_not_worth_a_peak_purchase() -> None:
    # 20.12 review: G12w (cheap from 21:00), Friday 19:00, 20 %, reserve 60 % from midnight,
    # 3 kW: three cheap hours do not reach 60 % by midnight, so the DP bought 20:00-21:00 at
    # the peak price (5 PLN/kWh/h shortfall). Saturday is cheap all day: an hour late is fine.
    friday = datetime(2026, 11, 6, 19, tzinfo=TZ)
    rows = horizon(friday, 29, pv=0.0, load=1.0)
    floors = reserve_floors(rows, TZ, {date(2026, 11, 7)}, 60, 0)
    for strategy in (Strategy.BALANCED, Strategy.MAX_PROFIT):
        weak = replace(SETTINGS, strategy=strategy, max_grid_charge_kw=3.0)
        result = make_plan(
            rows[0].start,
            20,
            rows,
            next_window(friday + timedelta(hours=29)),
            weak,
            reserve=floors,
            tz=TZ,
        )
        assert isinstance(result, Plan)
        peak = [h for h in result.hours if h.buy > OFFPEAK]
        assert all(h.action is not Action.GRID_CHARGE for h in peak), strategy
        saturday = [h for h in result.hours if h.start.astimezone(TZ).day == 7]
        assert max(h.soc_end for h in saturday[:3]) >= 60 - 1  # reached, a little late


def test_storm_reserve_charges_at_once_in_single_window_arbitrage() -> None:
    # 20.12 review: "one window" allowed grid charging only in the cheapest zone, also under a
    # storm alert: a workday 10:00 at 25 % stayed under the 60 % storm reserve until 21:00.
    workday = datetime(2026, 11, 4, 10, tzinfo=TZ)
    rows = horizon(workday, 38, pv=0.0, load=1.0)
    single = replace(SETTINGS, arbitrage=ArbitrageMode.SINGLE)
    result = make_plan(
        rows[0].start,
        25,
        rows,
        next_window(workday + timedelta(hours=38)),
        single,
        reserve=storm_floors(None, len(rows), 60),
        tz=TZ,
        storm=True,
    )
    assert isinstance(result, Plan)
    assert result.hours[0].action is Action.GRID_CHARGE
    assert result.hours[2].soc_end >= 60 - 1
    assert all(h.charge_ok for h in result.hours)  # slot fitting may not forbid it either


def test_cheap_days_need_a_multi_zone_tariff_and_one_zone_all_day() -> None:
    weekday: list[str | None] = [*(["peak"] * 15), *(["offpeak"] * 9)]
    weekend: list[str | None] = [*(["offpeak"] * 24)]
    zones: dict[date, list[str | None]] = {
        date(2026, 11, 13): weekday,
        date(2026, 11, 14): weekend,
        date(2026, 11, 15): [*weekend[:-1], None],
    }
    assert cheap_days(zones, 2) == {date(2026, 11, 14)}
    assert cheap_days({date(2026, 11, 14): ["all"] * 24}, 1) == set()  # G11: no cheap days


# ── arbitrage modes (D-088) ──────────────────────────────────────────────


def _crazy_monday() -> tuple[list[PlanHourInput], list[float | None]]:
    # Monday 9.11.2026 as planned live: SELL above the peak BUY several times a day.
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    winter = [0.0] * 8 + [0.6, 1.3, 2.0, 2.4, 2.6, 2.2, 1.4, 0.3] + [0.0] * 8
    peaks = {6: 2.33, 7: 2.36, 8: 2.29, 14: 2.65, 15: 3.76, 16: 3.68, 19: 2.93, 20: 2.39}
    rows = horizon(monday, 48, pv=winter, load=0.8, sell=1.0, sell_at=peaks)
    return rows, next_window(datetime(2026, 11, 11, 0, tzinfo=TZ))


def _sale_windows(p: Plan) -> dict[date, int]:
    """Contiguous runs of battery sales per local day."""
    windows: dict[date, int] = {}
    previous: tuple[date, bool] | None = None
    for hour in p.hours:
        day = hour.start.astimezone(TZ).date()
        selling = hour.action is Action.BATTERY_SELL
        windows.setdefault(day, 0)
        if selling and (previous is None or previous != (day, True)):
            windows[day] += 1
        previous = (day, selling)
    return windows


def _plan_mode(mode: ArbitrageMode, phase: int = 0, soc: float = 40) -> Plan:
    rows, nxt = _crazy_monday()
    settings = replace(SETTINGS, arbitrage=mode)
    result = make_plan(rows[0].start, soc, rows, nxt, settings, tz=TZ, sale_phase=phase)
    assert isinstance(result, Plan)
    return result


def test_full_arbitrage_sells_several_times_and_charges_at_the_peak() -> None:
    p = _plan_mode(ArbitrageMode.FULL)
    assert max(_sale_windows(p).values()) >= 2
    assert any(h.action is Action.GRID_CHARGE and h.buy == PEAK for h in p.hours)


def test_single_window_sells_once_a_day_and_charges_off_peak_only() -> None:
    single = _plan_mode(ArbitrageMode.SINGLE)
    windows = _sale_windows(single)
    assert max(windows.values()) == 1  # each day: one window (the best one)
    assert all(h.buy == OFFPEAK for h in single.hours if h.action is Action.GRID_CHARGE)
    first_day = [h for h in single.hours if h.start.astimezone(TZ).day == 9]
    sold = [h for h in first_day if h.action is Action.BATTERY_SELL]
    assert any(h.sell == 3.76 for h in sold)  # the window holds the best hour
    # Fewer freedoms cannot earn more than the full mode.
    assert single.objective >= _plan_mode(ArbitrageMode.FULL).objective - 1e-6
    assert single.arbitrage is ArbitrageMode.SINGLE


def test_single_window_already_used_today_waits_for_tomorrow() -> None:
    rows, nxt = _crazy_monday()
    evening = [r for r in rows if r.start.astimezone(TZ).hour >= 18 or r.start.day > 9]
    settings = replace(SETTINGS, arbitrage=ArbitrageMode.SINGLE)
    used = make_plan(evening[0].start, 80, evening, nxt, settings, tz=TZ, sale_phase=2)
    fresh = make_plan(evening[0].start, 80, evening, nxt, settings, tz=TZ, sale_phase=0)
    assert isinstance(used, Plan)
    assert isinstance(fresh, Plan)

    def sells_today(p: Plan) -> bool:
        return any(
            h.action is Action.BATTERY_SELL and h.start.astimezone(TZ).day == 9 for h in p.hours
        )

    assert sells_today(fresh)  # 19:00 at 2.93
    assert not sells_today(used)
    assert any(h.action is Action.BATTERY_SELL for h in used.hours)  # tomorrow's window


def test_single_window_without_zones_never_charges_from_the_grid() -> None:
    rows, nxt = _crazy_monday()
    rows = [replace(r, zone=None) for r in rows]
    settings = replace(SETTINGS, arbitrage=ArbitrageMode.SINGLE)
    p = make_plan(rows[0].start, 40, rows, nxt, settings, tz=TZ)
    assert isinstance(p, Plan)
    assert Action.GRID_CHARGE not in actions(p)
    assert "zone_unknown" in p.notes


def test_cheapest_zone_hours() -> None:
    monday = datetime(2026, 11, 9, 0, tzinfo=TZ)
    rows = horizon(monday, 24)
    cheap = cheapest_zone_hours(rows)
    assert cheap == [r.buy == OFFPEAK for r in rows]
    flat = [replace(r, zone="all") for r in rows]
    assert all(cheapest_zone_hours(flat))  # one-zone tariff: every hour
    assert not any(cheapest_zone_hours([replace(r, zone=None) for r in rows]))


def test_current_hour_counts_only_what_is_left() -> None:
    """D-126 (18.11 00:33): a full first hour made the plan expect 17 % of charging in 27 min.

    With the share, the charge planned in the current hour fits the minutes left, so later
    charge slots aim at the SOC the battery can really reach.
    """
    start = datetime(2026, 11, 18, 0, 0, tzinfo=TZ)  # Wednesday, cheap night
    full = horizon(start, 30, load=0.5)
    part = [replace(full[0], fraction=27 / 60), *full[1:]]
    nxt = next_window(start + timedelta(hours=24))
    p_full = plan(40, full, nxt)
    p_part = plan(40, part, nxt)
    first = p_part.hours[0]
    assert first.fraction == pytest.approx(27 / 60)
    assert first.load == pytest.approx(0.5 * 27 / 60)
    if first.action is Action.GRID_CHARGE:
        # 5 kW for 27 minutes at the charge efficiency: at most 2.03 kWh, 6.8 % of 30 kWh.
        assert first.soc_end - first.soc_start <= 100 * 5.0 * 27 / 60 * EFF_CHARGE / 30 + 0.1
    # Fewer minutes never promise more: the part plan reaches at most what the full one does.
    assert max(h.soc_end for h in p_part.hours) <= max(h.soc_end for h in p_full.hours) + 1e-6


def test_merging_does_not_drop_a_night_charge_for_tomorrows_sale() -> None:
    """D-127 (18.11): the replay looks past the first 24 h.

    Planned at 10:00 with arbitrage (one window): charge at night, hold through the morning,
    sell tomorrow at 17-18. Over the first 24 h only, the energy left at 10:00 was valued at the
    next cheap price, so the night charge looked free and fitting into 6 programs dropped it.
    """
    start = datetime(2026, 11, 18, 10, 0, tzinfo=TZ)  # Wednesday
    rows = horizon(start, 38, load=0.3, sell=0.3)
    tomorrow = start.date() + timedelta(days=1)
    rows = [
        replace(r, sell=2.4)
        if r.start.astimezone(TZ).date() == tomorrow and r.start.astimezone(TZ).hour in (17, 18)
        else r
        for r in rows
    ]
    nxt = next_window(start + timedelta(hours=38))
    p = plan(30, rows, nxt, arbitrage=ArbitrageMode.SINGLE)
    schedule = plan_schedule(p, PROFILES, SETTINGS, TZ)
    charging = [h for h in range(24) if schedule.hours[h].mode is Mode.CHARGE]
    assert charging, "the plan charges at night for tomorrow's sale"
    hold = replace(schedule.hours[charging[0]], mode=Mode.NORMAL, grid_charge=False)
    dropped = DaySchedule(tuple(hold if h in charging else s for h, s in enumerate(schedule.hours)))
    settings = replace(SETTINGS, arbitrage=ArbitrageMode.SINGLE)
    v_term = terminal_price(nxt, [h.buy for h in p.hours], settings)
    kept = schedule_cost(schedule, p, settings, TZ, v_term).cost
    without = schedule_cost(dropped, p, settings, TZ, v_term).cost
    # Each night kWh sold at 2.40 instead of valued at the cheap price: a clear loss (about
    # 0.9 PLN with the measured round trip, D-130).
    assert without - kept > 0.5


def _sale_plan(price: float, margin: float) -> Plan:
    """Night charge at the cheap price, nothing at home to use it for, a sale at 17-18."""
    start = datetime(2026, 11, 18, 22, 0, tzinfo=TZ)  # Wednesday
    rows = horizon(start, 24, load=0.0, sell=0.1, sell_at={17: price, 18: price})
    return plan(
        20,
        rows,
        next_window(start + timedelta(hours=24)),
        arbitrage=ArbitrageMode.FULL,
        min_sell_price=0.0,
        sell_margin_pln_kwh=margin,
    )


def test_sale_margin_skips_thin_sales() -> None:
    """D-130: about 0.71 PLN/kWh to refill (0.5858 / round trip + wear); at 0.85 only 0.14 left."""
    assert Action.BATTERY_SELL in actions(_sale_plan(0.85, margin=0.0))
    assert Action.BATTERY_SELL not in actions(_sale_plan(0.85, margin=0.30))


# 23.11.2026 (Monday) from 7:00, the published SELL prices; G12w distribution from the invoice.
SELLS_2311 = {
    7: 1.47, 8: 1.54, 9: 1.50, 10: 1.34, 11: 1.29, 12: 1.25, 13: 1.29, 14: 1.41, 15: 1.54,
    16: 1.57, 17: 1.42, 18: 1.22, 19: 1.26, 20: 1.02, 21: 0.68, 22: 0.63, 23: 0.57,
}  # fmt: skip


def _plan_2311(deposit: float) -> Plan:
    start = datetime(2026, 11, 23, 7, 0, tzinfo=TZ)
    rows = [
        replace(
            r, buy_distribution=0.3859 if r.buy and r.buy > 1 else 0.1535, deposit_value=deposit
        )
        for r in horizon(start, 24, load=1.0, sell=0.6, sell_at=SELLS_2311)
    ]
    return plan(89, rows, next_window(start + timedelta(hours=24)), arbitrage=ArbitrageMode.SINGLE)


def test_deposit_value_keeps_the_battery_for_the_day() -> None:
    """D-131: a sale is worth SELL x d, the house's day purchase still costs the distribution."""
    full, winter, low = _plan_2311(1.0), _plan_2311(0.8), _plan_2311(0.5)

    def sold(p: Plan) -> float:
        return sum(h.grid_export for h in p.hours)

    def morning_sale(p: Plan) -> bool:
        return any(
            h.action is Action.BATTERY_SELL for h in p.hours if h.start.astimezone(TZ).hour < 10
        )

    assert sold(full) > sold(winter) > sold(low) == 0
    assert not morning_sale(winter)
    # The house runs on the battery through the day instead of buying at the peak price.
    assert all(h.grid_import < 0.1 for h in winter.hours if 10 <= h.start.astimezone(TZ).hour < 15)


def test_without_a_sale_threshold_the_morning_sale_makes_room_for_the_pv() -> None:
    # 20.12 review: June, 70 % at 4:00, SELL 0.74-0.92 in the morning and 0.12-0.30 at noon.
    # A 1.10 threshold (the Sell profile's, a hard limit in AUTO until 20.12) kept the energy,
    # and the noon PV then went out for almost nothing. The DP now weighs the sale itself.
    def zone(local: datetime) -> float:
        workday = local.weekday() < 5
        return PEAK if workday and (6 <= local.hour < 13 or 15 <= local.hour < 22) else OFFPEAK

    pv = [0] * 5 + [0.3, 1, 2.5, 4, 5.5, 6.5, 7, 7, 6.5, 5.5, 4, 2.5, 1, 0.3] + [0] * 5
    rce = {5: 0.45, 6: 0.6, 7: 0.75, 8: 0.6, 9: 0.35, 10: 0.22, 11: 0.15, 12: 0.1, 13: 0.1}
    rce |= {14: 0.15, 15: 0.25, 16: 0.4, 17: 0.7, 18: 0.95, 19: 1.1, 20: 0.9, 21: 0.7}
    start = datetime(2026, 6, 10, 4, tzinfo=TZ)
    rows = []
    for i in range(44):
        local = start + timedelta(hours=i)
        rows.append(
            PlanHourInput(
                local.astimezone(UTC),
                zone(local),
                rce.get(local.hour, 0.4) * 1.23,
                False,
                pv[local.hour] * 0.6,
                pv[local.hour],
                0.6,
                zone="off" if zone(local) == OFFPEAK else "peak",
                deposit_value=0.6,
                buy_distribution=0.386 if zone(local) == PEAK else 0.154,
            )
        )
    nxt = [zone(start + timedelta(hours=44 + i)) for i in range(72)]

    def morning_sale(threshold: float) -> float:
        s = replace(SETTINGS, min_sell_price=threshold, min_export_price=0.2)
        plan = make_plan(rows[0].start, 70, rows, nxt, s, tz=TZ)
        assert isinstance(plan, Plan)
        return sum(
            h.grid_export
            for h in plan.hours[:6]
            if h.action is Action.BATTERY_SELL and h.start.astimezone(TZ).hour < 9
        )

    assert morning_sale(1.10) == 0
    assert morning_sale(0.0) > 5


def test_storm_floors_raise_every_hour_and_keep_higher_ones() -> None:
    # D-146: the storm reserve lifts every hour; a higher cheap-day floor stays.
    assert storm_floors(None, 3, 60) == [60, 60, 60]
    assert storm_floors([0, 80, 50], 3, 60) == [60, 80, 60]


# ── what AUTO expects to read (D-150) ───────────────────────────────────


def _night_charge() -> tuple[Plan, DaySchedule]:
    monday = datetime(2026, 11, 9, 21, tzinfo=TZ)
    p = plan(20, horizon(monday, 27, pv=0.3), next_window(datetime(2026, 11, 11, 0, tzinfo=TZ)))
    return p, plan_schedule(p, PROFILES, SETTINGS, TZ)


def test_replay_gives_the_soc_the_inverter_follows() -> None:
    p, schedule = _night_charge()
    run = schedule_cost(schedule, p, SETTINGS, TZ)
    assert len(run.soc_path) == len(p.hours)
    assert run.soc_path[0] == pytest.approx(p.hours[0].soc_start)
    # Merged slots: charge from 21:00 to the first planned charge's target, like a fitted
    # program does. The planner's path stays put until its own charge hour; the replay rises.
    charge = next(h for h in p.hours if h.action is Action.GRID_CHARGE)
    setting = schedule.hours[charge.start.astimezone(TZ).hour]
    merged = DaySchedule(
        tuple(
            setting if h in (21, 22, 23, 0, 1, 2, 3, 4, 5) else s
            for h, s in enumerate(schedule.hours)
        )
    )
    early = schedule_cost(merged, p, SETTINGS, TZ).soc_path
    assert early[1] > p.hours[1].soc_start + 5


def test_a_charging_hour_read_late_is_not_a_drift() -> None:
    p, schedule = _night_charge()
    first = p.hours[0]
    late = replace(p, hours=(replace(first, fraction=0.25), *p.hours[1:]))  # read at 21:45
    expected = {h.start.isoformat(): h.soc_start for h in p.hours}
    key = first.start.isoformat()
    expected[(first.start + timedelta(hours=1)).isoformat()] = expected[key] + 40
    adopted = Adopted(schedule, "same", expected)

    def reason(soc: float) -> str | None:
        return adopt_reason(
            adopted, late, schedule, settings=SETTINGS, signature="same", soc=soc, tz=TZ,
            v_term=0.0, hysteresis_pln=0.2,
        )[0]  # fmt: skip

    assert reason(expected[key] + 30) is None  # 3/4 of the way to the next hour: on track
    assert reason(expected[key] + 30 + SOC_DRIFT_FORCE_PP + 1) == "soc_drift"


def test_schedule_fills_every_hour_of_the_25_hour_day() -> None:
    # Back to winter time on 25.10.2026: the first 24 plan hours repeat 2:00 and stop before
    # 9:00, which was left to the default normal work instead of the plan's charge.
    start = datetime(2026, 10, 24, 10, tzinfo=TZ).astimezone(UTC)
    hours = [
        PlannedHour(
            start=start + timedelta(hours=i),
            action=Action.GRID_CHARGE if i == 24 else Action.HOLD,
            level=1.0,
            soc_start=50.0,
            soc_end=60.0 if i == 24 else 50.0,
            buy=OFFPEAK,
            sell=0.3,
            sell_estimated=False,
            pv=0.0,
            load=0.5,
            grid_import=0.5,
            grid_export=0.0,
            cost=0.3,
            reason="grid_charge" if i == 24 else "hold",
        )
        for i in range(30)
    ]
    assert hours[24].start.astimezone(TZ).hour == 9
    p = Plan(start, Strategy.MAX_PROFIT, ArbitrageMode.OFF, tuple(hours), 0.0, 0.0)
    schedule = plan_schedule(p, PROFILES, SETTINGS, TZ)
    assert schedule.hours[9] == hour_setting(hours[24], PROFILES, SETTINGS)
    assert schedule.hours[9].mode is Mode.CHARGE
    assert schedule.hours[10] == hour_setting(hours[0], PROFILES, SETTINGS)


# ── fitting keeps the reserve (D-152) ───────────────────────────────────


def _flat_reserve_plan() -> Plan:
    """12.12: one flat BUY, a night charge to the 50 % reserve due from 6:00, then floors.

    Energy left is worth nothing here, so the replay sees the charge only as a cost: before
    D-152 merging dropped it and the inverter got floors with no grid charging.
    """
    start = datetime(2026, 12, 12, 0, tzinfo=TZ)
    hours: list[PlannedHour] = []
    soc = 20.0
    for h in range(24):
        charging = h < 4
        end = soc + 10 if charging else soc
        hours.append(
            PlannedHour(
                start=start + timedelta(hours=h),
                action=Action.GRID_CHARGE if charging else Action.HOLD,
                level=1.0,
                soc_start=soc,
                soc_end=end,
                buy=0.6,
                sell=0.3,
                sell_estimated=False,
                pv=0.0,
                load=0.5,
                grid_import=0.5,
                grid_export=0.0,
                cost=0.3,
                reason="reserve_charge" if charging else "reserve_hold",
                reserve_soc=50 if h >= 6 else 0,
            )
        )
        soc = end
    return Plan(start, Strategy.MAX_PROFIT, ArbitrageMode.OFF, tuple(hours), 7.2, 0.0)


def _busy(schedule: DaySchedule) -> DaySchedule:
    """Split the floors into many ranges, so the program must be merged."""
    hours = list(schedule.hours)
    for h in range(5, 24, 2):
        hours[h] = replace(hours[h], tou_soc=hours[h].tou_soc + 1)
    return DaySchedule(tuple(hours))


def _busy_single_window_plan() -> tuple[Plan, PlannerSettings]:
    """17.12 review, scenario 6: a varied day that needs merging, single-window arbitrage."""
    rng = random.Random(6)
    settings = replace(
        SETTINGS,
        arbitrage=ArbitrageMode.SINGLE,
        max_charge_kw=9.216,
        max_grid_charge_kw=5.12,
        max_discharge_kw=8,
        slot_power_w=8000,
    )
    start = datetime(2026, 12, 14, tzinfo=TZ)
    rows = [
        replace(
            h,
            load=rng.choice([0.4, 1, 1.5, 2, 3]),
            sell=rng.choice([0.4, 0.4, 0.4, 1.3, 1.8, 2.4]),
            pv_p50=SUNNY[j % 24] * 0.3,
        )
        for j, h in enumerate(horizon(start, 48))
    ]
    p = make_plan(rows[0].start, 40, rows, [OFFPEAK] * 24, settings, tz=TZ, grid_kwh=12)
    assert isinstance(p, Plan)
    return p, settings


def test_merging_never_lets_single_window_charge_in_the_peak() -> None:
    # 17.12 review: a merge copied a night charge (to 100 %, 100 A) over 6-7 on a G12w workday.
    # The replay started those hours at the target, so it cost nothing; any SOC below it would
    # charge from the grid at the peak price, which single-window arbitrage forbids (D-155).
    p, settings = _busy_single_window_plan()
    assert not all(h.charge_ok for h in p.hours), "the peak forbids grid charging"
    schedule = plan_schedule(p, PROFILES, settings, TZ)

    def fit(plan: Plan) -> DaySchedule:
        fitted = fit_slots(
            schedule,
            plan,
            settings=settings,
            tz=TZ,
            installation=INSTALL,
            limits=LIMITS,
            capabilities=CAPS,
            v_term=plan.v_term,
        )
        assert fitted is not None
        assert fitted.merges > 0
        return fitted.schedule

    # Without the rule (every hour allowed) the cheapest merges do carry the charge over.
    unaware = replace(p, hours=tuple(replace(h, charge_ok=True) for h in p.hours))
    assert forbidden_charge_hours(fit(unaware), p, TZ) > 0
    fitted = fit(p)
    assert forbidden_charge_hours(fitted, p, TZ) == 0
    assert any(h.grid_charge for h in fitted.hours), "the night charge itself stays"


def test_merging_keeps_the_charge_that_fills_the_reserve() -> None:
    p = _flat_reserve_plan()
    busy = _busy(plan_schedule(p, PROFILES, SETTINGS, TZ))
    assert len(hour_ranges(busy)) > 6
    assert schedule_cost(busy, p, SETTINGS, TZ).reserve_short_kwh == 0
    fitted = fit_slots(
        busy, p, settings=SETTINGS, tz=TZ, installation=INSTALL, limits=LIMITS, capabilities=CAPS
    )
    assert fitted is not None
    run = schedule_cost(fitted.schedule, p, SETTINGS, TZ)
    assert run.reserve_short_pp <= RESERVE_AT_PP
    assert run.soc_path[6] >= 50 - RESERVE_AT_PP  # at 6:00 the battery holds the reserve
    assert any(h.mode is Mode.CHARGE and h.grid_charge for h in fitted.schedule.hours)


def test_reserve_short_counts_below_the_reserve_and_the_plans_own_soc() -> None:
    p = _flat_reserve_plan()
    floors = replace(PROFILES.normal, tou_soc=20)
    no_charge = DaySchedule((floors,) * 24)
    run = schedule_cost(no_charge, p, SETTINGS, TZ)
    assert run.reserve_short_pp == pytest.approx(30, abs=1)  # stays at 20 %, reserve is 50 %
    assert run.reserve_short_kwh == pytest.approx(18 * 30 * 0.3, rel=0.05)  # 18 hours x 9 kWh
    # A plan that itself only reaches 40 % asks the schedule for 40 %, not for the reserve.
    short = replace(p, hours=tuple(replace(h, soc_end=min(h.soc_end, 40.0)) for h in p.hours))
    assert schedule_cost(no_charge, short, SETTINGS, TZ).reserve_short_pp == pytest.approx(
        20, abs=1
    )


def test_fit_notes_flag_a_missed_reserve_and_a_parted_soc() -> None:
    p = _flat_reserve_plan()
    own = [h.soc_start for h in p.hours]
    assert fit_notes(p, own, p.hours[-1].soc_end, 0.0) == ()
    flat = [20.0] * len(p.hours)
    assert fit_notes(p, flat, 20.0, 30.0) == ("fit_reserve_short", "fit_deviates")
    nudged = [s + FIT_DEVIATION_PP - 1 for s in own]
    assert fit_notes(p, nudged, p.hours[-1].soc_end, RESERVE_AT_PP) == ()


def test_an_adopted_schedule_missing_the_reserve_is_replaced_at_once() -> None:
    # D-152: the schedule adopted on 12.12 kept floors without grid charging. Cheaper on paper,
    # so the hysteresis kept it; a schedule that fills the reserve now replaces it.
    p = _flat_reserve_plan()
    keeps = plan_schedule(p, PROFILES, SETTINGS, TZ)
    misses = DaySchedule((replace(PROFILES.normal, tou_soc=20),) * 24)
    expected = {h.start.isoformat(): h.soc_start for h in p.hours}

    def reason(adopted: DaySchedule, new: DaySchedule) -> str | None:
        return adopt_reason(
            Adopted(adopted, "same", expected), p, new, settings=SETTINGS, signature="same",
            soc=p.hours[0].soc_start, tz=TZ, v_term=0.0, hysteresis_pln=0.2,
        )[0]  # fmt: skip

    assert reason(misses, keeps) == "reserve_short"
    assert reason(keeps, misses) is None  # the money alone never drops a kept reserve
    assert reason(misses, misses) is None  # nothing better on offer: no churn
