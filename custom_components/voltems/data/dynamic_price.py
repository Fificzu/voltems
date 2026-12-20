"""Dynamic BUY price from an HA entity (Pstryk, generic), 05-data-sources.md.

The entity exposes today's (and optionally tomorrow's) prices as a list in its attributes. The
Pstryk integration uses ``today_prices`` / ``tomorrow_prices`` with ``start`` / ``end`` /
``price``; other common shapes (``raw_today``, ``value``, ``start_time``...) are accepted too.
Quarter-hour lists are averaged per hour (an hour needs all its entries). Prices in PLN/MWh are
converted to PLN/kWh. Nothing is guessed: a missing hour stays unknown.

Role (explicit, D-056):
- ``all_in``: the entity price is the final gross BUY price (nothing added);
- ``energy_only``: it is the net energy price incl. excise; distribution from the catalog is added
  exactly once and VAT on top.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
import math
from typing import Any, Final, Literal

TODAY_ATTRIBUTES: Final = ("today_prices", "prices_today", "raw_today", "today", "prices")
TOMORROW_ATTRIBUTES: Final = ("tomorrow_prices", "prices_tomorrow", "raw_tomorrow", "tomorrow")
START_KEYS: Final = ("start", "start_time", "time", "from")
VALUE_KEYS: Final = ("price", "value", "price_gross", "total")
HOUR: Final = timedelta(hours=1)

type Role = Literal["all_in", "energy_only"]
ROLES: Final[tuple[Role, ...]] = ("all_in", "energy_only")


@dataclass(frozen=True, slots=True)
class DynamicSettings:
    """``entry.options[OPT_DYNAMIC]``."""

    entity_id: str
    role: Role = "all_in"

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly representation."""
        return {"entity_id": self.entity_id, "role": self.role}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> DynamicSettings:
        """Inverse of ``to_dict``; raises on malformed data."""
        role = raw.get("role", "all_in")
        if role not in ROLES:
            raise ValueError(f"invalid role: {role!r}")
        return cls(entity_id=str(raw["entity_id"]), role=role)


def _parse_start(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            return None
    else:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else None  # naive times are ambiguous: dropped


def _entries(items: Iterable[Any], scale: float) -> list[tuple[datetime, float]]:
    out: list[tuple[datetime, float]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        start = next((_parse_start(item[k]) for k in START_KEYS if k in item), None)
        raw = next((item[k] for k in VALUE_KEYS if k in item), None)
        try:
            value = float(raw) * scale if raw is not None else math.nan
        except TypeError, ValueError:
            continue
        if start is not None and math.isfinite(value):
            out.append((start, value))
    return out


def hourly_prices(attributes: Mapping[str, Any]) -> dict[datetime, float]:
    """Hour start (UTC) -> PLN/kWh from the entity attributes (today and tomorrow merged)."""
    unit = str(attributes.get("unit_of_measurement", "")).replace(" ", "").lower()
    scale = 0.001 if "mwh" in unit else 1.0
    entries: list[tuple[datetime, float]] = []
    for names in (TODAY_ATTRIBUTES, TOMORROW_ATTRIBUTES):
        for name in names:
            value = attributes.get(name)
            if isinstance(value, list):
                entries.extend(_entries(value, scale))
                break
    if not entries:
        return {}
    starts = sorted({s for s, _ in entries})
    steps = {b - a for a, b in pairwise(starts) if b > a}
    step = min(steps) if steps else HOUR
    per_hour = max(1, round(HOUR / step))
    # Every period of an hour exactly once (17.12 review: 00, 15, 30, 30 averaged to a price
    # without 45). A period repeated with the same value counts once; with another value the
    # hour is unknown (which one holds cannot be told).
    by_start: dict[datetime, set[float]] = defaultdict(set)
    for start, value in entries:
        by_start[start].add(round(value, 6))
    grouped: dict[datetime, dict[datetime, float]] = defaultdict(dict)
    conflicting: set[datetime] = set()
    for start, values in by_start.items():
        hour = start.replace(minute=0, second=0, microsecond=0)
        if len(values) > 1:
            conflicting.add(hour)
        grouped[hour][start] = next(iter(values))
    result: dict[datetime, float] = {}
    for hour, periods in grouped.items():
        expected = {hour + k * step for k in range(per_hour)}
        if hour in conflicting or set(periods) != expected:
            continue  # incomplete or ambiguous hour: unknown
        result[hour] = sum(periods.values()) / per_hour
    return result
