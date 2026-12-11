"""AUTO planning from plain inputs (pure; shared with the simulator, D-148).

``prepare`` gathers the planner's inputs (horizon, prices of the next day, limits, reserve) from
``ScheduleInputs``; ``compute`` runs the planner and fits the schedule into the inverter's slots.
``AutoService`` adds what only Home Assistant has: the statistics behind the grid energy in the
battery, adoption, logging and control.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
import time
from typing import Any, Final

from .data.prices import PriceHour
from .planner.auto import (
    Plan,
    PlanError,
    PlanHourInput,
    PlannerSettings,
    fit_slots,
    grid_sale_tolerance,
    make_plan,
    plan_schedule,
    schedule_cost,
    terminal_price,
)
from .planner.auto_settings import AutoSettings, planner_settings
from .planner.deposit import effective_buy
from .planner.inputs import (
    build_horizon,
    cheap_days,
    horizon_end,
    reserve_floors,
    sell_estimates,
    storm_floors,
)
from .planner.model import HOURS_PER_DAY, DaySchedule, schedule_to_list
from .schedule_view import ScheduleInputs, collect_hours

STORM_MARK: Final = "|storm"  # suffix of the settings signature while the storm reserve is on
SOC_DRIFT_PP: Final = 5.0
# A drift this large replaces the plan whatever the money says (D-140); a smaller one only when
# the adopted schedule, replayed from the SOC now, is worse by more than the hysteresis.
SOC_DRIFT_FORCE_PP: Final = 20.0


def settings_signature(inputs: ScheduleInputs, auto: AutoSettings) -> str:
    """Fingerprint the user's planning configuration; a change replans without hysteresis.

    Built from the configuration only: limits derived from live readings (battery voltage)
    change every run and would bypass the hysteresis (D-077).
    """
    return repr(
        (auto, inputs.battery, inputs.profiles, inputs.installation_settings, inputs.limits)
    )


def effective_buys(inputs: ScheduleInputs, rows: Sequence[PriceHour]) -> list[float | None]:
    """BUY as the planner weighs it, the deposit included (D-131); None stays unknown."""
    return [
        effective_buy(
            r.buy_final_pln_kwh,
            r.buy_distribution_pln_kwh,
            inputs.battery.deposit_on(r.start.astimezone(inputs.tz).date()),
        )
        if r.buy_final_pln_kwh is not None
        else None
        for r in rows
    ]


def cheap_days_of(inputs: ScheduleInputs, days: Iterable[date]) -> set[date]:
    """Days of ``days`` wholly in one zone of a multi-zone tariff (D-086)."""
    zones = {day: [r.zone for r in inputs.price_day(day)] for day in days}
    return cheap_days(zones, inputs.zone_count)


def reserve(
    inputs: ScheduleInputs, auto: AutoSettings, horizon: Sequence[PlanHourInput], *, storm: bool
) -> list[int] | None:
    """SOC floors per horizon hour: cheap-day reserve (D-086) and storm reserve (D-146)."""
    floors: list[int] | None = None
    if auto.reserve_enabled and horizon:
        days = {h.start.astimezone(inputs.tz).date() for h in horizon}
        floors = reserve_floors(
            horizon,
            inputs.tz,
            cheap_days_of(inputs, days),
            auto.reserve_soc,
            auto.reserve_ready_hour,
        )
    if storm and horizon:
        floors = storm_floors(floors, len(horizon), auto.storm_reserve_soc)
    return floors


@dataclass(frozen=True, slots=True)
class Prepared:
    """The planner's inputs for now."""

    auto: AutoSettings
    settings: PlannerSettings
    signature: str
    horizon: list[PlanHourInput]
    next_buys: list[float | None]
    reserve: list[int] | None
    storm: bool


