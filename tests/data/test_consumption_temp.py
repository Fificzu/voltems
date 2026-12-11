"""Consumption forecast v3 from the outdoor temperature (D-133), on synthetic history."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.data.consumption_temp import (
    MIN_TEMPERATURE_DAYS,
    TOTAL_MAX,
    fit_line,
    fit_temperature_model,
    heating_degrees,
    temperature_days,
)

TZ = ZoneInfo("Europe/Warsaw")
TODAY = date(2026, 11, 25)  # Wednesday


def _hours(day: date) -> list[datetime]:
    start = datetime(day.year, day.month, day.day, tzinfo=TZ)
    return [(start + timedelta(hours=h)).astimezone(UTC) for h in range(24)]


def history(days: int, *, kwh_per_hdd: float = 1.0, base: float = 10.0):  # type: ignore[no-untyped-def]
    """Days before TODAY: a flat house of ``base`` kWh plus ``kwh_per_hdd`` per heating degree."""
    load: dict[datetime, float] = {}
    temp: dict[datetime, float] = {}
    for k in range(1, days + 1):
        day = TODAY - timedelta(days=k)
        t = 10.0 - (k % 7)  # 4..10 degC
        total = base + kwh_per_hdd * heating_degrees(t)
        for h in _hours(day):
            load[h] = total / 24
            temp[h] = t
    return load, temp


def test_heating_degrees() -> None:
    assert heating_degrees(20.0) == 0.0
    assert heating_degrees(5.0) == pytest.approx(10.0)


def test_fit_recovers_the_line_with_and_without_free_days() -> None:
    rows = [(h, 0.0, 10.0 + 1.5 * h) for h in (2.0, 5.0, 8.0, 11.0)]
    a, b, c = fit_line(rows) or (0, 0, 0)
    assert (a, b, c) == pytest.approx((10.0, 1.5, 0.0))
    rows += [(h, 1.0, 13.0 + 1.5 * h) for h in (3.0, 6.0)]
    a, b, c = fit_line(rows) or (0, 0, 0)
    assert (a, b, c) == pytest.approx((10.0, 1.5, 3.0))


def test_model_scales_the_shape_to_the_temperature_total() -> None:
    load, temp = history(28)
    model = fit_temperature_model(load, temp, TZ, TODAY)
    assert model is not None
    assert model.b == pytest.approx(1.0, abs=0.05)
    cold = dict(model.hours(_hours(TODAY), TZ, 0.0))  # 15 heating degrees
    mild = dict(model.hours(_hours(TODAY), TZ, 10.0))  # 5 heating degrees
    assert sum(v or 0 for v in cold.values()) == pytest.approx(25.0, rel=0.02)
    assert sum(v or 0 for v in mild.values()) == pytest.approx(15.0, rel=0.02)


def test_too_few_temperature_days_keep_v2() -> None:
    load, temp = history(28)
    short = {
        t: v
        for t, v in temp.items()
        if t >= _hours(TODAY - timedelta(days=MIN_TEMPERATURE_DAYS - 1))[0]
    }
    assert fit_temperature_model(load, short, TZ, TODAY) is None
    assert temperature_days(short, TZ, TODAY) == MIN_TEMPERATURE_DAYS - 1


def test_total_never_runs_away_from_the_shape() -> None:
    load, temp = history(28, kwh_per_hdd=3.0)
    model = fit_temperature_model(load, temp, TZ, TODAY)
    assert model is not None
    shape_total = sum(model.shape.shape(h.astimezone(TZ)) or 0 for h in _hours(TODAY))
    frozen = dict(model.hours(_hours(TODAY), TZ, -40.0))
    assert sum(v or 0 for v in frozen.values()) == pytest.approx(TOTAL_MAX * shape_total)
