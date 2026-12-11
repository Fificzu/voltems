"""Day rhythm of the house: at home in the morning or in the evening (D-134).

Some houses have two kinds of days (e.g. shift work): "morning" days with cooking and laundry
before noon, "evening" days with little use until 15-16 and most of it afterwards. The mean
shape of v2/v3 mixes both and misses the day-time blocks by 2-3 kWh.

- Each past day is labelled by the user (Store) or, without a label, by its own share of the
  7-14 h energy in 7-21 h (``MORNING_SHARE`` / ``EVENING_SHARE``; in between: mixed, unlabelled).
- For each rhythm the mean normalized 7-21 h shape over ``SHAPE_DAYS`` days. The rhythm does not
  replace the base shape: the base (v2/v3) hours of 7-21 h are multiplied by
  rhythm shape / mean shape of all days and scaled back to their own sum. So the night hours, the
  day total and a recent change of the base shape (heating moved to the night) stay untouched.
- The rhythm of a day: the user's label, else, from ``RECOGNIZE_FROM`` on, recognized from the
  energy of 7 h until now (log-normal likelihood per rhythm, prior from the last
  ``PRIOR_DAYS`` days); before that: no adjustment (the mix of both is the base itself).

Backtest 27.10-24.11 (20 workdays, each day only from data before it), versus v3: with the
rhythm known, hourly error -6 %, day blocks 7-15 h -46 % and 15-22 h -32 %; recognized at 11:00,
hours 11-21: hourly -1 %, blocks -10 % and -22 %. At 9:00 recognition was worse than v3.

Pure, no HA imports.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from enum import StrEnum
import math
from typing import Final

DAY_FROM: Final = 7  # first hour of the rhythm block
DAY_TO: Final = 22  # end (exclusive)
SPLIT: Final = 15  # share = energy of [DAY_FROM, SPLIT) / energy of [DAY_FROM, DAY_TO)
MORNING_SHARE: Final = 0.45  # unlabelled day at or above: morning
EVENING_SHARE: Final = 0.35  # at or below: evening
SHAPE_DAYS: Final = 28
PRIOR_DAYS: Final = 14
MIN_RHYTHM_DAYS: Final = 2  # days of each rhythm needed for a model
RECOGNIZE_FROM: Final = 11  # local hour; needs every hour from DAY_FROM until then
SIGMA: Final = 0.5  # spread of log(measured / expected) in the recognition
HOURS: Final = DAY_TO - DAY_FROM


class Rhythm(StrEnum):
    """Who is at home when."""

    MORNING = "morning"  # at home in the morning
    EVENING = "evening"  # at home in the afternoon and evening


def local_hours(hourly: Mapping[datetime, float], tz: tzinfo) -> dict[date, dict[int, float]]:
    """Hourly kWh (hour start UTC) by local day and hour; counter glitches dropped."""
    out: dict[date, dict[int, float]] = {}
    for start, kwh in hourly.items():
        if not math.isfinite(kwh) or kwh < 0:
            continue
        local = start.astimezone(tz)
        out.setdefault(local.date(), {})[local.hour] = kwh
    return out


def _block(hours: Mapping[int, float]) -> list[float] | None:
    """Return the kWh of hours DAY_FROM..DAY_TO-1; None when any is missing."""
    if any(h not in hours for h in range(DAY_FROM, DAY_TO)):
        return None
    return [hours[h] for h in range(DAY_FROM, DAY_TO)]


def day_share(hours: Mapping[int, float]) -> float | None:
    """Share of the morning part in the day block; None without a full block or energy."""
    block = _block(hours)
    if block is None or (total := sum(block)) <= 0:
        return None
    return sum(block[: SPLIT - DAY_FROM]) / total


def classify(share: float) -> Rhythm | None:
    """Rhythm of an unlabelled day from its share; None for a mixed day."""
    if share >= MORNING_SHARE:
        return Rhythm.MORNING
    if share <= EVENING_SHARE:
        return Rhythm.EVENING
    return None


def _mean(shapes: Sequence[Sequence[float]]) -> tuple[float, ...]:
    return tuple(sum(s[i] for s in shapes) / len(shapes) for i in range(HOURS))


@dataclass(frozen=True, slots=True)
class RhythmModel:
    """Normalized day-block shapes per rhythm and of all days."""

    morning: tuple[float, ...]
    evening: tuple[float, ...]
    mean: tuple[float, ...]
    prior_morning: float  # share of morning days among recent labelled days
    morning_days: int
    evening_days: int

    def adjust(self, base: Mapping[int, float], weight_morning: float) -> dict[int, float]:
        """Return ``base`` (local hour -> kWh) with its day block reshaped; same block sum.

        ``weight_morning`` 1.0 is a morning day, 0.0 an evening day. Without a full block in
        ``base`` it is returned unchanged.
        """
        block = _block(base)
        if block is None or (total := sum(block)) <= 0:
            return dict(base)
        raw = []
        for i, kwh in enumerate(block):
            mix = weight_morning * self.morning[i] + (1 - weight_morning) * self.evening[i]
            raw.append(kwh * mix / self.mean[i] if self.mean[i] > 0 else kwh)
        scale = total / s if (s := sum(raw)) > 0 else 1.0
        out = dict(base)
        for i, kwh in enumerate(raw):
            out[DAY_FROM + i] = kwh * scale
        return out

    def recognize(
        self, base: Mapping[int, float], measured: Mapping[int, float], hour: int
    ) -> float | None:
        """Probability of a morning day from the energy of DAY_FROM..``hour``-1.

        None before ``RECOGNIZE_FROM`` or when a measured hour is missing.
        """
        if hour < RECOGNIZE_FROM:
            return None
        hours = range(DAY_FROM, min(hour, DAY_TO))
        if any(h not in measured for h in hours):
            return None
        observed = max(sum(measured[h] for h in hours), 1e-3)
        log_odds = math.log(self.prior_morning / (1 - self.prior_morning))
        for rhythm, sign in ((1.0, 1.0), (0.0, -1.0)):
            shaped = self.adjust(base, rhythm)
            expected = max(sum(shaped.get(h, 0.0) for h in hours), 1e-3)
            log_odds -= sign * (math.log(observed) - math.log(expected)) ** 2 / (2 * SIGMA**2)
        return 1 / (1 + math.exp(-log_odds))


def fit_rhythm_model(
    load: Mapping[datetime, float],
    tz: tzinfo,
    today: date,
    labels: Mapping[date, Rhythm],
) -> RhythmModel | None:
    """Model from the days before ``today``; None without ``MIN_RHYTHM_DAYS`` of each rhythm."""
    by_day = local_hours(load, tz)
    shapes: dict[Rhythm | None, list[list[float]]] = {}
    recent = {Rhythm.MORNING: 0, Rhythm.EVENING: 0}
    for k in range(1, SHAPE_DAYS + 1):
        day = today - timedelta(days=k)
        block = _block(by_day.get(day, {}))
        if block is None or (total := sum(block)) <= 0:
            continue
        rhythm = labels.get(day)
        if rhythm is None:
            rhythm = classify(sum(block[: SPLIT - DAY_FROM]) / total)
        shapes.setdefault(rhythm, []).append([kwh / total for kwh in block])
        if rhythm is not None and k <= PRIOR_DAYS:
            recent[rhythm] += 1
    morning = shapes.get(Rhythm.MORNING, [])
    evening = shapes.get(Rhythm.EVENING, [])
    if len(morning) < MIN_RHYTHM_DAYS or len(evening) < MIN_RHYTHM_DAYS:
        return None
    labelled = recent[Rhythm.MORNING] + recent[Rhythm.EVENING]
    prior = recent[Rhythm.MORNING] / labelled if labelled else 0.5
    return RhythmModel(
        morning=_mean(morning),
        evening=_mean(evening),
        mean=_mean([s for group in shapes.values() for s in group]),
        prior_morning=min(0.95, max(0.05, prior)),
        morning_days=len(morning),
        evening_days=len(evening),
    )
