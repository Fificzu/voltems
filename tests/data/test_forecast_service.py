"""Forecast totals, today's progress and historical accuracy (pure)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.voltems.data.forecast_model import ForecastHour, accuracy, summarize
from custom_components.voltems.data.solcast import Estimate

START = datetime(2026, 11, 4, 23, tzinfo=UTC)  # 00:00 local, 5.11


def _rows(
    pv: Sequence[float | None], actual: Sequence[float | None] | None = None
) -> list[ForecastHour]:
    actual = actual or [None] * len(pv)
    return [
        ForecastHour(
            start=START + timedelta(hours=i),
            pv=Estimate(v, v * 0.5, v * 1.5) if v is not None else None,
            pv_actual=a,
            load=0.5,
            load_actual=None,
        )
        for i, (v, a) in enumerate(zip(pv, actual, strict=True))
    ]


def test_totals_of_a_complete_day() -> None:
    summary = summarize(_rows([0.0] * 8 + [1.0] * 8 + [0.0] * 8), None, None)
    assert summary.pv_complete
    assert summary.pv_p50 == 8
    assert summary.pv_p10 == 4
    assert summary.pv_p90 == 12
    assert summary.load == 12
    assert summary.produced is None  # not today


def test_progress_today_uses_live_production() -> None:
    rows = _rows([0.0] * 8 + [1.0] * 8 + [0.0] * 8)
    now = START + timedelta(hours=10, minutes=30)  # half of the third sunny hour
    summary = summarize(rows, now, produced_live=2.0)
    assert summary.produced == 2.0
    assert summary.remaining == pytest.approx(5.5)
    assert summary.realization == pytest.approx(2.0 / 2.5)
    assert summary.expected_so_far == pytest.approx(2.5)


def test_no_realization_while_the_forecast_so_far_is_small() -> None:
    # 12.11 at 10:23: 0.1 kWh counted against 0.48 kWh expected is mostly the counter step.
    rows = _rows([0.0] * 8 + [0.2] * 8 + [0.0] * 8)
    early = summarize(rows, START + timedelta(hours=10), produced_live=0.1)
    assert early.expected_so_far == pytest.approx(0.4)
    assert early.realization is None
    later = summarize(rows, START + timedelta(hours=11), produced_live=0.3)
    assert later.expected_so_far == pytest.approx(0.6)
    assert later.realization == pytest.approx(0.5)


def test_incomplete_day_has_no_realization() -> None:
    rows = _rows([None] * 12 + [1.0] * 12)  # morning missing (first configuration at noon)
    summary = summarize(rows, START + timedelta(hours=13), produced_live=3.0)
    assert not summary.pv_complete
    assert summary.realization is None
    assert summary.expected_so_far is None
    assert summary.remaining == pytest.approx(11.0)


def test_accuracy_over_full_days_only() -> None:
    day1 = (START - timedelta(days=1), START)
    day2 = (START, START + timedelta(days=1))
    hours1 = [day1[0] + timedelta(hours=i) for i in range(24)]
    hours2 = [day2[0] + timedelta(hours=i) for i in range(24)]
    forecast = {h: Estimate(1, 1, 1) for h in hours1 + hours2}
    actual = {h: 0.8 for h in hours1} | {h: 5.0 for h in hours2[:10]}  # day 2 incomplete
    assert accuracy(forecast, actual, [day1, day2]) == pytest.approx(0.8)
    assert accuracy(forecast, {}, [day1]) is None
