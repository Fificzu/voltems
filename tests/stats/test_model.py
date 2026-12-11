"""Statistics model (E7, D-079): settlement, periods, aggregation."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.stats.model import (
    DayRecord,
    HourRecord,
    Period,
    Totals,
    aggregate,
    build_day,
    closed_before,
    day_complete,
    day_hours,
    grid_energy,
    period_range,
    shift,
)

TZ = ZoneInfo("Europe/Warsaw")
BUY, SELL = 1.1937, 0.45


def flat_day(imp: float = 0.0, exp: float = 0.0, *, hours: int = 24, **kw: float) -> DayRecord:
    return DayRecord([HourRecord(imp, exp, buy=BUY, sell=SELL, **kw) for _ in range(hours)])


def test_hour_is_netted_before_pricing() -> None:
    totals = Totals()
    totals.add(HourRecord(imp=1.0, exp=3.0, buy=BUY, sell=SELL))  # sold 2 kWh net
    totals.add(HourRecord(imp=2.5, exp=0.5, buy=BUY, sell=SELL))  # bought 2 kWh net
    assert totals.sold_kwh == pytest.approx(2.0)
    assert totals.sold_pln == pytest.approx(2.0 * SELL)
    assert totals.bought_kwh == pytest.approx(2.0)
    assert totals.bought_pln == pytest.approx(2.0 * BUY)
    assert totals.balance_pln == pytest.approx(2.0 * (SELL - BUY))
    assert totals.export_kwh == pytest.approx(3.5)
    assert totals.missing == 0


def test_missing_price_or_data_is_counted_not_guessed() -> None:
    totals = Totals()
    totals.add(HourRecord(imp=0.0, exp=2.0, buy=BUY, sell=None))
    totals.add(HourRecord(imp=None, exp=None, pv=1.0))
    totals.add(HourRecord(imp=1.0, exp=0.0, buy=BUY, sell=None))  # SELL not needed
    assert totals.missing == 2
    assert totals.sold_pln == 0
    assert totals.bought_pln == pytest.approx(BUY)
    assert totals.pv_kwh == pytest.approx(1.0)


def test_self_consumption_and_battery_efficiency() -> None:
    totals = Totals()
    totals.add(HourRecord(0, 2, pv=8, load=3, chg=4, dis=0, buy=BUY, sell=SELL))
    totals.add(HourRecord(1, 0, pv=0, load=4.5, chg=0, dis=3.6, buy=BUY, sell=SELL))
    # PV used on site: min(8, 3 + 4) = 7 of 8; own share of the load: 3 + 3.6 of 7.5.
    assert totals.self_consumption == pytest.approx(7 / 8)
    assert totals.self_sufficiency == pytest.approx(6.6 / 7.5)
    assert totals.battery_efficiency == pytest.approx(0.9)
    assert Totals().self_consumption is None
    assert Totals().self_sufficiency is None
    assert Totals(charge_kwh=0.1, discharge_kwh=0.1).battery_efficiency is None


def test_shares_hold_up_with_battery_arbitrage() -> None:
    """17.11 shape (D-122): night grid charging, PV by day, an afternoon battery sale."""
    totals = Totals()
    totals.add(HourRecord(4.5, 0, pv=0, load=0.4, chg=3.3, dis=0, buy=BUY, sell=SELL))  # night
    totals.add(HourRecord(0, 2.1, pv=2.6, load=0.4, chg=0.1, dis=0, buy=BUY, sell=SELL))  # noon
    totals.add(HourRecord(0, 4.9, pv=0.3, load=3.3, chg=0, dis=8.5, buy=BUY, sell=SELL))  # sale
    assert totals.export_exceeds_pv is True  # the daily-sum formula would show "—"
    assert totals.import_kwh > totals.load_kwh  # ... and a self-sufficiency of 0 %
    assert totals.self_consumption == pytest.approx((0 + 0.5 + 0.3) / 2.9)
    assert totals.self_sufficiency == pytest.approx((0 + 0.4 + 3.3) / 4.1)


def test_shares_skip_hours_with_unknown_counters() -> None:
    totals = Totals()
    totals.add(HourRecord(0, 0, pv=2, load=1, chg=None, dis=0, buy=BUY, sell=SELL))
    totals.add(HourRecord(0, 0, pv=1, load=1, chg=0, dis=None, buy=BUY, sell=SELL))
    # Hour 1 has no charge (no PV share), hour 2 no discharge (no load share).
    assert totals.self_consumption == pytest.approx(1.0)
    assert totals.self_sufficiency == pytest.approx(1.0)
    assert totals.pv_kwh == pytest.approx(3)


def test_shares_add_up_over_merged_ranges() -> None:
    a, b = Totals(), Totals()
    a.add(HourRecord(0, 0, pv=4, load=1, chg=1, dis=0, buy=BUY, sell=SELL))
    b.add(HourRecord(2, 0, pv=0, load=2, chg=0, dis=0, buy=BUY, sell=SELL))
    a.merge(b)
    assert a.self_consumption == pytest.approx(2 / 4)
    assert a.self_sufficiency == pytest.approx(1 / 3)


def test_record_round_trip() -> None:
    day = DayRecord([HourRecord(1.23456, 0, 2, 3, 0.5, 0.25, 0.5858, None)], backfilled=True)
    restored = DayRecord.from_dict(day.to_dict())
    assert restored.backfilled is True
    assert restored.hours[0] == HourRecord(1.235, 0, 2, 3, 0.5, 0.25, 0.5858, None)
    with pytest.raises(ValueError, match="8 values"):
        HourRecord.from_list([1, 2])


def test_periods_and_navigation() -> None:
    thursday = date(2026, 11, 5)
    assert period_range(Period.DAY, thursday) == (thursday, date(2026, 11, 6))
    assert period_range(Period.WEEK, thursday) == (date(2026, 11, 2), date(2026, 11, 9))
    assert period_range(Period.MONTH, thursday) == (date(2026, 11, 1), date(2026, 12, 1))
    assert period_range(Period.YEAR, thursday) == (date(2026, 1, 1), date(2027, 1, 1))
    assert shift(Period.WEEK, thursday, -1) == date(2026, 10, 26)
    assert shift(Period.MONTH, date(2026, 1, 31), -1) == date(2025, 12, 1)
    assert shift(Period.MONTH, date(2026, 12, 15), 1) == date(2027, 1, 1)
    assert shift(Period.YEAR, thursday, -1) == date(2025, 1, 1)


def test_dst_days_have_23_and_25_hours() -> None:
    assert len(day_hours(date(2026, 3, 29), TZ)) == 23
    assert len(day_hours(date(2026, 10, 25), TZ)) == 25
    assert len(day_hours(date(2026, 11, 6), TZ)) == 24


def test_day_view_has_an_hour_per_bar() -> None:
    days = {date(2026, 10, 25): flat_day(exp=1, hours=25)}
    summary = aggregate(days, Period.DAY, date(2026, 10, 25), today=date(2026, 11, 6), tz=TZ)
    assert len(summary.buckets) == 25
    assert summary.buckets[0].start == "2026-10-24T22:00:00+00:00"
    assert summary.totals.sold_kwh == pytest.approx(25)
    assert summary.totals.missing == 0


def test_week_counts_missing_past_days_but_not_the_future() -> None:
    today = date(2026, 11, 5)  # Thursday
    days = {date(2026, 11, 2): flat_day(exp=1), date(2026, 11, 5): flat_day(exp=1, hours=10)}
    summary = aggregate(days, Period.WEEK, today, today=today, tz=TZ)
    assert summary.buckets[0].start == "2026-11-02"
    assert len(summary.buckets) == 7
    assert summary.totals.sold_kwh == pytest.approx(34)
    # Tuesday and Wednesday are missing (48 h); today's unsettled hours and the future are not.
    assert summary.totals.missing == 48
    assert summary.buckets[6].totals.hours == 0


def test_year_has_monthly_buckets_and_flags_backfill() -> None:
    days = {
        date(2026, 1, 1): DayRecord(flat_day(imp=1).hours, backfilled=True),
        date(2026, 11, 2): flat_day(exp=2),
    }
    summary = aggregate(days, Period.YEAR, date(2026, 6, 1), today=date(2026, 11, 2), tz=TZ)
    assert len(summary.buckets) == 12
    assert summary.buckets[0].start == "2026-01-01"
    assert summary.buckets[0].totals.bought_kwh == pytest.approx(24)
    assert summary.buckets[10].totals.sold_kwh == pytest.approx(48)
    assert summary.buckets[11].totals.hours == 0
    assert summary.backfilled is True
    assert summary.totals.balance_pln == pytest.approx(48 * SELL - 24 * BUY)


def test_build_day_settles_closed_hours_and_freezes_prices() -> None:
    day = date(2026, 11, 6)
    starts = day_hours(day, TZ)
    now = datetime(2026, 11, 6, 9, 20, tzinfo=UTC)  # 10:20 local
    cutoff = closed_before(now, timedelta(minutes=15))
    assert cutoff == datetime(2026, 11, 6, 9, tzinfo=UTC)
    changes = {s: (1.0, 0.0, 0.0, 1.0, 0.0, 0.0) for s in starts}
    prices = {s: (0.5858, None) for s in starts}
    first = build_day(starts, cutoff, changes, prices, None, backfilled=False)
    assert len(first.hours) == 10  # 0:00-10:00 local closed
    assert not day_complete(first, 24)

    # The tariff changed meanwhile: settled hours keep their price, missing SELL gets filled.
    later = {s: (0.9, 0.4) for s in starts}
    end = starts[-1] + timedelta(hours=1)
    second = build_day(
        starts, end, {starts[0]: (2.0, 0.0, None, None, None, None)}, later, first, backfilled=True
    )
    assert len(second.hours) == 24
    assert second.hours[0].imp == 2.0  # newer statistics win
    assert second.hours[0].load == 1.0  # a missing counter keeps the previous value
    assert second.hours[0].buy == 0.5858
    assert second.hours[0].sell == 0.4
    assert second.hours[23].buy == 0.9
    assert second.hours[23].imp is None  # no statistics for that hour
    assert second.backfilled is False  # the flag is set by the first settlement only
    assert not day_complete(second, 24)


def test_days_before_the_history_are_not_missing() -> None:
    days = {date(2026, 6, 8): flat_day(exp=1), date(2026, 6, 10): flat_day(exp=1)}
    summary = aggregate(
        days, Period.YEAR, date(2026, 6, 1), today=date(2026, 6, 10), tz=TZ, since=date(2026, 6, 8)
    )
    assert summary.totals.missing == 24  # only 9.06, a real gap; January-7.06 are not counted


def test_grid_energy_follows_night_charging_and_house_use() -> None:
    night = HourRecord(imp=6.0, exp=0.0, pv=0.0, load=1.0, chg=5.0, dis=0.0)
    morning = HourRecord(imp=0.0, exp=0.0, pv=0.0, load=2.0, chg=0.0, dis=2.0)
    sunny = HourRecord(imp=0.0, exp=0.0, pv=6.0, load=1.0, chg=5.0, dis=0.0)  # PV charge only
    sale = HourRecord(imp=0.0, exp=5.0, pv=0.0, load=1.0, chg=0.0, dis=6.0)  # 1 for the house
    assert grid_energy([night, night]) == pytest.approx(10.0)
    assert grid_energy([night, night, morning]) == pytest.approx(8.0)
    assert grid_energy([night, sunny]) == pytest.approx(5.0)  # PV does not add grid energy
    assert grid_energy([night, sale]) == pytest.approx(4.0)  # the sale took PV energy
    assert grid_energy([night, HourRecord(None, None)]) == pytest.approx(5.0)