def prepare(inputs: ScheduleInputs, auto: AutoSettings, *, storm: bool) -> Prepared:
    """Horizon, next day's BUY, limits and reserve for planning at ``inputs.now``."""
    installation, _missing = inputs.installation_settings.resolve(inputs.physical)
    settings = planner_settings(
        auto,
        battery=inputs.battery,
        profiles=inputs.profiles,
        installation=installation,
        soc_min=inputs.limits.soc_min,
        voltage=inputs.battery_voltage,
    )
    hours, history = collect_hours(inputs)
    end = horizon_end(inputs.now, inputs.tz)
    horizon = build_horizon(inputs.now, end, hours, sell_estimates(history, inputs.tz), inputs.tz)
    next_day = end.astimezone(inputs.tz).date()
    return Prepared(
        auto=auto,
        settings=settings,
        signature=settings_signature(inputs, auto) + (STORM_MARK if storm else ""),
        horizon=horizon,
        next_buys=effective_buys(inputs, inputs.price_day(next_day)),
        reserve=reserve(inputs, auto, horizon, storm=storm),
        storm=storm,
    )


@dataclass(frozen=True, slots=True)
class Computed:
    """A plan made for now and fitted into the slots, before any adoption."""

    plan: Plan
    schedule: DaySchedule
    merges: int
    loss: float
    v_term: float
    planned_at: float  # perf_counter() after the planner, before slot fitting (D-103)
    soc_path: tuple[float, ...] = ()  # SOC at each plan hour's start under ``schedule`` (D-150)

    def expected_soc(self) -> dict[str, float]:
        """Hour start (ISO) -> SOC the fitted schedule should have then (drift reference)."""
        path = self.soc_path or tuple(h.soc_start for h in self.plan.hours)
        return {h.start.isoformat(): soc for h, soc in zip(self.plan.hours, path, strict=False)}


def compute(
    inputs: ScheduleInputs, prepared: Prepared, *, grid_kwh: float = 0.0, phase: int = 0
) -> Computed | tuple[str, str]:
    """Plan and fit the schedule; the error code (and a detail) of what stopped it otherwise.

    The heavy part of AUTO (the DP and slot merging): Home Assistant runs it in an executor.
    """
    settings = prepared.settings
    result = make_plan(
        inputs.now,
        inputs.soc,
        prepared.horizon,
        prepared.next_buys,
        settings,
        grid_kwh=grid_kwh,
        reserve=prepared.reserve,
        tz=inputs.tz,
        sale_phase=phase,
    )
    if isinstance(result, PlanError):
        return result.code, ""
    if prepared.storm:
        result = replace(result, notes=(*result.notes, "storm_reserve"))
    installation, missing = inputs.installation_settings.resolve(inputs.physical)
    if installation is None:
        return missing[0], ""
    planned_at = time.perf_counter()
    schedule = plan_schedule(result, inputs.profiles, settings, inputs.tz)
    v_term = terminal_price(prepared.next_buys, [h.buy_eff for h in result.hours], settings)
    fitted = fit_slots(
        schedule,
        result,
        settings=settings,
        tz=inputs.tz,
        installation=installation,
        limits=inputs.limits,
        capabilities=inputs.capabilities,
        v_term=v_term,
    )
    if fitted is None:
        return "cannot_fit", ""
    # The inverter follows the fitted schedule, not the planner's path: merged slots may charge
    # earlier, so the drift check expects what the schedule does (D-150).
    run = schedule_cost(fitted.schedule, result, settings, inputs.tz, v_term)
    return Computed(
        plan=result,
        schedule=fitted.schedule,
        merges=fitted.merges,
        loss=fitted.loss_pln,
        v_term=v_term,
        planned_at=planned_at,
        soc_path=run.soc_path,
    )


def plan_snapshot(computed: Computed, *, reason: str, gain: float | None) -> dict[str, Any]:
    """Serialise the adopted plan as the panel shows it (``auto/get``) and the Store keeps it."""
    plan = computed.plan
    return {
        "created": plan.created.isoformat(),
        "strategy": plan.strategy.value,
        "arbitrage": plan.arbitrage.value,
        "cost": round(plan.cost, 2),
        "terminal_value": round(plan.terminal_value, 2),
        "notes": list(plan.notes),
        "merges": computed.merges,
        "loss_pln": round(computed.loss, 2),
        "reason": reason,
        "gain_pln": round(gain, 2) if gain is not None else None,
        "hours": [h.to_dict() for h in plan.hours],
    }


