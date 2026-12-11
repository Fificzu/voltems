"""Electric heating and the outdoor temperature sources (D-133).

The house's consumption follows the outdoor temperature when it heats with electricity (heat
pump, air conditioners, heating cables). Two sources, chosen by the user:

- ``measure``: the measured outdoor temperature, a temperature sensor (its long-term statistics
  give months of history at once) or a weather entity (its temperature attribute);
- ``forecast``: a weather entity with an hourly forecast.

Pure settings and candidate ranking; reading the values lives in the temperature service.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re
from typing import Any, Final

WEATHER_DOMAIN: Final = "weather"
SENSOR_DOMAIN: Final = "sensor"
# Names that look like an outdoor reading go first; obvious indoor or device readings last.
_OUTDOOR: Final = re.compile(r"(outside|outdoor|zewn|na_zewnatrz|exterior|ambient)", re.IGNORECASE)
_NOT_OUTDOOR: Final = re.compile(
    r"(indoor|wewn|battery|bateria|inverter|radiator|transformer|dhw|flow|return|setpoint|"
    r"czujnik_dymu|smoke|cpu|board)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class HeatingSettings:
    """``entry.options[heating]``: does consumption follow the outdoor temperature."""

    electric: bool = False
    measure: str | None = None  # sensor.* or weather.* entity id
    forecast: str | None = None  # weather.* entity id

    def to_dict(self) -> dict[str, Any]:
        """Serialise for ``entry.options``."""
        return {"electric": self.electric, "measure": self.measure, "forecast": self.forecast}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> HeatingSettings:
        """Defaults for anything missing (no heating, no sources)."""
        raw = raw or {}
        return cls(
            electric=bool(raw.get("electric", False)),
            measure=raw.get("measure") or None,
            forecast=raw.get("forecast") or None,
        )


@dataclass(frozen=True, slots=True)
class Candidate:
    """One offered temperature source."""

    entity_id: str
    name: str
    value: float | None

    def to_dict(self) -> dict[str, Any]:
        """Row for the websocket API."""
        return {"entity_id": self.entity_id, "name": self.name, "value": self.value}


def _rank(candidate: Candidate) -> tuple[int, str]:
    eid = candidate.entity_id
    if eid.startswith(f"{WEATHER_DOMAIN}."):
        group = 1
    elif _OUTDOOR.search(eid) or _OUTDOOR.search(candidate.name):
        group = 0
    elif _NOT_OUTDOOR.search(eid):
        group = 3
    else:
        group = 2
    return group, candidate.name.lower()


def rank_measure(candidates: Iterable[Candidate]) -> list[Candidate]:
    """Outdoor-looking sensors first, weather entities next, other sensors, then indoor ones."""
    return sorted(candidates, key=_rank)


def suggest(measure: list[Candidate], forecast: list[Candidate]) -> tuple[str | None, str | None]:
    """Default sources: the best-ranked measure unless it only looks indoor, the first weather."""
    best = next((c for c in measure if _rank(c)[0] <= 1), None)
    return (best.entity_id if best else None), (forecast[0].entity_id if forecast else None)


def validate(
    settings: HeatingSettings, measure_ids: set[str], forecast_ids: set[str]
) -> dict[str, str]:
    """Field errors (i18n keys); without electric heating the sources are optional."""
    errors: dict[str, str] = {}
    if settings.measure is not None and settings.measure not in measure_ids:
        errors["measure"] = "temperature_source_invalid"
    if settings.forecast is not None and settings.forecast not in forecast_ids:
        errors["forecast"] = "temperature_source_invalid"
    if settings.electric and settings.measure is None:
        errors["measure"] = "temperature_source_required"
    return errors
