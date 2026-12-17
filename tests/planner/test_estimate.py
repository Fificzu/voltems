"""Estimate of a Manual draft (D-117): the slot rules the inverter follows, against Normal."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.voltems.planner.estimate import (
    EstimateHour,
    EstimateLimits,
    estimate_schedule,
)
from custom_components.voltems.planner.model import DaySchedule, HourSetting, Mode, PvExport

START = datetime(2026, 11, 16, 0, tzinfo=UTC)
LIMITS = EstimateLimits(capacity_kwh=10.0, soc_min=10, voltage_v=50.0)
NORMAL = HourSetting(
    mode=Mode.NORMAL,
    tou_soc=20,
    charge_current_a=100,
    discharge_current_a=100,  # 5 kW
    export_limit_w=5000,
    min_sell_price=0.2,
    pv_export=PvExport.BY_PRICE,
)
CHARGE = replace(NORMAL, mode=Mode.CHARGE, tou_soc=100, grid_charge=True, grid_charge_current_a=40)
SELL = replace(NORMAL, mode=Mode.SELL, tou_soc=20, sell_stop_soc=20, min_sell_price=1.0)


def day(**hours: HourSetting) -> DaySchedule:
    """Normal all day, with the given hours (``h5=CHARGE``) changed."""
    return DaySchedule(tuple(hours.get(f"h{h}", NORMAL) for h in range(24)))


def hours(buy: float = 0.6, sell: float = 0.5, load: float = 0.5) -> list[EstimateHour]:
    return [
        EstimateHour(START + timedelta(hours=h), buy, sell, False, 0.0, load) for h in range(24)
    ]


def run(schedule: DaySchedule, rows: list[EstimateHour], soc: float = 20.0):  # type: ignore[no-untyped-def]
    return estimate_schedule(schedule, day(), rows, soc_now=soc, limits=LIMITS, tz=UTC)


def test_normal_all_day_is_the_baseline() -> None:
    estimate = run(day(), hours())
    assert estimate is not None
    assert estimate.gain == pytest.approx(0.0)
    assert estimate.cost == pytest.approx(estimate.baseline_cost)


def test_cheap_charge_then_expensive_sale_earns_more_than_normal() -> None:
    rows = hours(load=0.0)
    for h in (14, 15):
        rows[h] = replace(rows[h], buy=1.2, sell=2.4)
    charge = {f"h{h}": CHARGE for h in range(5)}
    schedule = day(**charge, h14=SELL, h15=SELL)
    estimate = run(schedule, rows)
    assert estimate is not None
    by_hour = estimate.hours
    assert by_hour[3].soc_end == pytest.approx(92.0)  # 2 kW x 0.90 for 4 h: 20 % -> 92 %
    assert by_hour[4].soc_end == pytest.approx(100.0)  # stops at the slot target
    assert by_hour[14].selling
    assert by_hour[15].soc_end == pytest.approx(20.0)  # stops at the slot SOC
    assert estimate.sold_from_battery == pytest.approx(8.0 * 0.95)
    assert estimate.gain > 5.0  # ~8.4 kWh bought at 0.6, ~7.6 sold at 2.4
    # The card adds up (D-117): balance = revenue - purchase; gain = balance - Normal's balance
    # + the extra energy left in the battery.
    assert estimate.cost == pytest.approx(estimate.purchase - estimate.revenue)
    assert estimate.revenue == pytest.approx(7.6 * 2.4)
    assert estimate.gain == pytest.approx(
        -estimate.cost + estimate.baseline_cost + estimate.end_value - estimate.baseline_end_value
    )


def test_sale_below_the_price_threshold_keeps_normal_work() -> None:
    rows = hours(sell=0.8)  # threshold 1.0
    estimate = run(day(h14=SELL), rows, soc=80.0)
    assert estimate is not None
    assert not estimate.hours[14].selling
    assert estimate.sold_from_battery == 0.0


def test_raised_slot_soc_holds_the_battery() -> None:
    hold = replace(NORMAL, tou_soc=80)
    estimate = run(day(h0=hold, h1=hold), hours(), soc=80.0)
    assert estimate is not None
    assert estimate.hours[1].soc_end == pytest.approx(80.0)  # the house takes from the grid
    assert estimate.hours[1].grid_import == pytest.approx(0.5)
    assert estimate.hours[2].soc_end < 80.0  # normal again: the battery covers the house


def test_charging_slot_above_its_target_is_a_floor() -> None:
    low_target = replace(CHARGE, tou_soc=30)
    estimate = run(day(h0=low_target), hours(), soc=60.0)
    assert estimate is not None
    assert estimate.hours[0].soc_end < 60.0  # discharges to the house, no grid charge
    assert estimate.hours[0].grid_import == pytest.approx(0.0)


def test_the_current_hour_counts_only_what_is_left() -> None:
    rows = hours()
    rows[0] = replace(rows[0], fraction=0.25)
    estimate = run(day(), rows, soc=10.0)  # empty battery: the house is all import
    assert estimate is not None
    assert estimate.hours[0].grid_import == pytest.approx(0.125)


def test_slot_power_caps_the_sale() -> None:
    """D-123: the ToU slot power limits the discharge, not only current x voltage."""
    fast = replace(SELL, discharge_current_a=200, export_limit_w=20000)  # 10 kW by current
    rows = hours(load=0.0, sell=2.0)
    big = EstimateLimits(capacity_kwh=40.0, soc_min=10, voltage_v=50.0)
    free = estimate_schedule(day(h0=fast), day(), rows, soc_now=100, limits=big, tz=UTC)
    capped = estimate_schedule(
        day(h0=fast),
        day(),
        rows,
        soc_now=100,
        limits=replace(big, slot_power_w=8000),
        tz=UTC,
    )
    assert free is not None
    assert capped is not None
    assert free.hours[0].grid_export == pytest.approx(10.0)
    assert capped.hours[0].grid_export == pytest.approx(8.0)


def test_charging_voltage_does_not_inflate_the_discharge() -> None:
    """D-123: a 54 V reading (charging) counts as the nominal 51.2 V for the discharge."""
    fast = replace(SELL, discharge_current_a=200, export_limit_w=20000)
    rows = hours(load=0.0, sell=2.0)
    high = EstimateLimits(capacity_kwh=40.0, soc_min=10, voltage_v=54.0)
    estimate = estimate_schedule(day(h0=fast), day(), rows, soc_now=100, limits=high, tz=UTC)
    assert estimate is not None
    assert estimate.hours[0].grid_export == pytest.approx(200 * 51.2 / 1000)


def test_no_estimate_without_prices_or_consumption() -> None:
    rows = hours()
    rows[5] = replace(rows[5], load=None)
    assert run(day(), rows) is None
    rows = hours()
    rows[7] = replace(rows[7], buy=None)
    assert run(day(), rows) is None


def test_sell_floor_keeps_a_thin_sale_normal() -> None:
    """D-130: like the runtime, a Sell hour below its floor runs as normal work."""
    rows = hours(load=0.0)
    for h in (14, 15):
        rows[h] = replace(rows[h], buy=1.2, sell=2.4)
    schedule = day(**{f"h{h}": CHARGE for h in range(5)}, h14=SELL, h15=SELL)

    def at(floor: float | None):  # type: ignore[no-untyped-def]
        floored = [replace(r, sell_floor=floor) for r in rows]
        result = estimate_schedule(schedule, day(), floored, soc_now=20.0, limits=LIMITS, tz=UTC)
        assert result is not None
        return result

    assert not at(2.5).hours[14].selling
    assert not at(None).hours[14].selling
    assert at(2.3).hours[14].selling


def test_sale_held_by_its_floor_exports_no_pv_like_the_runtime() -> None:
    """D-154: compile_runtime turns PV export off in a blocked Sell hour (fail closed)."""
    rows = hours(load=0.0)
    rows[12] = replace(rows[12], pv=3.0, sell=2.4, sell_floor=2.5)
    estimate = run(day(h12=SELL), rows, soc=100.0)
    assert estimate is not None
    assert not estimate.hours[12].selling
    assert estimate.hours[12].grid_export == pytest.approx(0.0)


def test_battery_sale_of_the_current_hour_counts_only_its_part_of_the_pv() -> None:
    """D-154: the hour under way simulates a quarter of its PV, so its surplus is a quarter."""
    rows = hours(load=0.0)
    rows[0] = replace(rows[0], pv=4.0, sell=2.4, fraction=0.25)
    estimate = run(day(h0=SELL), rows, soc=80.0)
    assert estimate is not None
    # 1.25 kWh exported in the quarter (5 kW limit): 1.0 of PV, 0.25 from the battery.
    assert estimate.hours[0].grid_export == pytest.approx(1.25)
    assert estimate.sold_from_battery == pytest.approx(0.25)


def test_sale_starting_at_its_stop_charges_the_battery_from_pv() -> None:
    """D-156: at its stop the runtime works normally, so PV charges the battery, not the grid."""
    rows = hours(load=0.0)
    rows[12] = replace(rows[12], pv=3.0, sell=2.4)
    estimate = run(day(h12=SELL), rows, soc=20.0)  # SELL stops at 20 %
    assert estimate is not None
    assert not estimate.hours[12].selling
    assert estimate.hours[12].soc_end > 40.0
    assert estimate.hours[12].grid_export == pytest.approx(0.0)