def preview_payload(computed: Computed, auto: AutoSettings, now: datetime) -> dict[str, Any]:
    """Describe what AUTO would plan now, for the Manual screen (``auto/preview``, D-125)."""
    return {
        "status": "ok",
        "computed_at": now.isoformat(),
        "strategy": auto.strategy.value,
        "hysteresis_pln": auto.hysteresis_pln,
        "schedule": schedule_to_list(computed.schedule),
        "merges": computed.merges,
        "merge_loss_pln": round(computed.loss, 2),
        # The planner's own hours (before fitting into 6 programs): action, SOC, reason.
        "plan_hours": [
            {
                "start": h.start.isoformat(),
                "action": h.action.value,
                "level": round(h.level, 3),
                "soc_start": round(h.soc_start, 1),
                "soc_end": round(h.soc_end, 1),
                "reason": h.reason,
                "fraction": round(h.fraction, 3),
            }
            for h in computed.plan.hours[:HOURS_PER_DAY]
        ],
    }


@dataclass(frozen=True, slots=True)
class Adopted:
    """What AUTO follows: the adopted schedule, its settings and the SOC it expects per hour."""

    schedule: DaySchedule
    settings_key: str | None
    expected_soc: Mapping[str, float]  # hour start (ISO) -> planned SOC at its start


def adopt_reason(  # noqa: PLR0913 - explicit inputs of a pure function
    adopted: Adopted | None,
    plan: Plan,
    schedule: DaySchedule,
    *,
    settings: PlannerSettings,
    signature: str,
    soc: float | None,
    tz: tzinfo,
    v_term: float,
    hysteresis_pln: float,
) -> tuple[str | None, float | None]:
    """Why a new plan replaces the adopted one (None: keep it) and the gain when compared.

    In order: the first plan, changed settings, a large SOC drift, a sale of grid energy, a gain
    of at least the hysteresis, a longer horizon (the adopted plan would run out, D-149).
    """
    if adopted is None:
        return "first", None
    if adopted.settings_key != signature:
        # Only the storm reserve switched: not the user's settings (D-146).
        same = (adopted.settings_key or "").removesuffix(STORM_MARK) == signature.removesuffix(
            STORM_MARK
        )
        return ("storm_reserve" if same else "settings"), None
    expected = _expected_now(adopted, plan)
    drift = abs(soc - expected) if soc is not None and expected is not None else 0.0
    if drift > SOC_DRIFT_FORCE_PP:
        return "soc_drift", None
    old = schedule_cost(adopted.schedule, plan, settings, tz, v_term)
    new = schedule_cost(schedule, plan, settings, tz, v_term)
    # The adopted schedule would sell grid energy on the new data (D-087): replace it
    # whatever the money says, the comparison would favour that very sale.
    if old.grid_sold_kwh > new.grid_sold_kwh + grid_sale_tolerance(settings):
        return "grid_sale", None
    gain = old.cost - new.cost
    if gain >= hysteresis_pln:
        # A drift is why the plans differ: keep naming it (D-073, D-140).
        return ("soc_drift" if drift > SOC_DRIFT_PP else "better"), gain
    if _reaches_further(plan, adopted):
        # The adopted plan would run out (D-149): without this a plan no better by the
        # hysteresis kept a plan made days ago, with no hours (history, expected SOC) left.
        return "horizon", gain
    return None, gain


def _expected_now(adopted: Adopted, plan: Plan) -> float | None:
    """SOC the adopted schedule should have now, between its hour starts (D-150).

    AUTO runs every 15 minutes: within a charging hour the SOC read at :45 is far from the one
    expected at the hour's start, so compare with the straight line to the next hour.
    """
    if not plan.hours:
        return None
    first = plan.hours[0]
    start = adopted.expected_soc.get(first.start.isoformat())
    if start is None:
        return None
    end = adopted.expected_soc.get((first.start + timedelta(hours=1)).isoformat())
    if end is None:
        return start
    return start + (end - start) * (1 - first.fraction)


def _reaches_further(plan: Plan, adopted: Adopted) -> bool:
    """Tell whether the new plan covers hours the adopted one does not (a new day, new data)."""
    if not plan.hours:
        return False
    if not adopted.expected_soc:
        return True  # nothing known about the adopted plan's hours: renew it
    last = max(datetime.fromisoformat(k) for k in adopted.expected_soc)
    return plan.hours[-1].start > last
