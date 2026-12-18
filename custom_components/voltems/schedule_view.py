"""The schedule screen from plain inputs (pure; shared with the simulator, D-148).

``ScheduleInputs`` is everything the schedule commands and the AUTO planner read: the mode
profiles, installation settings, entity limits, the physical program, the battery, prices and
forecasts per day, and the live SOC. Home Assistant builds it in ``schedule_context.py`` from the
runtime; the simulator builds it from its own state. Both then compute with this module.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
import logging
from typing import Any, Final, Protocol

from .adapter.capabilities import Capabilities
from .adapter.tou import Value
from .data.forecast_model import ForecastHour
from .data.prices import PriceHour
from .planner.compiler import CompileResult, Issue, compile_runtime, compile_tou
from .planner.estimate import EstimateHour, EstimateLimits, estimate_schedule
from .planner.inputs import HourData, sell_estimates
from .planner.instruction import control_differences, runtime_plan
from .planner.model import (
    HOURS_PER_DAY,
    DaySchedule,
    Installation,
    Limits,
    ToUProgram,
    WorkMode,
    format_hmm,
    schedule_to_list,
)
from .planner.power import NOMINAL_VOLTAGE
from .planner.sell_floor import FloorHour, manual_sell_floors
from .planner.settings import (
    PROFILES_UNREADABLE,
    InstallationSettings,
    Profiles,
    flat_schedule,
    schedule_from_program,
)
from .planner.simulate import Battery
from .setup_logic import BatterySettings

_LOGGER = logging.getLogger(__name__)

# Stand-in used only to get ranges and value issues while installation settings are missing.
_PROBE: Final = Installation(WorkMode.ZERO_EXPORT_CT, 0)
ESTIMATE_HOURS: Final = 24
SELL_HISTORY_DAYS: Final = 7

type PriceDay = Callable[[date], Sequence[PriceHour]]
type ForecastDay = Callable[[date], Sequence[ForecastHour]]
# Number of field writes that would turn the physical program into ``program`` (HA only).
type WriteCounter = Callable[[ToUProgram, ToUProgram], int | None]


@dataclass(frozen=True, slots=True)
class ScheduleInputs:
    """What the schedule screen and the planner read, once per use."""

    now: datetime  # UTC
    tz: tzinfo
    profiles: Profiles
    profiles_saved: bool
    installation_settings: InstallationSettings
    limits: Limits
    capabilities: Capabilities
    physical: ToUProgram | None
    battery: BatterySettings
    price_day: PriceDay
    forecast_day: ForecastDay
    soc: float | None = None
    battery_voltage: float | None = None
    zone_count: int = 0  # zones of the tariff; cheap days exist with more than one
    tou_values: Mapping[str, Value | None] | None = None
    # Inverter values the unsaved default profiles could not read: nothing compiles or plans.
    profiles_unreadable: tuple[str, ...] = ()

    @property
    def local_now(self) -> datetime:
        """``now`` in the installation's time zone."""
        return self.now.astimezone(self.tz)

    def initial_draft(self) -> DaySchedule:
        """Draft rebuilt from the inverter, else 24 h of Normal operation."""
        if self.physical is not None:
            return schedule_from_program(self.physical, self.profiles)
        return flat_schedule(self.profiles)

    def _day_prices(self, day: date) -> list[tuple[float | None, float | None]]:
        prices: list[tuple[float | None, float | None]] = [(None, None)] * HOURS_PER_DAY
        seen: set[int] = set()
        for row in self.price_day(day):
            hour = row.start.astimezone(self.tz).hour
            if hour not in seen:  # DST autumn: the first of the doubled hour
                seen.add(hour)
                prices[hour] = (row.buy_final_pln_kwh, row.sell_final_pln_kwh)
        return prices

    def prices_today(self) -> list[tuple[float | None, float | None]]:
        """Return the final (BUY, SELL) price per local hour of today (None = unknown)."""
        return self._day_prices(self.local_now.date())

    def prices_next(self) -> list[tuple[float | None, float | None, bool]]:
        """(BUY, SELL, tomorrow) of each hour's next occurrence (D-114).

        The draft is a daily cycle: an hour already gone today runs next tomorrow, so it shows
        tomorrow's prices (None until published). The current hour is still today.
        """
        now = self.local_now
        tomorrow = self._day_prices(now.date() + timedelta(days=1))
        today = self._day_prices(now.date())
        return [
            (*tomorrow[h], True) if h < now.hour else (*today[h], False)
            for h in range(HOURS_PER_DAY)
        ]

    def sell_prices_today(self) -> list[float | None]:
        """Return the final SELL price per local hour of today (None = unknown)."""
        return [sell for _, sell in self.prices_today()]

    def sell_floors(self, hours: Sequence[FloorHour], *, cyclic: bool) -> list[float | None]:
        """Least published SELL price per hour a Manual Sell hour must reach (D-130..D-132)."""
        battery = self.battery
        model = Battery(
            capacity_kwh=battery.capacity_kwh, floor_kwh=0.0, wear_pln_kwh=battery.wear_cost_pln_kwh
        )
        return manual_sell_floors(
            hours,
            capacity_kwh=battery.capacity_kwh,
            battery=model,
            margin_pln_kwh=battery.sell_margin_pln_kwh,
            cyclic=cyclic,
        )

    def floor_hours(self, schedule: DaySchedule, *, next_occurrence: bool) -> list[FloorHour]:
        """Each local hour of ``schedule`` with its prices, deposit value and forecast.

        Today's hours, or each hour's next occurrence (an hour gone today runs tomorrow).
        """
        now = self.local_now
        days: list[list[FloorHour]] = []
        for day_offset in (0, 1):
            day = now.date() + timedelta(days=day_offset)
            prices: dict[int, tuple[float | None, float | None]] = {}
            for row in self.price_day(day):
                prices.setdefault(
                    row.start.astimezone(self.tz).hour,
                    (row.buy_final_pln_kwh, row.buy_distribution_pln_kwh),
                )
            forecast: dict[int, tuple[float | None, float | None]] = {}
            for f in self.forecast_day(day):
                forecast.setdefault(
                    f.start.astimezone(self.tz).hour, (f.load, f.pv.p50 if f.pv else None)
                )
            deposit = self.battery.deposit_on(day)
            days.append(
                [
                    FloorHour(
                        schedule.hours[h],
                        *prices.get(h, (None, None)),
                        deposit,
                        *forecast.get(h, (None, None)),
                    )
                    for h in range(HOURS_PER_DAY)
                ]
            )
        today, tomorrow = days
        if not next_occurrence:
            return today
        return [tomorrow[h] if h < now.hour else today[h] for h in range(HOURS_PER_DAY)]

    def compile(self, draft: DaySchedule) -> tuple[CompileResult, Installation | None]:
        """Compile ``draft``; missing installation settings become validation issues."""
        installation, missing = self.installation_settings.resolve(self.physical)
        result = compile_tou(
            draft,
            installation=installation or _PROBE,
            limits=self.limits,
            capabilities=self.capabilities,
            current=self.physical,
        )
        if installation is None:
            issues = (*result.issues, *(Issue(code) for code in missing))
            result = CompileResult(result.ranges, issues, None)
        if self.profiles_unreadable:
            # The default profiles hold entity maxima in place of what could not be read.
            issues = (*result.issues, Issue(PROFILES_UNREADABLE))
            result = CompileResult(result.ranges, issues, None)
        return result, installation


