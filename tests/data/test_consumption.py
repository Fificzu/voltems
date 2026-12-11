"""Consumption forecast model v1 (pure)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.data.consumption import (
    build_profile,
    forecast,
    trimmed_median,
)

WARSAW = ZoneInfo("Europe/Warsaw")
TODAY = date(2026, 11, 5)  # Thursday


def _history(
    days: int, workday_kwh: float, free_kwh: float, end: date = TODAY
) -> dict[datetime, float]:
    """Flat hourly history: one value per local hour, by day type."""
    history: dict[datetime, float] = {}
    for d in range(1, days + 1):
        day = end - timedelta(days=d)
        free = day.weekday() >= 5 or day == date(2026, 11, 1)
        for hour in range(24):
            local = datetime(day.year, day.month, day.day, hour, tzinfo=WARSAW)
            history[local.astimezone(UTC)] = free_kwh if free else workday_kwh
    return history


def test_trimmed_median_drops_outliers() -> None:
    assert trimmed_median([1, 1, 1, 1, 1, 1, 1, 1, 1, 50]) == 1
    assert trimmed_median([1, 3]) == 2


def test_workdays_and_free_days_are_separate() -> None:
    profile = build_profile(_history(28, 0.5, 1.5), WARSAW, TODAY)
    assert profile.days == 28
    friday = datetime(2026, 11, 6, 10, tzinfo=WARSAW)
    saturday = datetime(2026, 11, 7, 10, tzinfo=WARSAW)
    # 0.7 * median(kind) + 0.3 * recent mean (Mon-Wed: all workdays -> 0.5)
    assert profile.expected(friday) == pytest.approx(0.5)
    assert profile.expected(saturday) == pytest.approx(0.7 * 1.5 + 0.3 * 0.5)
    # Holiday counts as a free day.
    assert profile.expected(datetime(2026, 11, 11, 10, tzinfo=WARSAW)) == pytest.approx(
        0.7 * 1.5 + 0.3 * 0.5
    )


def test_recent_days_shift_the_forecast() -> None:
    history = _history(28, 0.5, 0.5)
    for d in range(1, 4):  # last three days much higher
        day = TODAY - timedelta(days=d)
        for hour in range(24):
            local = datetime(day.year, day.month, day.day, hour, tzinfo=WARSAW)
            history[local.astimezone(UTC)] = 2.0
    profile = build_profile(history, WARSAW, TODAY)
    expected = profile.expected(datetime(2026, 11, 6, 10, tzinfo=WARSAW))
    assert expected is not None
    assert 0.5 < expected < 2.0


def test_glitches_and_today_are_ignored() -> None:
    history = _history(5, 0.5, 0.5)
    history[datetime(2026, 11, 4, 9, tzinfo=UTC)] = -30.0  # counter reset glitch
    history[datetime(2026, 11, 5, 9, tzinfo=UTC)] = 99.0  # today: not learned
    profile = build_profile(history, WARSAW, TODAY)
    assert profile.expected(datetime(2026, 11, 6, 10, tzinfo=WARSAW)) == pytest.approx(0.5)


def test_no_history_is_unknown_not_zero() -> None:
    profile = build_profile({}, WARSAW, TODAY)
    assert profile.days == 0
    hours = [datetime(2026, 11, 5, 10, tzinfo=UTC)]
    assert forecast(profile, hours, WARSAW) == [(hours[0], None)]


def test_missing_hour_falls_back_to_flat_mean() -> None:
    history = {
        datetime(2026, 11, 4, 9, tzinfo=UTC): 1.0,
        datetime(2026, 11, 4, 10, tzinfo=UTC): 3.0,
    }
    profile = build_profile(history, WARSAW, TODAY)
    assert profile.expected(datetime(2026, 11, 6, 3, tzinfo=WARSAW)) == pytest.approx(2.0)


# ── level (v2, D-115) ─────────────────────────────────────────────────


def _rising(base: float, recent: float, recent_days: int) -> dict[datetime, float]:
    """28+5 days at ``base``, then ``recent_days`` days (up to today) at ``recent``."""
    history = _history(33, base, base)
    for d in range(1, recent_days + 1):
        day = TODAY - timedelta(days=d)
        for hour in range(24):
            local = datetime(day.year, day.month, day.day, hour, tzinfo=WARSAW)
            history[local.astimezone(UTC)] = recent
    return history


def test_steady_use_keeps_the_level_at_one() -> None:
    profile = build_profile(_history(33, 0.5, 0.5), WARSAW, TODAY)
    assert profile.level == pytest.approx(1.0)


def test_lasting_rise_lifts_the_forecast() -> None:
    # A cold spell: 5 days 30 % above the month; v1 alone follows only through the 0.3 blend.
    history = _rising(1.0, 1.3, 5)
    profile = build_profile(history, WARSAW, TODAY)
    v1 = build_profile(history, WARSAW, TODAY, level=False)
    at = datetime(2026, 11, 5, 18, tzinfo=WARSAW)
    assert 1.0 < profile.level <= 1.4
    assert v1.expected(at) == pytest.approx(1.0 * 0.7 + 1.3 * 0.3)
    expected = profile.expected(at)
    assert expected is not None
    assert expected == pytest.approx(1.3, rel=0.05)  # close to the new level, not 1.09


def test_level_is_clamped_and_needs_two_days() -> None:
    assert build_profile(_rising(0.5, 5.0, 5), WARSAW, TODAY).level == pytest.approx(1.4)
    assert build_profile(_rising(1.0, 0.1, 5), WARSAW, TODAY).level == pytest.approx(0.8)
    assert build_profile(_rising(1.0, 1.3, 1), WARSAW, TODAY).level != 1.0  # 5 days compared
    short = _history(2, 1.0, 1.0)  # only 2 days at all: nothing to compare them with
    assert build_profile(short, WARSAW, TODAY).level == 1.0
