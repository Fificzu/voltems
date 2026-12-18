"""Domain model of a day schedule and of the inverter's time-of-use program (D-060).

Pure data, no HA imports. The same types serve Manual (user-edited draft) and AUTO (planner).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
import re
from typing import Any, Final

MINUTES_PER_DAY: Final = 24 * 60
HOURS_PER_DAY: Final = 24
# ``H:MM`` / ``HH:MM``, or ``HH:MM:00`` as an HA ``time`` entity shows it (D-158). Deye starts
# are whole minutes: other seconds are not a valid start.
_HMM: Final = re.compile(r"^(?P<h>\d{1,2}):(?P<m>\d{2})(?::00)?$")


class Mode(StrEnum):
    """What an hour does. "Hold SOC" is ``NORMAL`` with a raised ToU SOC (D-060)."""

    NORMAL = "normal"
    CHARGE = "charge"
    SELL = "sell"


class PvExport(StrEnum):
    """Whether PV surplus (never battery energy) may go to the grid ("Solar Sell")."""

    BY_PRICE = "by_price"
    ALWAYS = "always"
    NEVER = "never"


class WorkMode(StrEnum):
    """Canonical inverter work mode (the preset maps it to a source option)."""

    SELLING_FIRST = "selling_first"
    ZERO_EXPORT_LOAD = "zero_export_load"
    ZERO_EXPORT_CT = "zero_export_ct"


NORMAL_VARIANTS: Final = frozenset({WorkMode.ZERO_EXPORT_LOAD, WorkMode.ZERO_EXPORT_CT})


class SlotCharge(StrEnum):
    """Canonical ``progN_charge`` value: which source may charge the battery in the slot."""

    NONE = "none"
    GRID = "grid"
    GEN = "gen"
    GRID_GEN = "grid_gen"


@dataclass(frozen=True, slots=True, kw_only=True)
class HourSetting:
    """Concrete settings of one hour: a copy of a mode profile, possibly edited by the user.

    Fields that do not apply to ``mode`` are kept (so switching modes back and forth in the
    draft loses nothing) but ignored by the compiler.
    """

    mode: Mode
    # NORMAL/SELL: discharge floor of the slot; CHARGE: charge target.
    tou_soc: int
    charge_current_a: float
    discharge_current_a: float
    export_limit_w: int
    # PLN/kWh; None = no threshold.
    min_sell_price: float | None = None
    # NORMAL/CHARGE only.
    pv_export: PvExport = PvExport.BY_PRICE
    # CHARGE only.
    grid_charge: bool = False
    grid_charge_current_a: float | None = None
    # SELL only: stop selling (fall back to normal) at this SOC; software rule, runtime (E4b).
    sell_stop_soc: int | None = None


@dataclass(frozen=True, slots=True)
class DaySchedule:
    """24 hourly settings starting at local midnight."""

    hours: tuple[HourSetting, ...]

    def __post_init__(self) -> None:
        if len(self.hours) != HOURS_PER_DAY:
            msg = f"A day schedule needs {HOURS_PER_DAY} hours, got {len(self.hours)}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class Installation:
    """Per-installation settings that are not part of any mode profile (D-060)."""

    # Depends on the wiring: everything on LOAD, or loads also on the grid side behind a CT.
    normal_variant: WorkMode
    # Written to every ``progN_power`` (battery power limit of a slot).
    slot_power_w: int

    def __post_init__(self) -> None:
        if self.normal_variant not in NORMAL_VARIANTS:
            msg = f"Not a normal-operation variant: {self.normal_variant}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class Limits:
    """Value ranges of the target entities. ``None`` = unknown (the guard checks again)."""

    soc_min: int = 0
    soc_max: int = 100
    charge_current_max_a: float | None = None
    discharge_current_max_a: float | None = None
    grid_charge_current_max_a: float | None = None
    export_limit_max_w: int | None = None


@dataclass(frozen=True, slots=True)
class ToUSlot:
    """One program of the inverter; lasts until the next slot's start (the last one wraps)."""

    start_min: int
    soc: int
    power_w: int
    charge: SlotCharge


@dataclass(frozen=True, slots=True)
class ToUProgram:
    """The complete time-of-use program, slot 1 first."""

    slots: tuple[ToUSlot, ...]

    @property
    def times(self) -> tuple[int, ...]:
        """Slot start times in minutes from midnight."""
        return tuple(slot.start_min for slot in self.slots)

    def slot_at(self, minute: int) -> int:
        """0-based index of the slot active at ``minute``.

        Slot ``i`` covers the cyclic interval ``[start_i, start_{i+1})``; the last one wraps to
        slot 1. Zero-length slots (equal neighbouring starts) are never active.
        """
        count = len(self.slots)
        times = self.times
        for index in range(count):
            start, end = times[index], times[(index + 1) % count]
            length = (end - start) % MINUTES_PER_DAY
            if (minute - start) % MINUTES_PER_DAY < length:
                return index
        # All starts equal: no interval is non-empty; the last slot is the whole day.
        return count - 1