def collect_hours(inputs: ScheduleInputs) -> tuple[dict[datetime, HourData], list[Any]]:
    """Prices and forecasts of today and tomorrow per hour, and past SELL for estimates."""
    today = inputs.local_now.date()
    hours: dict[datetime, HourData] = {}
    for day in (today, today + timedelta(days=1)):
        prices = {r.start: r for r in inputs.price_day(day)}
        for row in inputs.forecast_day(day):
            price = prices.get(row.start)
            hours[row.start] = HourData(
                buy=price.buy_final_pln_kwh if price else None,
                sell=price.sell_final_pln_kwh if price else None,
                pv_p10=row.pv.p10 if row.pv else None,
                pv_p50=row.pv.p50 if row.pv else None,
                load=row.load,
                zone=price.zone if price else None,
                buy_distribution=price.buy_distribution_pln_kwh if price else None,
                deposit_value=inputs.battery.deposit_on(row.start.astimezone(inputs.tz).date()),
            )
    history = [
        (row.start, row.sell_final_pln_kwh)
        for back in range(1, SELL_HISTORY_DAYS + 1)
        for row in inputs.price_day(today - timedelta(days=back))
    ]
    return hours, history


def program_to_dict(program: ToUProgram | None) -> list[dict[str, Any]] | None:
    """Slots for the panel (start as ``H:MM``, charge canonical)."""
    if program is None:
        return None
    return [
        {
            "start": format_hmm(slot.start_min),
            "soc": slot.soc,
            "power_w": slot.power_w,
            "charge": slot.charge.value,
        }
        for slot in program.slots
    ]


