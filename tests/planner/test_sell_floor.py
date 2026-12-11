"""Least SELL price of a Manual Sell hour (D-130, D-131, D-132)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.voltems.planner.model import HourSetting, Mode
from custom_components.voltems.planner.sell_floor import FloorHour, manual_sell_floors
from custom_components.voltems.planner.simulate import Battery

NORMAL = HourSetting(
    mode=Mode.NORMAL, tou_soc=20, charge_current_a=180, discharge_current_a=180, export_limit_w=7500
)
SELL = replace(NORMAL, mode=Mode.SELL, min_sell_price=1.1, sell_stop_soc=20)
PEAK, OFF = (1.1937, 0.3859), (0.5858, 0.1535)  # G12w gross BUY and its distribution
BATTERY = Battery(capacity_kwh=30, floor_kwh=0, wear_pln_kwh=0.06)
REFILL = 0.5858 / (BATTERY.eff_charge * BATTERY.eff_discharge) + 0.06 / BATTERY.eff_discharge


def hour(setting: HourSetting, price: tuple[float, float], load: float | None = 1.0) -> FloorHour:
    return FloorHour(setting, price[0], price[1], 1.0, load, 0.0)


def floors(hours: list[FloorHour], margin: float = 0.3) -> list[float | None]:
    return manual_sell_floors(
        hours, capacity_kwh=30, battery=BATTERY, margin_pln_kwh=margin, cyclic=False
    )


def test_sale_down_to_the_reserve_before_a_dear_day_is_bought_back() -> None:
    """23.11: sold at 7:00 down to 20 %, then the house bought at 1.19 until 21:00."""
    day = [hour(SELL, PEAK), *(hour(NORMAL, PEAK) for _ in range(13)), hour(NORMAL, OFF)]
    assert floors(day)[0] == pytest.approx(1.1937 + 0.3)


def test_stop_soc_that_covers_the_house_needs_only_the_refill() -> None:
    """Selling down to 60 % leaves 12 kWh: enough for 5 dear hours of 1 kWh."""
    keep = replace(SELL, sell_stop_soc=60)
    day = [hour(keep, PEAK), *(hour(NORMAL, PEAK) for _ in range(5)), hour(NORMAL, OFF)]
    assert floors(day)[0] == pytest.approx(REFILL + 0.3)


def test_partly_covered_house_prices_the_share_bought_back() -> None:
    """Down to 25 %: 1.4 kWh left for 4 kWh of house; 2.6 of 7.5 kWh sold is bought back."""
    keep = replace(SELL, sell_stop_soc=25)
    day = [hour(keep, PEAK), *(hour(NORMAL, PEAK) for _ in range(4)), hour(NORMAL, OFF)]
    left = 30 * 0.05 * BATTERY.eff_discharge
    share = (4 - left) / 7.5
    assert floors(day)[0] == pytest.approx(REFILL + share * (1.1937 - REFILL) + 0.3)


def test_sale_right_before_the_cheap_hours_needs_only_the_refill() -> None:
    assert floors([hour(SELL, PEAK), hour(NORMAL, OFF)])[0] == pytest.approx(REFILL + 0.3)


def test_a_run_of_sell_hours_shares_what_its_last_hour_leaves() -> None:
    first = replace(SELL, sell_stop_soc=70)
    last = replace(SELL, sell_stop_soc=20)
    day = [hour(first, PEAK), hour(last, PEAK), hour(NORMAL, PEAK), hour(NORMAL, OFF)]
    result = floors(day)
    assert result[0] == pytest.approx(result[1])  # the run ends at 20 %
    assert result[0] is not None
    assert result[0] > REFILL + 0.3


def test_unknown_consumption_counts_as_bought_back() -> None:
    keep = replace(SELL, sell_stop_soc=60)
    day = [hour(keep, PEAK), hour(NORMAL, PEAK, load=None), hour(NORMAL, OFF)]
    assert floors(day)[0] == pytest.approx(1.1937 + 0.3)


def test_the_deposit_raises_the_floor_on_the_published_price() -> None:
    """D-131: a sale earns SELL x d; at d = 0.8 the 23.11 morning floor is about 1.67."""
    day = [
        FloorHour(SELL, *PEAK, 0.8, 1.0, 0.0),
        *(FloorHour(NORMAL, *PEAK, 0.8, 1.0, 0.0) for _ in range(13)),
        FloorHour(NORMAL, *OFF, 0.8, 1.0, 0.0),
    ]
    weighed_peak = 0.3859 + (1.1937 - 0.3859) * 0.8
    assert floors(day)[0] == pytest.approx((weighed_peak + 0.3) / 0.8)


def test_no_buy_price_fails_closed() -> None:
    day = [FloorHour(SELL, None, None, 1.0, 1.0, 0.0)]
    assert floors(day) == [None]


def test_daily_template_wraps_over_midnight() -> None:
    """Hour 23 sells; hours 0-1 are dear, then 2 is cheap: the house buys back 2 of 7.5 kWh."""
    template = [hour(NORMAL, PEAK), hour(NORMAL, PEAK), hour(NORMAL, OFF), hour(SELL, PEAK)]
    result = manual_sell_floors(
        template, capacity_kwh=30, battery=BATTERY, margin_pln_kwh=0.3, cyclic=True
    )
    assert result[3] == pytest.approx(REFILL + 2 / 7.5 * (1.1937 - REFILL) + 0.3)
