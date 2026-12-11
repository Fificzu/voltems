"""Horizon assembly."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.planner.dp import AFTER_WINDOW, BEFORE_WINDOW, IN_WINDOW
from custom_components.voltems.planner.inputs import (
    HourData,
    build_horizon,
    horizon_end,
    sale_phase,
    sell_estimates,
)

TZ = ZoneInfo("Europe/Warsaw")


def test_horizon_runs_to_the_end_of_tomorrow() -> None:
    now = datetime(2026, 11, 6, 21, 37, tzinfo=TZ)
    end = horizon_end(now, TZ)
    assert end == datetime(2026, 11, 8, 0, tzinfo=TZ).astimezone(UTC)
    rows = build_horizon(now, end, {}, {}, TZ)
    assert rows[0].start == datetime(2026, 11, 6, 20, tzinfo=UTC)  # 21:00 local
    assert len(rows) == 27


def test_unknown_sell_takes_the_median_of_the_same_hour() -> None:
    history = [
        (datetime(2026, 11, d, 18, tzinfo=TZ), price)
        for d, price in ((1, 1.0), (2, 2.0), (3, 1.5), (4, None))
    ]
    estimates = sell_estimates(history, TZ)
    assert estimates == {18: 1.5}
    now = datetime(2026, 11, 6, 18, tzinfo=TZ)
    start = now.astimezone(UTC)
    hours = {start: HourData(buy=1.19, sell=None, load=1.0)}
    rows = build_horizon(now, start + timedelta(hours=2), hours, estimates, TZ)
    assert (rows[0].sell, rows[0].sell_estimated, rows[0].buy) == (1.5, True, 1.19)
    assert (rows[1].sell, rows[1].sell_estimated, rows[1].buy) == (None, False, None)


def test_sale_phase_from_todays_sales() -> None:
    assert sale_phase([False] * 10, 9) == BEFORE_WINDOW
    assert sale_phase([False] * 9 + [True], 9) == IN_WINDOW  # selling now
    assert sale_phase([False] * 8 + [True, False], 9) == IN_WINDOW  # may continue
    assert sale_phase([False, True] + [False] * 8, 9) == AFTER_WINDOW
    assert sale_phase([False] * 5, 9) == BEFORE_WINDOW  # missing hours: no sale seen


def test_the_current_hour_carries_the_share_still_ahead() -> None:
    """D-126: at 00:33 the plan has 27 minutes of the current hour, the rest full hours."""
    now = datetime(2026, 11, 18, 0, 33, tzinfo=TZ)
    rows = build_horizon(now, now + timedelta(hours=3), {}, {}, TZ)
    assert rows[0].fraction == pytest.approx(27 / 60)
    assert all(r.fraction == 1.0 for r in rows[1:])
    on_the_hour = build_horizon(now.replace(minute=0), now + timedelta(hours=3), {}, {}, TZ)
    assert on_the_hour[0].fraction == 1.0