def _slots(program: ToUProgram, physical: ToUProgram | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for index, slot in enumerate(program.slots):
        have = physical.slots[index] if physical and index < len(physical.slots) else None
        rows.append(
            {
                "start": format_hmm(slot.start_min),
                "soc": slot.soc,
                "power_w": slot.power_w,
                "charge": slot.charge.value,
                "changed": {
                    "time": have is None or have.start_min != slot.start_min,
                    "soc": have is None or have.soc != slot.soc,
                    "power": have is None or have.power_w != slot.power_w,
                    "charge": have is None or have.charge != slot.charge,
                },
            }
        )
    return rows


def draft_estimate(inputs: ScheduleInputs, draft: DaySchedule) -> dict[str, Any] | None:
    """Estimate the draft against Normal operation over the next 24 h (D-117)."""
    if inputs.soc is None:
        return None
    tz = inputs.tz
    now = inputs.now
    hours, history = collect_hours(inputs)
    estimates = sell_estimates(history, tz)
    start = now.replace(minute=0, second=0, microsecond=0)
    rows: list[EstimateHour] = []
    for k in range(ESTIMATE_HOURS):
        t = start + timedelta(hours=k)
        data = hours.get(t, HourData())
        sell, estimated = data.sell, False
        if sell is None and (guess := estimates.get(t.astimezone(tz).hour)) is not None:
            sell, estimated = guess, True
        fraction = 1 - (now - start) / timedelta(hours=1) if k == 0 else 1.0
        rows.append(
            EstimateHour(
                t,
                data.buy,
                sell,
                estimated,
                data.pv_p50,
                data.load,
                fraction,
                buy_distribution=data.buy_distribution,
                deposit_value=data.deposit_value,
            )
        )
    floors = inputs.sell_floors(
        [
            FloorHour(
                draft.hours[r.start.astimezone(tz).hour],
                r.buy,
                r.buy_distribution,
                r.deposit_value,
                r.load,
                r.pv,
            )
            for r in rows
        ],
        cyclic=False,
    )
    rows = [replace(r, sell_floor=f) for r, f in zip(rows, floors, strict=True)]
    installation, _missing = inputs.installation_settings.resolve(inputs.physical)
    limits = EstimateLimits(
        capacity_kwh=inputs.battery.capacity_kwh,
        soc_min=inputs.limits.soc_min,
        voltage_v=inputs.battery_voltage or NOMINAL_VOLTAGE,
        slot_power_w=installation.slot_power_w if installation else None,
    )
    estimate = estimate_schedule(
        draft,
        flat_schedule(inputs.profiles),
        rows,
        soc_now=inputs.soc,
        limits=limits,
        tz=tz,
    )
    return estimate.to_dict() if estimate is not None else None


def safe_estimate(inputs: ScheduleInputs, draft: DaySchedule) -> dict[str, Any] | None:
    """Return the estimate, or None if it fails: information only, never breaks the view."""
    try:
        return draft_estimate(inputs, draft)
    except Exception:
        _LOGGER.exception("Draft estimate failed")
        return None


class AppliedView(Protocol):
    """The schedule marked as applied (``schedule_store.AppliedSchedule`` satisfies it)."""

    @property
    def hours(self) -> DaySchedule:
        """The hourly schedule."""
        ...

    @property
    def program(self) -> ToUProgram:
        """Its compiled program."""
        ...

    @property
    def at(self) -> datetime:
        """When it was marked applied."""
        ...


def build_view(  # noqa: PLR0913 - explicit inputs of a pure function
    inputs: ScheduleInputs,
    draft: DaySchedule,
    *,
    applied: AppliedView | None,
    sync_status: str,
    tou_revision: int,
    count_writes: WriteCounter | None = None,
) -> dict[str, Any]:
    """Build the complete schedule screen payload."""
    result, installation = inputs.compile(draft)
    instruction: dict[str, Any] | None = None
    if result.program is not None and installation is not None:
        # Each hour's next occurrence (gone today -> tomorrow): what the draft will meet (D-114).
        prices = inputs.prices_next()
        sell_prices = [sell for _, sell, _ in prices]
        states = compile_runtime(
            draft,
            installation=installation,
            sell_prices=sell_prices,
            sell_floors=inputs.sell_floors(
                inputs.floor_hours(draft, next_occurrence=True), cyclic=True
            ),
        )
        plan = runtime_plan(draft, states)
        writes: int | None = None
        if inputs.physical is not None and count_writes is not None:
            writes = count_writes(inputs.physical, result.program)
        instruction = {
            "slots": _slots(result.program, inputs.physical),
            "tou_writes": writes,
            "runtime": plan.to_dict(),
            "control_differences": control_differences(plan, inputs.tou_values or {}),
            # Today's prices decide export and selling (fail-closed without a price).
            "hours": [
                {
                    "sell_price": price,
                    "solar_export": state.solar_export,
                    "sell_blocked": state.sell_blocked,
                    "price_unknown": state.price_unknown,
                }
                for state, price in zip(states, sell_prices, strict=True)
            ],
        }
    settings = inputs.installation_settings
    limits = inputs.limits
    return {
        "draft": schedule_to_list(draft),
        "applied": None
        if applied is None
        else {
            "at": applied.at.isoformat(),
            "matches_draft": applied.hours == draft,
            "program": program_to_dict(applied.program),
        },
        # Market prices of each hour's next occurrence, for the list (D-111, D-114).
        "prices": [
            {"buy": buy, "sell": sell, "tomorrow": tomorrow}
            for buy, sell, tomorrow in inputs.prices_next()
        ],
        # What the draft would earn over the next 24 h against Normal operation (D-117).
        "estimate": safe_estimate(inputs, draft),
        "profiles": inputs.profiles.to_dict(),
        "profiles_saved": inputs.profiles_saved,
        "installation": {
            "normal_variant": settings.normal_variant.value if settings.normal_variant else None,
            "slot_power_w": settings.slot_power_w,
            "slot_power_effective_w": installation.slot_power_w if installation else None,
        },
        "limits": {
            "soc_min": limits.soc_min,
            "soc_max": limits.soc_max,
            "charge_current_max_a": limits.charge_current_max_a,
            "discharge_current_max_a": limits.discharge_current_max_a,
            "grid_charge_current_max_a": limits.grid_charge_current_max_a,
            "export_limit_max_w": limits.export_limit_max_w,
        },
        "reserve_soc": inputs.battery.reserve_soc,
        "capacity_kwh": inputs.battery.capacity_kwh,
        "validation": {
            "ok": result.ok,
            "range_count": len(result.ranges),
            "max_slots": inputs.capabilities.tou_slots,
            "ranges": [
                {
                    "start_hour": r.start_min // 60,
                    "end_hour": r.end_min // 60,
                    "soc": r.soc,
                    "charge": r.charge.value,
                }
                for r in result.ranges
            ],
            "issues": [
                {"code": i.code, "hours": list(i.hours), "params": i.params} for i in result.issues
            ],
        },
        "physical": program_to_dict(inputs.physical),
        "instruction": instruction,
        "sync_status": sync_status,
        "tou_revision": tou_revision,
    }
