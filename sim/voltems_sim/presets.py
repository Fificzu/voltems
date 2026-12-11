"""Inverters, houses and cities to start the simulator from (``presets.json``).

The same file feeds the page's bar (it imports the JSON), so the lists exist once. Every value
can be changed in the bar.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, Final

_DATA: Final[dict[str, Any]] = json.loads(
    (Path(__file__).parent / "presets.json").read_text(encoding="utf-8")
)


@dataclass(frozen=True, slots=True)
class Inverter:
    """A Deye low-voltage hybrid (approximate datasheet values)."""

    id: str
    name: str
    phases: int
    rated_w: int
    battery_current_a: int  # max charge and discharge current


@dataclass(frozen=True, slots=True)
class House:
    """A starting point: the bar fills its fields from it."""

    id: str
    city: str
    pv_kwp: float
    tilt: int
    azimuth: int  # Open-Meteo convention: 0 = south, -90 = east, 90 = west
    inverter: str
    battery_kwh: float
    annual_kwh: float  # without the add-ons
    profile: str
    addons: frozenset[str] = field(default_factory=frozenset)
    osd: str = "enea"
    product: str = "enea/enea_g12w_2026"  # "<seller>/<product>" as in the catalog choices


INVERTERS: Final[tuple[Inverter, ...]] = tuple(Inverter(**i) for i in _DATA["inverters"])
HOUSES: Final[tuple[House, ...]] = tuple(
    House(**{**h, "addons": frozenset(h["addons"])}) for h in _DATA["houses"]
)
# Approximate city coordinates, rounded to 0.1° like the integration does for Open-Meteo.
CITIES: Final[dict[str, tuple[float, float]]] = {
    name: (float(lat), float(lon)) for name, (lat, lon) in _DATA["cities"].items()
}
ADDONS: Final[tuple[str, ...]] = tuple(_DATA["addons"])
PROFILES: Final[tuple[str, ...]] = tuple(_DATA["profiles"])


def inverter(inverter_id: str) -> Inverter:
    """Inverter by id; unknown ids fall back to the first one."""
    return next((i for i in INVERTERS if i.id == inverter_id), INVERTERS[0])


def house(house_id: str) -> House:
    """House by id; unknown ids fall back to the first one."""
    return next((h for h in HOUSES if h.id == house_id), HOUSES[0])
