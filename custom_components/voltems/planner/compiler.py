"""Day schedule -> inverter ToU program + global parameters per hour (D-060, D-061).

Rules:
- Hours with an identical slot key (SOC, charge source) form one range.
- The program is cyclic (slot 6 runs until slot 1 starts), so a range over midnight is one
  slot: slot 1 then starts after midnight (e.g. 6:00) and slot 6 closes the day to it (D-064).
  Slot starts are strictly increasing from slot 1 to slot 6, which keeps the write order at
  one write per changed slot (D-062).
- More ranges than slots is a validation error in Manual (the user resolves it); AUTO merges
  ranges before compiling (E6).
- Fewer ranges: first split at boundaries the inverter already has (so an unchanged schedule
  compiles to the physical program without writes), then halve the longest range.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ..adapter.capabilities import Capabilities
from .model import (
    HOURS_PER_DAY,
    MINUTES_PER_DAY,
    DaySchedule,
    HourSetting,
    Installation,
    Limits,
    Mode,
    PvExport,
    RuntimeState,
    SlotCharge,
    ToUProgram,
    ToUSlot,
    WorkMode,
)

SlotKey = tuple[int, SlotCharge]


@dataclass(frozen=True, slots=True)
class Range:
    """Consecutive minutes sharing one slot key, ``[start_min, end_min)``."""

    start_min: int
    end_min: int
    soc: int
    charge: SlotCharge

    @property
    def key(self) -> SlotKey:
        """Slot key shared by the range."""
        return (self.soc, self.charge)

    @property
    def length(self) -> int:
        """Length in minutes."""
        return self.end_min - self.start_min


@dataclass(frozen=True, slots=True)
class Issue:
    """A validation problem; ``code`` is an i18n slug, ``params`` its parameters."""

    code: str
    hours: tuple[int, ...] = ()
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CompileResult:
    """Outcome of compiling a schedule. ``program`` is set only when there are no issues."""

    ranges: tuple[Range, ...]
    issues: tuple[Issue, ...]
    program: ToUProgram | None

    @property
    def ok(self) -> bool:
        """Whether the schedule can be written."""
        return self.program is not None


def slot_key(hour: HourSetting) -> SlotKey:
    """Return what the ToU slot covering this hour must contain."""
    if hour.mode is Mode.CHARGE and hour.grid_charge:
        return (hour.tou_soc, SlotCharge.GRID)
    return (hour.tou_soc, SlotCharge.NONE)


def hour_ranges(schedule: DaySchedule) -> tuple[Range, ...]:
    """Group consecutive hours with the same slot key, cyclically over midnight.

    A range over midnight comes last and ends after 1440 (e.g. 21:00-6:00 = 1260-1800).
    """
    ranges: list[Range] = []
    for index, hour in enumerate(schedule.hours):
        soc, charge = slot_key(hour)
        start = index * 60
        if ranges and ranges[-1].key == (soc, charge):
            last = ranges[-1]
            ranges[-1] = Range(last.start_min, start + 60, soc, charge)
        else:
            ranges.append(Range(start, start + 60, soc, charge))
    if len(ranges) > 1 and ranges[0].key == ranges[-1].key:
        first, last = ranges[0], ranges[-1]
        wrapped = Range(last.start_min, first.end_min + MINUTES_PER_DAY, last.soc, last.charge)
        ranges = [*ranges[1:-1], wrapped]
    return tuple(ranges)


def _out_of(value: float, low: float, high: float | None) -> bool:
    return value < low or (high is not None and value > high)


def validate_hours(schedule: DaySchedule, limits: Limits) -> list[Issue]:
    """Per-hour value checks, grouped by problem so the UI can list affected hours."""
    found: dict[tuple[str, tuple[tuple[str, Any], ...]], list[int]] = {}

    def add(code: str, hour: int, **params: Any) -> None:
        found.setdefault((code, tuple(sorted(params.items()))), []).append(hour)

    soc_range = {"min": limits.soc_min, "max": limits.soc_max}
    for index, hour in enumerate(schedule.hours):
        if _out_of(hour.tou_soc, limits.soc_min, limits.soc_max):
            add("soc_out_of_range", index, **soc_range)
        if _out_of(hour.charge_current_a, 0, limits.charge_current_max_a):
            add("charge_current_out_of_range", index, max=limits.charge_current_max_a)
        if _out_of(hour.discharge_current_a, 0, limits.discharge_current_max_a):
            add("discharge_current_out_of_range", index, max=limits.discharge_current_max_a)
        if _out_of(hour.export_limit_w, 0, limits.export_limit_max_w):
            add("export_limit_out_of_range", index, max=limits.export_limit_max_w)
        if hour.min_sell_price is not None and hour.min_sell_price < 0:
            add("min_sell_price_negative", index)
        if hour.mode is Mode.CHARGE and hour.grid_charge:
            current = hour.grid_charge_current_a
            if current is None:
                add("grid_charge_current_missing", index)
            elif _out_of(current, 0, limits.grid_charge_current_max_a):
                add("grid_charge_current_out_of_range", index, max=limits.grid_charge_current_max_a)
        if hour.mode is Mode.SELL and hour.sell_stop_soc is not None:
            if _out_of(hour.sell_stop_soc, limits.soc_min, limits.soc_max):
                add("sell_stop_soc_out_of_range", index, **soc_range)
            elif hour.sell_stop_soc < hour.tou_soc:
                # The inverter stops at the slot floor anyway; a lower stop is a mistake.
                add("sell_stop_soc_below_floor", index)
    return [Issue(code, tuple(hours), dict(params)) for (code, params), hours in found.items()]


def _preferred_point(rng: Range, preferred: Sequence[int], step_min: int) -> int | None:
    """Return an existing boundary strictly inside ``rng``, nearest its middle."""
    middle = rng.start_min + rng.length // 2
    inside = [
        c
        for t in preferred
        for c in (t, t + MINUTES_PER_DAY)
        if rng.start_min < c < rng.end_min and c % step_min == 0
    ]
    return min(inside, key=lambda t: (abs(t - middle), t)) if inside else None


def _middle_point(rng: Range, step_min: int) -> int | None:
    point = rng.start_min + (rng.length // 2 // step_min) * step_min
    return point if rng.start_min < point < rng.end_min else None


def _fill_slots(
    ranges: Sequence[Range], slots: int, preferred: Sequence[int], step_min: int
) -> list[Range] | None:
    """Split ranges until there are ``slots``: existing boundaries first, then halves."""
    result = list(ranges)
    while len(result) < slots:
        # Longest range first, earliest on ties.
        order = sorted(range(len(result)), key=lambda i: (-result[i].length, i))
        choice = next(
            (
                (i, point)
                for i in order
                if (point := _preferred_point(result[i], preferred, step_min)) is not None
            ),
            None,
        )
        if choice is None:
            index = order[0]
            point = _middle_point(result[index], step_min)
            if point is None:
                return None
            choice = (index, point)
        index, point = choice
        rng = result[index]
        result[index : index + 1] = [
            Range(rng.start_min, point, rng.soc, rng.charge),
            Range(point, rng.end_min, rng.soc, rng.charge),
        ]
    return result


def compile_tou(
    schedule: DaySchedule,
    *,
    installation: Installation,
    limits: Limits,
    capabilities: Capabilities,
    current: ToUProgram | None = None,
) -> CompileResult:
    """Validate ``schedule`` and compile it into a program of ``capabilities.tou_slots``."""
    slots, step_min = capabilities.tou_slots, capabilities.time_step_min
    ranges = hour_ranges(schedule)
    issues = validate_hours(schedule, limits)
    if len(ranges) > slots:
        issues.append(
            Issue(
                "too_many_ranges",
                tuple(r.start_min // 60 for r in ranges),
                {"count": len(ranges), "max": slots},
            )
        )
    if issues:
        return CompileResult(ranges, tuple(issues), None)
    preferred = current.times if current is not None else ()
    filled = _fill_slots(ranges, slots, preferred, step_min)
    if filled is None:
        return CompileResult(ranges, (Issue("cannot_fill_slots", (), {"max": slots}),), None)
    starts = sorted(filled, key=lambda r: r.start_min % MINUTES_PER_DAY)
    program = ToUProgram(
        tuple(
            ToUSlot(r.start_min % MINUTES_PER_DAY, r.soc, installation.slot_power_w, r.charge)
            for r in starts
        )
    )
    return CompileResult(ranges, (), program)


def _price_allows_export(price: float | None, threshold: float | None) -> bool | None:
    """``None`` when the price is unknown (callers fail closed)."""
    if price is None:
        return None
    return price > 0 and price >= (threshold or 0.0)


def compile_runtime(
    schedule: DaySchedule,
    *,
    installation: Installation,
    sell_prices: Sequence[float | None],
    sell_floors: Sequence[float | None] | None = None,
) -> tuple[RuntimeState, ...]:
    """Global parameters for each hour (applied by ``runtime.py`` at hour boundaries, E4b).

    ``sell_prices`` are the final SELL prices (PLN/kWh) of the 24 hours; ``None`` = unknown.
    ``sell_floors`` are the least prices a Sell hour must also reach (what the kWh sold costs
    plus the sale margin, D-130); a ``None`` entry = unknown, so that hour does not sell (fail
    closed). Without ``sell_floors`` only the hours' own thresholds count (AUTO weighed it).
    """
    if len(sell_prices) != HOURS_PER_DAY:
        msg = f"Need {HOURS_PER_DAY} sell prices, got {len(sell_prices)}"
        raise ValueError(msg)
    floors: Sequence[float | None] = (
        sell_floors if sell_floors is not None else [0.0] * HOURS_PER_DAY
    )
    if len(floors) != HOURS_PER_DAY:
        msg = f"Need {HOURS_PER_DAY} sell floors, got {len(floors)}"
        raise ValueError(msg)
    grid_charge_enabled = any(h.mode is Mode.CHARGE and h.grid_charge for h in schedule.hours)
    states: list[RuntimeState] = []
    for index, (hour, price, sell_floor) in enumerate(
        zip(schedule.hours, sell_prices, floors, strict=True)
    ):
        allowed = _price_allows_export(price, hour.min_sell_price)
        work_mode: WorkMode = installation.normal_variant
        sell_blocked = False
        price_unknown = False
        if hour.mode is Mode.SELL:
            if sell_floor is None:
                allowed = None
            elif allowed and price is not None and price < sell_floor:
                allowed = False
            if allowed:
                work_mode, solar_export = WorkMode.SELLING_FIRST, True
            else:
                # Fail closed: an unknown or too low price means no selling and no export.
                sell_blocked, price_unknown, solar_export = True, allowed is None, False
        elif hour.pv_export is PvExport.ALWAYS:
            solar_export = True
        elif hour.pv_export is PvExport.NEVER:
            solar_export = False
        else:
            solar_export, price_unknown = bool(allowed), allowed is None
        grid_current = (
            hour.grid_charge_current_a if hour.mode is Mode.CHARGE and hour.grid_charge else None
        )
        states.append(
            RuntimeState(
                work_mode=work_mode,
                solar_export=solar_export,
                export_limit_w=hour.export_limit_w,
                charge_current_a=hour.charge_current_a,
                discharge_current_a=hour.discharge_current_a,
                grid_charge_enabled=grid_charge_enabled,
                grid_charge_current_a=grid_current,
                sell_stop_soc=hour.sell_stop_soc if work_mode is WorkMode.SELLING_FIRST else None,
                sell_blocked=sell_blocked,
                price_unknown=price_unknown,
                sell_price=price if hour.mode is Mode.SELL else None,
                sell_min_price=hour.min_sell_price if hour.mode is Mode.SELL else None,
                sell_floor=(sell_floors[index] if sell_floors is not None else None)
                if hour.mode is Mode.SELL
                else None,
            )
        )
    return tuple(states)


def program_covers(program: ToUProgram, schedule: DaySchedule) -> bool:
    """Whether every minute of the day runs the slot key its hour asks for."""
    for minute in range(0, MINUTES_PER_DAY, 15):
        slot = program.slots[program.slot_at(minute)]
        if (slot.soc, slot.charge) != slot_key(schedule.hours[minute // 60]):
            return False
    return True