@dataclass(frozen=True, slots=True)
class RuntimeState:
    """Global inverter parameters for one hour (they are not part of a ToU slot)."""

    work_mode: WorkMode
    solar_export: bool
    export_limit_w: int
    charge_current_a: float
    discharge_current_a: float
    # Constant over the day (D-060): on when any hour charges from the grid.
    grid_charge_enabled: bool
    # None = not relevant this hour (left as it is).
    grid_charge_current_a: float | None
    sell_stop_soc: int | None
    # A SELL hour fell back to normal (price unknown or below the threshold).
    sell_blocked: bool = False
    # Export decision needed a price that is not known (fail-closed: no export).
    price_unknown: bool = False
    # SELL hours only, for the log (D-138): the hour's SELL price, the slot's own minimum and
    # the sale floor (what the kWh sold costs plus the margin; None = not weighed, AUTO).
    sell_price: float | None = None
    sell_min_price: float | None = None
    sell_floor: float | None = None


def format_hmm(minutes: int) -> str:
    """Minutes from midnight as the inverter's ``H:MM``."""
    if not 0 <= minutes < MINUTES_PER_DAY:
        msg = f"Minute of day out of range: {minutes}"
        raise ValueError(msg)
    return f"{minutes // 60}:{minutes % 60:02d}"


def parse_hmm(value: str) -> int | None:
    """``H:MM`` / ``HH:MM`` (``:00`` seconds allowed) as minutes from midnight, else ``None``."""
    match = _HMM.match(value.strip())
    if match is None:
        return None
    hour, minute = int(match["h"]), int(match["m"])
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute


def hour_to_dict(hour: HourSetting) -> dict[str, object]:
    """Serialise for the Store, the options and the websocket API."""
    return {
        "mode": hour.mode.value,
        "tou_soc": hour.tou_soc,
        "charge_current_a": hour.charge_current_a,
        "discharge_current_a": hour.discharge_current_a,
        "export_limit_w": hour.export_limit_w,
        "min_sell_price": hour.min_sell_price,
        "pv_export": hour.pv_export.value,
        "grid_charge": hour.grid_charge,
        "grid_charge_current_a": hour.grid_charge_current_a,
        "sell_stop_soc": hour.sell_stop_soc,
    }


def _opt_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _opt_int(value: Any) -> int | None:
    return None if value is None else int(value)


def hour_from_dict(data: Mapping[str, Any]) -> HourSetting:
    """Deserialise; raises ``KeyError``/``ValueError``/``TypeError`` on malformed data."""
    if not isinstance(data.get("grid_charge", False), bool):
        msg = "grid_charge must be a boolean"
        raise TypeError(msg)
    return HourSetting(
        mode=Mode(data["mode"]),
        tou_soc=int(data["tou_soc"]),
        charge_current_a=float(data["charge_current_a"]),
        discharge_current_a=float(data["discharge_current_a"]),
        export_limit_w=int(data["export_limit_w"]),
        min_sell_price=_opt_float(data.get("min_sell_price")),
        pv_export=PvExport(data.get("pv_export", PvExport.BY_PRICE.value)),
        grid_charge=bool(data.get("grid_charge", False)),
        grid_charge_current_a=_opt_float(data.get("grid_charge_current_a")),
        sell_stop_soc=_opt_int(data.get("sell_stop_soc")),
    )


def schedule_to_list(schedule: DaySchedule) -> list[dict[str, object]]:
    """24 serialised hours."""
    return [hour_to_dict(h) for h in schedule.hours]


def schedule_from_list(data: Sequence[Mapping[str, Any]]) -> DaySchedule:
    """Deserialise 24 hours; raises on malformed data."""
    return DaySchedule(tuple(hour_from_dict(h) for h in data))


def program_to_list(program: ToUProgram) -> list[dict[str, object]]:
    """Serialise slots (start in minutes)."""
    return [
        {"start_min": s.start_min, "soc": s.soc, "power_w": s.power_w, "charge": s.charge.value}
        for s in program.slots
    ]


def program_from_list(data: Sequence[Mapping[str, Any]]) -> ToUProgram:
    """Deserialise slots; raises on malformed data."""
    return ToUProgram(
        tuple(
            ToUSlot(int(s["start_min"]), int(s["soc"]), int(s["power_w"]), SlotCharge(s["charge"]))
            for s in data
        )
    )
