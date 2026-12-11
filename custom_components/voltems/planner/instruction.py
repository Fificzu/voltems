"""Manual instruction for E4a (D-058): what to set by hand on the inverter.

The ToU part is set once. Global parameters that are the same all day are set once too;
parameters that change during the day become "changes at hours" (in E4b ``runtime.py`` makes
them automatically).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from .model import DaySchedule, Mode, PvExport, RuntimeState

Value = str | float | bool

# RuntimeState attribute -> mapping control field.
RUNTIME_FIELDS: Final = (
    ("work_mode", "work_mode"),
    ("solar_export", "solar_export"),
    ("export_limit_w", "export_limit_power"),
    ("charge_current_a", "battery_max_charge_current"),
    ("discharge_current_a", "battery_max_discharge_current"),
    ("grid_charge_enabled", "grid_charge_enabled"),
    ("grid_charge_current_a", "grid_charge_battery_current"),
)


def _value(state: RuntimeState, attr: str) -> Value | None:
    value = getattr(state, attr)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):  # StrEnum -> plain value
        return str(value)
    return float(value)


@dataclass(frozen=True, slots=True)
class RuntimePlan:
    """Global parameters: set once, plus changes at hour boundaries (cyclic over the day)."""

    constant: dict[str, Value] = field(default_factory=dict)
    # Values of the varying parameters at 0:00 (the day starts with them).
    initial: dict[str, Value] = field(default_factory=dict)
    changes: dict[int, dict[str, Value]] = field(default_factory=dict)
    # Hours whose export/sell decision used today's prices.
    price_based_hours: tuple[int, ...] = ()
    # Hours where selling must stop at a SOC (software rule, by hand in E4a).
    sell_stops: dict[int, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialise for the panel."""
        return {
            "constant": self.constant,
            "initial": self.initial,
            "changes": [{"hour": h, "set": v} for h, v in sorted(self.changes.items())],
            "price_based_hours": list(self.price_based_hours),
            "sell_stops": [{"hour": h, "soc": s} for h, s in sorted(self.sell_stops.items())],
        }


def runtime_plan(schedule: DaySchedule, states: Sequence[RuntimeState]) -> RuntimePlan:
    """Split per-hour global parameters into "set once" and "change at hour"."""
    constant: dict[str, Value] = {}
    initial: dict[str, Value] = {}
    changes: dict[int, dict[str, Value]] = {}
    count = len(states)
    for attr, name in RUNTIME_FIELDS:
        values = [_value(s, attr) for s in states]
        known = {v for v in values if v is not None}
        if not known:
            continue
        if len(known) == 1:
            constant[name] = known.pop()
            continue
        # At 0:00 the last relevant value of the previous day still holds.
        initial[name] = next(v for v in (values[0], *reversed(values)) if v is not None)
        for hour, value in enumerate(values):
            if value is None:
                continue
            # The last relevant value before this hour, cyclically (the program repeats daily).
            previous = next(
                (
                    values[(hour - back) % count]
                    for back in range(1, count)
                    if values[(hour - back) % count] is not None
                ),
                None,
            )
            if value != previous:
                changes.setdefault(hour, {})[name] = value
    price_based = tuple(
        h
        for h, hour in enumerate(schedule.hours)
        if hour.mode is Mode.SELL or hour.pv_export is PvExport.BY_PRICE
    )
    stops = {h: s.sell_stop_soc for h, s in enumerate(states) if s.sell_stop_soc is not None}
    return RuntimePlan(constant, initial, changes, price_based, stops)


def control_differences(
    plan: RuntimePlan, current: Mapping[str, Value | None]
) -> dict[str, dict[str, Value | None]]:
    """Return the "set once" values that differ from what the inverter has now."""
    result: dict[str, dict[str, Value | None]] = {}
    for name, want in plan.constant.items():
        have = current.get(name)
        same = (
            isinstance(want, float)
            and isinstance(have, int | float)
            and not isinstance(have, bool)
            and abs(want - have) < 1e-6
        ) or want == have
        if not same:
            result[name] = {"expected": want, "actual": have}
    return result
