"""Today's energy (kWh since local midnight), D-035.

Primary source: the inverter's daily counters (``day_*`` fields). They are exact per inverter day
and update live. A daily counter only counts once it reported after local midnight: before the
inverter resets it, it still shows yesterday's total (sources publish only on change).

Fallback, per value: the change of the total counter since local midnight from recorder
statistics. Provider-independent, but it starts from the last value published before midnight
(up to ~5 min early, ~1 kWh when charging from the grid at night) and lags up to ~5 min.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
import math
from typing import TYPE_CHECKING, Any, Final

from .adapter.fields import UNIT_FACTORS, catalog
from .adapter.mapping import EntitySnapshot, FieldStatus, InverterMapping, validate_field

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

# Summary attribute -> (daily counter field, total counter field used for statistics).
TODAY_SOURCES: Final = {
    "pv_kwh": ("day_pv_energy", "pv_energy"),
    "load_kwh": ("day_load_energy", "load_energy"),
    "grid_import_kwh": ("day_grid_import_energy", "grid_import_energy"),
    "grid_export_kwh": ("day_grid_export_energy", "grid_export_energy"),
    "battery_charge_kwh": ("day_battery_charge_energy", "battery_charge_energy"),
    "battery_discharge_kwh": ("day_battery_discharge_energy", "battery_discharge_energy"),
}

SOURCE_INVERTER: Final = "inverter"
SOURCE_STATISTICS: Final = "statistics"
SOURCE_MIXED: Final = "mixed"


@dataclass(frozen=True, slots=True)
class TodaySummary:
    """kWh since local midnight; None where no source has a value (shown as "—")."""

    since: datetime
    pv_kwh: float | None = None
    load_kwh: float | None = None
    grid_import_kwh: float | None = None
    grid_export_kwh: float | None = None
    battery_charge_kwh: float | None = None
    battery_discharge_kwh: float | None = None
    # "inverter" | "statistics" | "mixed"; None when there is no value at all.
    source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly representation."""
        data = asdict(self)
        data["since"] = self.since.isoformat()
        return data


def _kwh(value: float | None) -> float | None:
    if value is None or not math.isfinite(value) or value < 0:
        return None
    return round(value, 3)


def day_counter_values(
    mapping: InverterMapping,
    lookup: Callable[[str], EntitySnapshot | None],
    since: datetime,
) -> dict[str, float | None]:
    """Values of the mapped daily counters that reported after ``since`` (local midnight)."""
    defs = catalog(mapping.capabilities.tou_slots)
    values: dict[str, float | None] = {}
    for attr, (day_field, _) in TODAY_SOURCES.items():
        values[attr] = None
        field_mapping = mapping.fields.get(day_field)
        snapshot = lookup(field_mapping.entity_id) if field_mapping else None
        status = validate_field(defs[day_field], field_mapping, snapshot, mapping.capabilities)
        if status is not FieldStatus.OK or snapshot is None:
            continue
        if snapshot.last_reported is None or snapshot.last_reported < since:
            continue  # not reset yet: still yesterday's total
        try:
            raw = float(snapshot.state)
        except ValueError:
            continue
        unit = str(snapshot.attributes.get("unit_of_measurement"))
        values[attr] = _kwh(raw * UNIT_FACTORS[defs[day_field].unit][unit])
    return values


def combine(
    since: datetime,
    day_values: Mapping[str, float | None],
    statistics: Mapping[str, float | None],
) -> TodaySummary:
    """Per value: daily counter first, statistics as fallback; record which sources were used."""
    values: dict[str, float | None] = {}
    used: set[str] = set()
    for attr in TODAY_SOURCES:
        if (day := day_values.get(attr)) is not None:
            values[attr] = day
            used.add(SOURCE_INVERTER)
        elif (stat := _kwh(statistics.get(attr))) is not None:
            values[attr] = stat
            used.add(SOURCE_STATISTICS)
        else:
            values[attr] = None
    source = None if not used else SOURCE_MIXED if len(used) > 1 else next(iter(used))
    return TodaySummary(since=since, source=source, **values)


async def async_statistics_changes(
    hass: HomeAssistant, mapping: InverterMapping, since: datetime, attrs: Iterable[str]
) -> dict[str, float | None]:
    """Change since ``since`` of the total counters behind ``attrs``; {} without recorder."""
    if "recorder" not in hass.config.components:
        return {}
    # Imported lazily: recorder is an after_dependency, not a hard requirement.
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415
    from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
        statistic_during_period,
    )

    entities = {
        attr: mapping.fields[total].entity_id
        for attr in attrs
        if (total := TODAY_SOURCES[attr][1]) in mapping.fields
    }
    if not entities:
        return {}

    def _query() -> dict[str, float | None]:
        return {
            attr: statistic_during_period(
                hass, since, None, entity_id, {"change"}, {"energy": "kWh"}
            ).get("change")
            for attr, entity_id in entities.items()
        }

    result: dict[str, float | None] = await get_instance(hass).async_add_executor_job(_query)
    return result
