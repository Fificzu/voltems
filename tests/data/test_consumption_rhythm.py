"""Day rhythm of the house (D-134), on synthetic history."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.voltems.data.consumption_rhythm import (
    DAY_FROM,
    DAY_TO,
    RECOGNIZE_FROM,
    Rhythm,
    classify,
    day_share,
    fit_rhythm_model,
    local_hours,
)

TZ = ZoneInfo("Europe/Warsaw")
TODAY = date(2026, 11, 25)  # Wednesday


def _profile(rhythm: Rhythm | None) -> dict[int, float]:
    """KWh per local hour: night 0.5; 7-21 h 1.0, tripled in the rhythm's half.

    Without a rhythm the evening hours make 12 kWh: share 8 / 20 = 0.4, a mixed day.
    """
    out = {h: 0.5 for h in range(24)}
    for h in range(DAY_FROM, DAY_TO):
        morning = h < 15
        out[h] = 1.0 if morning or rhythm is not None else 12 / 7
        if (rhythm is Rhythm.MORNING and morning) or (rhythm is Rhythm.EVENING and not morning):
            out[h] = 3.0
    return out


def _day(day: date, hours: dict[int, float]) -> dict[datetime, float]:
    start = datetime(day.year, day.month, day.day, tzinfo=TZ)
    return {(start + timedelta(hours=h)).astimezone(UTC): kwh for h, kwh in hours.items()}


def history(pattern: list[Rhythm | None], days: int = 28) -> dict[datetime, float]:
    """Days before TODAY, rhythms repeating ``pattern`` (day 1 = yesterday)."""
    load: dict[datetime, float] = {}
    for k in range(1, days + 1):
        load |= _day(TODAY - timedelta(days=k), _profile(pattern[(k - 1) % len(pattern)]))
    return load


ALTERNATING: list[Rhythm | None] = [Rhythm.MORNING, Rhythm.EVENING]


def test_share_and_classification() -> None:
    assert day_share(_profile(Rhythm.MORNING)) == pytest.approx(24 / 31)
    assert day_share(_profile(Rhythm.EVENING)) == pytest.approx(8 / 29)
    assert classify(0.7) is Rhythm.MORNING
    assert classify(0.2) is Rhythm.EVENING
    assert classify(0.4) is None
    hours = _profile(None)
    del hours[12]
    assert day_share(hours) is None  # incomplete block


def test_local_hours_drops_counter_glitches() -> None:
    load = _day(TODAY, {7: 1.0, 8: -3.0, 9: float("nan")})
    assert local_hours(load, TZ) == {TODAY: {7: 1.0}}


def test_no_model_without_both_rhythms() -> None:
    assert fit_rhythm_model(history([Rhythm.MORNING]), TZ, TODAY, {}) is None
    assert fit_rhythm_model({}, TZ, TODAY, {}) is None


def test_adjust_reshapes_the_day_block_only() -> None:
    model = fit_rhythm_model(history(ALTERNATING), TZ, TODAY, {})
    assert model is not None
    assert (model.morning_days, model.evening_days) == (14, 14)
    assert model.prior_morning == pytest.approx(0.5)
    base = _profile(None)
    morning = model.adjust(base, 1.0)
    evening = model.adjust(base, 0.0)
    block = sum(base[h] for h in range(DAY_FROM, DAY_TO))
    for shaped in (morning, evening):
        assert sum(shaped[h] for h in range(DAY_FROM, DAY_TO)) == pytest.approx(block)
        assert all(shaped[h] == base[h] for h in (*range(DAY_FROM), *range(DAY_TO, 24)))
    assert morning[9] > base[9] > evening[9]
    assert morning[18] < base[18] < evening[18]


def test_adjust_leaves_an_incomplete_base_alone() -> None:
    model = fit_rhythm_model(history(ALTERNATING), TZ, TODAY, {})
    assert model is not None
    base = {h: 1.0 for h in range(12)}
    assert model.adjust(base, 1.0) == base


def test_labels_override_the_share() -> None:
    # Every day looks mixed (no rhythm from the share); labels make the model.
    load = history([None])
    assert fit_rhythm_model(load, TZ, TODAY, {}) is None
    labels = {TODAY - timedelta(days=k): Rhythm.EVENING for k in (1, 2, 3)}
    labels |= {TODAY - timedelta(days=k): Rhythm.MORNING for k in (20, 21)}
    model = fit_rhythm_model(load, TZ, TODAY, labels)
    assert model is not None
    assert (model.morning_days, model.evening_days) == (2, 3)
    assert model.prior_morning == pytest.approx(0.05)  # no morning in 14 days, clamped


def test_label_of_today_and_later_is_not_learned() -> None:
    load = history(ALTERNATING) | _day(TODAY, _profile(Rhythm.MORNING))
    model = fit_rhythm_model(load, TZ, TODAY, {TODAY: Rhythm.EVENING})
    assert model is not None
    assert model.evening_days == 14


@pytest.mark.parametrize("rhythm", [Rhythm.MORNING, Rhythm.EVENING])
def test_recognize_the_rhythm_from_the_morning(rhythm: Rhythm) -> None:
    model = fit_rhythm_model(history(ALTERNATING), TZ, TODAY, {})
    assert model is not None
    base = {h: 2.0 if DAY_FROM <= h < DAY_TO else 0.5 for h in range(24)}  # mean level of both
    measured = _profile(rhythm)
    p = model.recognize(base, measured, RECOGNIZE_FROM)
    assert p is not None
    assert p > 0.8 if rhythm is Rhythm.MORNING else p < 0.2  # SIGMA keeps it cautious


def test_recognize_needs_the_hour_and_every_measurement() -> None:
    model = fit_rhythm_model(history(ALTERNATING), TZ, TODAY, {})
    assert model is not None
    base = _profile(None)
    measured = _profile(Rhythm.MORNING)
    assert model.recognize(base, measured, RECOGNIZE_FROM - 1) is None
    del measured[DAY_FROM + 1]
    assert model.recognize(base, measured, RECOGNIZE_FROM) is None
