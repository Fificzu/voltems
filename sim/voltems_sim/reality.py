"""What "really" happened in the simulated house: measured PV and consumption (D-148).

AUTO plans on the forecast (PV p50 = median of the Open-Meteo models, consumption from the
household model). Reality differs the way it does at home: PV follows one weather model only
(``REALITY_MODEL``), consumption wobbles around the model by day and by hour. The wobble is
deterministic (seeded by the hour), so a reload, another visitor or a test sees the same week.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, tzinfo
import random
from typing import Any, Final

from custom_components.voltems.data.solcast import Estimate

from . import pv

REALITY_MODEL: Final = "icon_seamless"  # the "measured" PV; the forecast is the models' median
LOAD_DAY_SPREAD: Final = 0.12  # a whole day uses up to ±12 % more or less than modelled
LOAD_HOUR_SPREAD: Final = 0.3  # and each hour up to ±30 % on top
PV_SPREAD: Final = 0.3  # manual weather: clouds the clear-sky model does not know


def wobble(key: str, spread: float) -> float:
    """Deterministic factor around 1 (triangular, within ±``spread``) for ``key``."""
    rng = random.Random(key)  # a str seed is hashed with SHA-512: stable across runs
    return 1 + spread * (rng.random() + rng.random() - 1)


def actual_loads(forecast: Mapping[datetime, float], tz: tzinfo) -> dict[datetime, float]:
    """Measured consumption per hour: the model with a daily and an hourly wobble."""
    out: dict[datetime, float] = {}
    for start, kwh in forecast.items():
        day = start.astimezone(tz).date().isoformat()
        factor = wobble(f"load-day:{day}", LOAD_DAY_SPREAD) * wobble(
            f"load:{start.isoformat()}", LOAD_HOUR_SPREAD
        )
        out[start] = round(kwh * factor, 3)
    return out


def actual_pv_open_meteo(
    payload: Mapping[str, Any], kwp: float, forecast: Mapping[datetime, Estimate]
) -> dict[datetime, float]:
    """Measured PV per hour: ``REALITY_MODEL`` alone; the forecast's p50 where it has no value."""
    measured = pv.from_open_meteo(payload, kwp, model=REALITY_MODEL)
    return {start: measured.get(start, estimate).p50 for start, estimate in forecast.items()}


def actual_pv_manual(forecast: Mapping[datetime, Estimate]) -> dict[datetime, float]:
    """Measured PV for manual weather: the clear-sky p50 with an hourly wobble."""
    return {
        start: round(estimate.p50 * wobble(f"pv:{start.isoformat()}", PV_SPREAD), 3)
        for start, estimate in forecast.items()
    }
